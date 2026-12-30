"""Offline task packet, oracle verification, verifier custody scan, and ungraded-first verdict core (Trend2 #8).

Concept mined from ``huggingface/Repo2RLEnv`` (trending-shortlist-2026-12-26 #8):
- Independent pure-stdlib implementation; no code copied, no new dependencies,
  no RL training, no live task/verifier execution, no model-judge foundation.
- Task packet binds instruction, starting state (digest), hidden verifier (digest,
  custody declared), reference solution (digest, custody declared), evaluation labels,
  and provenance (generator label as unattested claim, created time or unknown).
- Oracle verification requires BOTH directions across >= min_oracle_repeats (floor 2):
  reference solution passes verifier AND starting state fails verifier for the exact
  declared failure class. Any wrong direction, error, timeout, ungraded run, or
  flakiness yields inconclusive/blocked/not_verified (never majority-vote, never
  best-of-N, never waived into verified). Waiver ceiling is ``declared_unverified``.
- Verifier and reference-solution custody scan checks all agent-facing surfaces
  (instruction, starting-state listing, evaluation labels, exported packet view) for
  digests/refs/content markers and fails packet verification on leak.
- ``ungraded`` is a first-class verdict (judge unavailable, verifier error, timeout,
  infra failure, malformed output, missing outcome); never coerced to 0/fail/pass in
  aggregation, budget, or evidence paths.
- Unkeyed SHA-256 seals (``otkp:``, ``otko:``, ``otkv:``, ``otka:``) provide
  tamper-evidence, not keyed cryptographic signatures. Verifiers re-derive verdicts
  from raw packet + oracle record and reject disagreements, including re-sealed
  forgeries. ``absence_claimable`` is strictly ``false`` always.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import copy
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

PACKET_SCHEMA = "oracle_task.packet/1"
ORACLE_RECORD_SCHEMA = "oracle_task.oracle_record/1"
VERDICT_SCHEMA = "oracle_task.verdict/1"
TRIAL_AGGREGATE_SCHEMA = "oracle_task.trial_aggregate/1"
POLICY_SCHEMA = "oracle_task.policy/1"
AGENT_VIEW_SCHEMA = "oracle_task.agent_view/1"
KG_TRIPLES_SCHEMA = "gov_core.kg_triples/1"

PREFIX_PACKET = "otkp:"
PREFIX_ORACLE = "otko:"
PREFIX_VERDICT = "otkv:"
PREFIX_AGGREGATE = "otka:"

MIN_ORACLE_REPEATS_FLOOR = 2
MAX_ORACLE_REPEATS_CEILING = 50
MIN_TIMEOUT_SECONDS = 0.1
MAX_TIMEOUT_SECONDS = 300.0
MIN_VERIFICATION_AGE_SECONDS = 60
MAX_VERIFICATION_AGE_SECONDS = 365 * 86_400
MAX_FUTURE_SKEW_CEILING = 300

VALID_TASK_VERDICTS: frozenset[str] = frozenset(
    {"verified", "blocked", "not_verified", "inconclusive", "incomplete", "declared_unverified"}
)
VALID_RUN_OUTCOMES: frozenset[str] = frozenset({"pass", "fail", "ungraded"})
VALID_UNGRADED_REASONS: frozenset[str] = frozenset(
    {
        "judge_unavailable",
        "verifier_error",
        "timeout",
        "infra_failure",
        "malformed_output",
        "missing_outcome",
    }
)
VALID_CUSTODY_MODES: frozenset[str] = frozenset({"hidden"})
VALID_REVIEW_STATUSES: frozenset[str] = frozenset({"approved", "rejected", "pending"})
VALID_SPEND_STATUSES: frozenset[str] = frozenset({"known", "partial", "unknown"})

CLAIMED_QUALITY_LABELS: frozenset[str] = frozenset(
    {"verified", "gold", "reviewed", "human_reviewed", "certified", "approved"}
)

EXPORT_SURFACES: dict[str, str] = {
    "agent_view": "agent_facing_no_verifier_or_reference",
    "kg_triples": "verdict_and_counts_only_no_verifier_or_reference",
    "privileged_verifier_export": "de_scoped_not_implemented",
}

CUSTODY_SCAN_SCOPE_LIMIT = (
    "exact_substring_and_sha256_digest_on_agent_surfaces_only; "
    "base64/hex/rot13/obfuscated/paraphrased_verifier_or_reference_markers_not_exhaustively_detected"
)

ORACLE_TASK_LIMITATIONS: tuple[str, ...] = (
    "Oracle verification proves the hidden verifier discriminates the reference solution from the starting state on the declared failure class, not task quality, difficulty, pedagogical value, or absence of verifier gaming (absence_claimable is always false).",
    f"Custody scan scope: {CUSTODY_SCAN_SCOPE_LIMIT}; custody_absence_claimable is always false.",
    "Both verifier and reference_solution follow the same hidden custody rule on all agent-facing surfaces (instruction, starting_state listing, evaluation_labels, exported_view).",
    "No RL training loop, no live task/verifier execution, and no model-judge grading foundation: manifests and oracle records are parsed strictly as inert JSON data.",
    "Unkeyed SHA-256 seals (otkp:/otko:/otkv:/otka:) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; verifiers re-derive verdicts from raw packet and oracle records.",
    "privileged_verifier_export is de-scoped (not implemented); only agent_view and kg_triples export surfaces exist, and neither exports verifier or reference-solution material.",
)

DEFAULT_POLICY: dict[str, Any] = {
    "min_oracle_repeats": 2,
    "oracle_timeout_seconds": 30.0,
    "require_both_directions": True,
    "require_exact_failure_class": True,
    "require_custody_clean": True,
    "require_independent_review_for_gold": True,
    "max_future_skew_seconds": 60,
    "max_verification_age_seconds": 30 * 86_400,
    "waiver_ceiling": "declared_unverified",
}

ALLOWED_POLICY_KEYS = frozenset(DEFAULT_POLICY) | {"schema"}
ALLOWED_PACKET_KEYS = frozenset(
    {
        "schema",
        "task_id",
        "instruction",
        "starting_state",
        "verifier",
        "reference_solution",
        "evaluation_labels",
        "declared_failure_class",
        "provenance",
        "declared_labels",
        "review",
        "exported_view",
        "waiver",
        "policy",
        # Caller-supplied verdict/status fields accepted only to compare/ignore (shape over label).
        "verified",
        "verdict",
        "gold",
        "human_reviewed",
    }
)
ALLOWED_START_KEYS = frozenset({"ref", "digest", "files", "listing"})
ALLOWED_HIDDEN_REF_KEYS = frozenset({"ref", "digest", "custody", "markers"})
ALLOWED_PROVENANCE_KEYS = frozenset({"generator_label", "created_at_utc"})
ALLOWED_REVIEW_KEYS = frozenset({"reviewer_id", "reviewed_at_utc", "status", "notes"})
ALLOWED_WAIVER_KEYS = frozenset({"waive", "reason"})
ALLOWED_ORACLE_RECORD_KEYS = frozenset(
    {
        "schema",
        "task_id",
        "packet_digest",
        "starting_state_digest",
        "verifier_digest",
        "reference_solution_digest",
        "recorded_at_utc",
        "reference_runs",
        "start_runs",
        "oracle_seal",
    }
)
ALLOWED_ORACLE_RUN_KEYS = frozenset(
    {"run_index", "outcome", "failure_class", "ungraded_reason", "duration_seconds", "output_digest"}
)
ALLOWED_TRIAL_KEYS = frozenset({"trial_id", "task_id", "outcome", "reason_class", "spend", "notes"})
ALLOWED_SPEND_KEYS = frozenset({"tokens", "duration_seconds", "spend_status"})

_SHA256_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}$")
_ISO_TZ_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")


class OracleTaskFailure(ValueError):
    """Typed fail-closed error raised by task-packet, policy, custody, oracle, or trial validation."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(data: str | bytes) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _seal(prefix: str, body: Mapping[str, Any], *, omit_keys: tuple[str, ...] = ()) -> str:
    omitted = set(omit_keys)
    core = {k: v for k, v in body.items() if k not in omitted}
    return prefix + _sha256_hex(_canonical_json(core))


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise OracleTaskFailure("duplicate_json_key", f"Duplicate JSON key {k!r} rejected")
        out[k] = v
    return out


def _reject_json_constant(token: str) -> Any:
    raise OracleTaskFailure("non_finite_json_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw_text: str) -> Any:
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise OracleTaskFailure("invalid_json", "JSON text must be a non-empty string")
    try:
        return json.loads(raw_text, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_json_constant)
    except OracleTaskFailure:
        raise
    except ValueError as exc:
        raise OracleTaskFailure("invalid_json", f"Malformed JSON: {exc}") from exc


def _reject_unknown_keys(mapping: Mapping[str, Any], allowed: frozenset[str], *, context: str) -> None:
    if not isinstance(mapping, Mapping):
        raise OracleTaskFailure("type_error", f"{context} must be an object")
    bad = sorted(k for k in mapping if not isinstance(k, str) or k not in allowed)
    if bad:
        raise OracleTaskFailure("unknown_key", f"Unknown key(s) in {context}: {bad}")


def _require_strict_int(value: Any, *, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise OracleTaskFailure("type_error", f"{field} must be strict int (not bool/str/float), got {type(value).__name__}")
    if value < minimum or value > maximum:
        raise OracleTaskFailure("out_of_bounds", f"{field} out of bounds [{minimum}, {maximum}]: {value}")
    return value


def _require_strict_bool(value: Any, *, field: str) -> bool:
    if not isinstance(value, bool):
        raise OracleTaskFailure("type_error", f"{field} must be strict bool, got {type(value).__name__}")
    return value


def _require_strict_float(value: Any, *, field: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OracleTaskFailure("type_error", f"{field} must be finite number, got {type(value).__name__}")
    num = float(value)
    if num != num or num in (float("inf"), float("-inf")):
        raise OracleTaskFailure("type_error", f"{field} must be finite")
    if num < minimum or num > maximum:
        raise OracleTaskFailure("out_of_bounds", f"{field} out of bounds [{minimum}, {maximum}]: {num}")
    return num


def _parse_utc_iso(raw: Any) -> tuple[datetime | None, str | None, str | None]:
    if raw is None:
        return None, None, None
    if isinstance(raw, bool) or not isinstance(raw, str):
        return None, None, f"invalid_timestamp_type:{type(raw).__name__}"
    s = raw.strip()
    if not s or s == "unknown":
        return None, None, None
    if not _ISO_TZ_RX.match(s):
        return None, None, "invalid_iso8601_timestamp"
    norm = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(norm).astimezone(timezone.utc)
    except ValueError:
        return None, None, "invalid_calendar_date"
    return dt, dt.strftime("%Y-%m-%dT%H:%M:%SZ"), None


def _is_valid_sha256_ref(value: Any) -> bool:
    return isinstance(value, str) and bool(_SHA256_RX.match(value))


def normalize_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate oracle-task policy floors; ``policy=None`` never weakens defaults."""
    if policy is None:
        return {"schema": POLICY_SCHEMA, **copy.deepcopy(DEFAULT_POLICY)}
    if not isinstance(policy, Mapping):
        raise OracleTaskFailure("type_error", "policy must be an object or null")
    _reject_unknown_keys(policy, ALLOWED_POLICY_KEYS, context="policy")
    if "schema" in policy and policy["schema"] is not None and policy["schema"] != POLICY_SCHEMA:
        raise OracleTaskFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    repeats = _require_strict_int(
        policy.get("min_oracle_repeats", DEFAULT_POLICY["min_oracle_repeats"]),
        field="policy.min_oracle_repeats",
        minimum=0,
        maximum=MAX_ORACLE_REPEATS_CEILING,
    )
    if repeats < MIN_ORACLE_REPEATS_FLOOR:
        raise OracleTaskFailure(
            "policy_floor_violation",
            f"policy.min_oracle_repeats cannot be below floor {MIN_ORACLE_REPEATS_FLOOR}, got {repeats}",
        )
    timeout_s = _require_strict_float(
        policy.get("oracle_timeout_seconds", DEFAULT_POLICY["oracle_timeout_seconds"]),
        field="policy.oracle_timeout_seconds",
        minimum=MIN_TIMEOUT_SECONDS,
        maximum=MAX_TIMEOUT_SECONDS,
    )
    for flag in (
        "require_both_directions",
        "require_exact_failure_class",
        "require_custody_clean",
        "require_independent_review_for_gold",
    ):
        val = _require_strict_bool(policy.get(flag, True), field=f"policy.{flag}")
        if not val:
            raise OracleTaskFailure("policy_floor_violation", f"policy.{flag} cannot be weakened to false")

    waiver_ceiling = policy.get("waiver_ceiling", "declared_unverified")
    if waiver_ceiling != "declared_unverified":
        raise OracleTaskFailure(
            "policy_floor_violation",
            f"policy.waiver_ceiling must strictly remain 'declared_unverified', got {waiver_ceiling!r}",
        )

    return {
        "schema": POLICY_SCHEMA,
        "min_oracle_repeats": repeats,
        "oracle_timeout_seconds": timeout_s,
        "require_both_directions": True,
        "require_exact_failure_class": True,
        "require_custody_clean": True,
        "require_independent_review_for_gold": True,
        "max_future_skew_seconds": _require_strict_int(
            policy.get("max_future_skew_seconds", DEFAULT_POLICY["max_future_skew_seconds"]),
            field="policy.max_future_skew_seconds",
            minimum=0,
            maximum=MAX_FUTURE_SKEW_CEILING,
        ),
        "max_verification_age_seconds": _require_strict_int(
            policy.get("max_verification_age_seconds", DEFAULT_POLICY["max_verification_age_seconds"]),
            field="policy.max_verification_age_seconds",
            minimum=MIN_VERIFICATION_AGE_SECONDS,
            maximum=MAX_VERIFICATION_AGE_SECONDS,
        ),
        "waiver_ceiling": "declared_unverified",
    }


def _collect_agent_surfaces(packet: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Return ``[(surface_name, text), ...]`` across every agent-facing surface of a task packet."""
    surfaces: list[tuple[str, str]] = []
    instr = packet.get("instruction")
    if isinstance(instr, str) and instr:
        surfaces.append(("instruction", instr))
    st = packet.get("starting_state")
    if isinstance(st, Mapping):
        s_ref = st.get("ref")
        if isinstance(s_ref, str) and s_ref:
            surfaces.append(("starting_state.ref", s_ref))
        s_files = st.get("files")
        if isinstance(s_files, list):
            for idx, item in enumerate(s_files):
                if isinstance(item, str):
                    surfaces.append((f"starting_state.files[{idx}]", item))
        s_listing = st.get("listing")
        if s_listing is not None:
            surfaces.append(("starting_state.listing", _canonical_json(s_listing) if not isinstance(s_listing, str) else s_listing))
    ev = packet.get("evaluation_labels")
    if isinstance(ev, list):
        for idx, lbl in enumerate(ev):
            if isinstance(lbl, str):
                surfaces.append((f"evaluation_labels[{idx}]", lbl))
    exp = packet.get("exported_view")
    if exp is not None:
        surfaces.append(("exported_view", exp if isinstance(exp, str) else _canonical_json(exp)))
    return surfaces


def scan_verifier_custody(packet: Mapping[str, Any]) -> dict[str, Any]:
    """Scan all agent-facing surfaces for leaked hidden verifier or reference-solution material."""
    if not isinstance(packet, Mapping):
        raise OracleTaskFailure("type_error", "packet must be an object")

    leaks: list[dict[str, str]] = []
    agent_surfaces = _collect_agent_surfaces(packet)

    for role in ("verifier", "reference_solution"):
        obj = packet.get(role)
        if not isinstance(obj, Mapping):
            continue
        custody = obj.get("custody")
        if custody is not None and custody != "hidden":
            leaks.append({"surface": f"{role}.custody", "material": role, "match_kind": "non_hidden_custody"})

        needles: list[tuple[str, str]] = []
        digest = obj.get("digest")
        if isinstance(digest, str) and digest:
            needles.append(("sha256_digest", digest.lower()))
            if digest.startswith("sha256:") and len(digest) == 71:
                needles.append(("sha256_hex", digest[7:].lower()))
        ref = obj.get("ref")
        if isinstance(ref, str) and len(ref.strip()) >= 4:
            needles.append(("ref_identifier", ref.strip().lower()))
        markers = obj.get("markers")
        if isinstance(markers, list):
            for mk in markers:
                if isinstance(mk, str) and len(mk.strip()) >= 4:
                    needles.append(("content_marker", mk.strip().lower()))

        for surface_name, text in agent_surfaces:
            low_text = text.lower()
            for kind, needle in needles:
                if needle in low_text:
                    leaks.append({"surface": surface_name, "material": role, "match_kind": kind})

    return {
        "custody_status": "failed_leak_detected" if leaks else "clean",
        "leak_count": len(leaks),
        "leaks": leaks,
        "scanned_surface_count": len(agent_surfaces),
        "custody_scan_scope_limit": CUSTODY_SCAN_SCOPE_LIMIT,
        "custody_absence_claimable": False,
        "export_surfaces": copy.deepcopy(EXPORT_SURFACES),
    }


def compute_packet_digest(packet: Mapping[str, Any]) -> str:
    """Compute canonical ``otkp:<sha256>`` binding core packet fields (excluding caller verdict claims)."""
    if not isinstance(packet, Mapping):
        raise OracleTaskFailure("type_error", "packet must be an object")
    core = {
        "schema": packet.get("schema"),
        "task_id": packet.get("task_id"),
        "instruction": packet.get("instruction"),
        "starting_state": packet.get("starting_state"),
        "verifier": packet.get("verifier"),
        "reference_solution": packet.get("reference_solution"),
        "evaluation_labels": packet.get("evaluation_labels"),
        "declared_failure_class": packet.get("declared_failure_class"),
        "provenance": packet.get("provenance"),
    }
    return _seal(PREFIX_PACKET, core)


def _validate_packet_structure(packet: Any) -> tuple[list[str], list[str]]:
    """Validate packet types/unknown keys and return ``(incomplete_gaps, label_claims)``."""
    if packet is None:
        return ["missing_packet"], []
    if not isinstance(packet, Mapping):
        raise OracleTaskFailure("type_error", "packet must be an object or null")
    _reject_unknown_keys(packet, ALLOWED_PACKET_KEYS, context="packet")
    if "schema" in packet and packet["schema"] is not None and packet["schema"] != PACKET_SCHEMA:
        raise OracleTaskFailure("invalid_schema", f"packet.schema must be {PACKET_SCHEMA!r}")

    gaps: list[str] = []
    tid = packet.get("task_id")
    if not isinstance(tid, str) or not _SAFE_ID_RX.match(tid.strip()):
        gaps.append("missing_or_invalid_task_id")

    instr = packet.get("instruction")
    if instr is None or (isinstance(instr, str) and not instr.strip()):
        gaps.append("missing_instruction")
    elif not isinstance(instr, str):
        raise OracleTaskFailure("type_error", "packet.instruction must be string or null")

    st = packet.get("starting_state")
    if st is None:
        gaps.append("missing_starting_state")
    elif not isinstance(st, Mapping):
        raise OracleTaskFailure("type_error", "packet.starting_state must be object or null")
    else:
        _reject_unknown_keys(st, ALLOWED_START_KEYS, context="packet.starting_state")
        if not isinstance(st.get("ref"), str) or not st["ref"].strip():
            gaps.append("missing_starting_state_ref")
        if not _is_valid_sha256_ref(st.get("digest")):
            gaps.append("missing_or_invalid_starting_state_digest")
        if "files" in st and st["files"] is not None:
            if not isinstance(st["files"], list) or not all(isinstance(x, str) for x in st["files"]):
                raise OracleTaskFailure("type_error", "packet.starting_state.files must be list of strings")

    for role in ("verifier", "reference_solution"):
        obj = packet.get(role)
        if obj is None:
            gaps.append(f"missing_{role}")
            continue
        if not isinstance(obj, Mapping):
            raise OracleTaskFailure("type_error", f"packet.{role} must be object or null")
        _reject_unknown_keys(obj, ALLOWED_HIDDEN_REF_KEYS, context=f"packet.{role}")
        if not isinstance(obj.get("ref"), str) or not obj["ref"].strip():
            gaps.append(f"missing_{role}_ref")
        if not _is_valid_sha256_ref(obj.get("digest")):
            gaps.append(f"missing_or_invalid_{role}_digest")
        if obj.get("custody") is None:
            gaps.append(f"missing_{role}_custody")
        elif not isinstance(obj["custody"], str):
            raise OracleTaskFailure("type_error", f"packet.{role}.custody must be string")
        if "markers" in obj and obj["markers"] is not None:
            if not isinstance(obj["markers"], list) or not all(isinstance(m, str) for m in obj["markers"]):
                raise OracleTaskFailure("type_error", f"packet.{role}.markers must be list of strings")

    ev_labels = packet.get("evaluation_labels")
    if ev_labels is None or (isinstance(ev_labels, list) and not ev_labels):
        gaps.append("missing_evaluation_labels")
    elif not isinstance(ev_labels, list) or not all(isinstance(x, str) and x.strip() for x in ev_labels):
        raise OracleTaskFailure("type_error", "packet.evaluation_labels must be a non-empty list of strings")

    prov = packet.get("provenance")
    if prov is not None:
        if not isinstance(prov, Mapping):
            raise OracleTaskFailure("type_error", "packet.provenance must be object or null")
        _reject_unknown_keys(prov, ALLOWED_PROVENANCE_KEYS, context="packet.provenance")
        gl = prov.get("generator_label")
        if gl is not None and not isinstance(gl, str):
            raise OracleTaskFailure("type_error", "packet.provenance.generator_label must be string or null")
        _, _, ts_err = _parse_utc_iso(prov.get("created_at_utc"))
        if ts_err is not None:
            gaps.append(f"invalid_provenance_created_at:{ts_err}")

    if "review" in packet and packet["review"] is not None:
        rev = packet["review"]
        if not isinstance(rev, Mapping):
            raise OracleTaskFailure("type_error", "packet.review must be object or null")
        _reject_unknown_keys(rev, ALLOWED_REVIEW_KEYS, context="packet.review")

    if "waiver" in packet and packet["waiver"] is not None:
        wv = packet["waiver"]
        if not isinstance(wv, Mapping):
            raise OracleTaskFailure("type_error", "packet.waiver must be object or null")
        _reject_unknown_keys(wv, ALLOWED_WAIVER_KEYS, context="packet.waiver")
        _require_strict_bool(wv.get("waive", False), field="packet.waiver.waive")
        if wv.get("reason") is not None and not isinstance(wv["reason"], str):
            raise OracleTaskFailure("type_error", "packet.waiver.reason must be string or null")

    raw_decl = packet.get("declared_labels")
    label_claims: list[str] = []
    if raw_decl is not None:
        if not isinstance(raw_decl, list) or not all(isinstance(x, str) for x in raw_decl):
            raise OracleTaskFailure("type_error", "packet.declared_labels must be list of strings")
        label_claims = sorted({x.strip().lower() for x in raw_decl if x.strip()})
    for claim_flag in ("verified", "gold", "human_reviewed"):
        if packet.get(claim_flag) is True:
            label_claims = sorted(set(label_claims) | {claim_flag})
    if isinstance(packet.get("verdict"), str) and packet["verdict"].strip().lower() in CLAIMED_QUALITY_LABELS:
        label_claims = sorted(set(label_claims) | {packet["verdict"].strip().lower()})

    return gaps, label_claims


def _evaluate_review_status(
    review: Any,
    *,
    as_of_dt: datetime | None,
    max_future_skew_seconds: int,
) -> tuple[str, list[str]]:
    if not isinstance(review, Mapping):
        return "pending", ["missing_independent_review_record"]
    reviewer_id = review.get("reviewer_id")
    if not isinstance(reviewer_id, str) or not reviewer_id.strip():
        return "pending", ["missing_reviewer_id"]
    ts_dt, _, ts_err = _parse_utc_iso(review.get("reviewed_at_utc"))
    if ts_err is not None or ts_dt is None:
        return "pending", ["missing_or_invalid_review_timestamp"]
    if as_of_dt is not None and (ts_dt - as_of_dt).total_seconds() > max_future_skew_seconds:
        return "pending", ["future_dated_review_rejected"]
    status = review.get("status")
    if status not in VALID_REVIEW_STATUSES:
        return "pending", ["invalid_or_missing_review_status"]
    if status == "rejected":
        return "rejected", []
    if status == "pending":
        return "pending", ["review_marked_pending"]
    return "reviewed", []


def _validate_oracle_runs(
    raw_runs: Any,
    *,
    direction: str,
    timeout_seconds: float,
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_runs is None:
        return [], [f"missing_{direction}_runs"]
    if not isinstance(raw_runs, list):
        raise OracleTaskFailure("type_error", f"oracle_record.{direction}_runs must be a list")
    parsed: list[dict[str, Any]] = []
    reasons: list[str] = []
    seen_idx: set[int] = set()
    for pos, r in enumerate(raw_runs):
        if not isinstance(r, Mapping):
            raise OracleTaskFailure("type_error", f"oracle_record.{direction}_runs[{pos}] must be an object")
        _reject_unknown_keys(r, ALLOWED_ORACLE_RUN_KEYS, context=f"oracle_record.{direction}_runs[{pos}]")
        ridx = _require_strict_int(r.get("run_index", pos), field=f"{direction}_runs[{pos}].run_index", minimum=0, maximum=10_000)
        if ridx in seen_idx:
            raise OracleTaskFailure("duplicate_run_index", f"Duplicate run_index {ridx} in {direction}_runs")
        seen_idx.add(ridx)
        outcome = r.get("outcome")
        if not isinstance(outcome, str) or outcome not in VALID_RUN_OUTCOMES:
            raise OracleTaskFailure(
                "invalid_run_outcome",
                f"{direction}_runs[{pos}].outcome must be exact lowercase one of {sorted(VALID_RUN_OUTCOMES)}, got {outcome!r}",
            )
        dur = _require_strict_float(
            r.get("duration_seconds", 0.0),
            field=f"{direction}_runs[{pos}].duration_seconds",
            minimum=0.0,
            maximum=3_600.0,
        )
        fc = r.get("failure_class")
        if fc is not None and not isinstance(fc, str):
            raise OracleTaskFailure("type_error", f"{direction}_runs[{pos}].failure_class must be string or null")
        ur = r.get("ungraded_reason")
        if ur is not None and (not isinstance(ur, str) or ur not in VALID_UNGRADED_REASONS):
            raise OracleTaskFailure(
                "invalid_ungraded_reason",
                f"{direction}_runs[{pos}].ungraded_reason must be one of {sorted(VALID_UNGRADED_REASONS)}, got {ur!r}",
            )
        od = r.get("output_digest")
        if od is not None and not _is_valid_sha256_ref(od):
            raise OracleTaskFailure("invalid_output_digest", f"{direction}_runs[{pos}].output_digest must be sha256:<64hex>")
        if dur > timeout_seconds:
            reasons.append(f"{direction}_run_timeout:{ridx}")
        if outcome == "ungraded":
            reasons.append(f"{direction}_run_ungraded:{ur or 'missing_outcome'}")
        parsed.append(
            {
                "run_index": ridx,
                "outcome": outcome,
                "failure_class": fc,
                "ungraded_reason": ur,
                "duration_seconds": dur,
                "output_digest": od,
            }
        )
    return parsed, reasons


def seal_oracle_record(oracle_record: Mapping[str, Any]) -> dict[str, Any]:
    """Return a deep-copied oracle record sealed with ``otko:<sha256>``."""
    if not isinstance(oracle_record, Mapping):
        raise OracleTaskFailure("type_error", "oracle_record must be an object")
    _reject_unknown_keys(oracle_record, ALLOWED_ORACLE_RECORD_KEYS, context="oracle_record")
    out = copy.deepcopy(dict(oracle_record))
    out.setdefault("schema", ORACLE_RECORD_SCHEMA)
    out.pop("oracle_seal", None)
    out["oracle_seal"] = _seal(PREFIX_ORACLE, out)
    return out


def export_agent_packet_view(packet: Mapping[str, Any]) -> dict[str, Any]:
    """Export the agent-facing packet surface ONLY (never verifier or reference_solution material)."""
    custody = scan_verifier_custody(packet)
    if custody["custody_status"] != "clean":
        raise OracleTaskFailure("custody_leak", f"Cannot export agent view: {custody['leak_count']} custody leak(s) detected")
    st = packet.get("starting_state") if isinstance(packet.get("starting_state"), Mapping) else {}
    return {
        "schema": AGENT_VIEW_SCHEMA,
        "export_surface": "agent_view",
        "task_id": packet.get("task_id"),
        "instruction": packet.get("instruction"),
        "starting_state_ref": st.get("ref"),
        "starting_state_digest": st.get("digest"),
        "starting_state_files": list(st.get("files") or []) if isinstance(st.get("files"), list) else [],
        "evaluation_labels": list(packet.get("evaluation_labels") or []) if isinstance(packet.get("evaluation_labels"), list) else [],
        "declared_failure_class": packet.get("declared_failure_class") or "expected_task_failure",
        "verifier_included": False,
        "reference_solution_included": False,
        "custody_absence_claimable": False,
    }


def evaluate_task_packet(
    packet: Mapping[str, Any] | None,
    oracle_record: Mapping[str, Any] | None,
    *,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate a task packet + oracle record and emit a sealed, re-derivable verdict."""
    # Packet-level policy cannot weaken caller policy; validate both fail-closed.
    pkt_policy = packet.get("policy") if isinstance(packet, Mapping) else None
    eff_policy = normalize_policy(policy if policy is not None else pkt_policy)
    if policy is not None and pkt_policy is not None:
        # Still validate packet policy to reject unknown keys / below-floor flips!
        normalize_policy(pkt_policy)

    as_of_dt, as_of_iso, as_of_err = _parse_utc_iso(as_of_utc)
    if as_of_err is not None:
        raise OracleTaskFailure("invalid_as_of_utc", as_of_err)

    gaps, label_claims = _validate_packet_structure(packet)
    custody = (
        scan_verifier_custody(packet)
        if isinstance(packet, Mapping)
        else {
            "custody_status": "unknown",
            "leak_count": 0,
            "leaks": [],
            "scanned_surface_count": 0,
            "custody_scan_scope_limit": CUSTODY_SCAN_SCOPE_LIMIT,
            "custody_absence_claimable": False,
            "export_surfaces": copy.deepcopy(EXPORT_SURFACES),
        }
    )

    task_id = packet.get("task_id") if isinstance(packet, Mapping) and isinstance(packet.get("task_id"), str) else "unknown"
    declared_fc = (
        packet.get("declared_failure_class").strip()
        if isinstance(packet, Mapping)
        and isinstance(packet.get("declared_failure_class"), str)
        and packet["declared_failure_class"].strip()
        else "expected_task_failure"
    )
    prov = packet.get("provenance") if isinstance(packet, Mapping) and isinstance(packet.get("provenance"), Mapping) else {}
    generator_label = prov.get("generator_label") if isinstance(prov.get("generator_label"), str) and prov["generator_label"].strip() else "unknown"
    _, created_iso, _ = _parse_utc_iso(prov.get("created_at_utc"))

    review_status, review_reasons = _evaluate_review_status(
        packet.get("review") if isinstance(packet, Mapping) else None,
        as_of_dt=as_of_dt,
        max_future_skew_seconds=eff_policy["max_future_skew_seconds"],
    )

    packet_digest = compute_packet_digest(packet) if isinstance(packet, Mapping) else None
    st_digest = (
        packet["starting_state"].get("digest")
        if isinstance(packet, Mapping) and isinstance(packet.get("starting_state"), Mapping)
        else None
    )
    ver_digest = (
        packet["verifier"].get("digest")
        if isinstance(packet, Mapping) and isinstance(packet.get("verifier"), Mapping)
        else None
    )
    ref_digest = (
        packet["reference_solution"].get("digest")
        if isinstance(packet, Mapping) and isinstance(packet.get("reference_solution"), Mapping)
        else None
    )

    waiver_obj = packet.get("waiver") if isinstance(packet, Mapping) and isinstance(packet.get("waiver"), Mapping) else {}
    waiver_requested = waiver_obj.get("waive") is True
    waiver_reason = str(waiver_obj.get("reason") or "").strip() if waiver_requested else None

    reasons: list[str] = []
    oracle_seal_used: str | None = None
    ref_counts = {"pass": 0, "fail": 0, "ungraded": 0}
    start_counts = {"pass": 0, "fail": 0, "ungraded": 0}
    verdict = "incomplete"

    if gaps:
        verdict = "incomplete"
        reasons.extend(gaps)
    elif custody["custody_status"] != "clean":
        verdict = "blocked"
        reasons.append("verifier_or_reference_custody_leak")
    elif ref_digest == st_digest:
        verdict = "not_verified"
        reasons.append("reference_equals_starting_state")
    elif oracle_record is None:
        verdict = "incomplete"
        reasons.append("missing_oracle_record")
    else:
        if not isinstance(oracle_record, Mapping):
            raise OracleTaskFailure("type_error", "oracle_record must be object or null")
        _reject_unknown_keys(oracle_record, ALLOWED_ORACLE_RECORD_KEYS, context="oracle_record")
        if oracle_record.get("schema") not in (None, ORACLE_RECORD_SCHEMA):
            raise OracleTaskFailure("invalid_schema", f"oracle_record.schema must be {ORACLE_RECORD_SCHEMA!r}")
        if "oracle_seal" in oracle_record and oracle_record["oracle_seal"] is not None:
            oseal = oracle_record["oracle_seal"]
            if not isinstance(oseal, str) or _seal(PREFIX_ORACLE, oracle_record, omit_keys=("oracle_seal",)) != oseal:
                raise OracleTaskFailure("oracle_seal_mismatch", "oracle_record seal mismatch")
            oracle_seal_used = oseal

        rec_dt, _, rec_ts_err = _parse_utc_iso(oracle_record.get("recorded_at_utc"))
        ref_runs, ref_err_reasons = _validate_oracle_runs(
            oracle_record.get("reference_runs"),
            direction="reference",
            timeout_seconds=eff_policy["oracle_timeout_seconds"],
        )
        start_runs, start_err_reasons = _validate_oracle_runs(
            oracle_record.get("start_runs"),
            direction="start",
            timeout_seconds=eff_policy["oracle_timeout_seconds"],
        )
        for rr in ref_runs:
            ref_counts[rr["outcome"]] += 1
        for sr in start_runs:
            start_counts[sr["outcome"]] += 1

        binding_mismatches: list[str] = []
        if oracle_record.get("packet_digest") != packet_digest:
            binding_mismatches.append("packet_digest_mismatch")
        if oracle_record.get("starting_state_digest") != st_digest:
            binding_mismatches.append("starting_state_digest_mismatch")
        if oracle_record.get("verifier_digest") != ver_digest:
            binding_mismatches.append("verifier_digest_mismatch")
        if oracle_record.get("reference_solution_digest") != ref_digest:
            binding_mismatches.append("reference_solution_digest_mismatch")

        if binding_mismatches:
            verdict = "inconclusive"
            reasons.extend(binding_mismatches)
        elif rec_ts_err is not None or rec_dt is None:
            verdict = "inconclusive"
            reasons.append("missing_or_invalid_oracle_timestamp")
        elif as_of_dt is not None and (rec_dt - as_of_dt).total_seconds() > eff_policy["max_future_skew_seconds"]:
            verdict = "inconclusive"
            reasons.append("future_dated_oracle_record")
        elif as_of_dt is not None and (as_of_dt - rec_dt).total_seconds() > eff_policy["max_verification_age_seconds"]:
            verdict = "inconclusive"
            reasons.append("stale_oracle_record")
        elif len(ref_runs) < eff_policy["min_oracle_repeats"] or len(start_runs) < eff_policy["min_oracle_repeats"]:
            verdict = "incomplete"
            reasons.append("below_repeat_floor")
        elif ref_err_reasons or start_err_reasons:
            verdict = "inconclusive"
            reasons.extend(ref_err_reasons + start_err_reasons)
        elif ref_counts["pass"] > 0 and ref_counts["fail"] > 0:
            verdict = "inconclusive"
            reasons.append("flaky_oracle_reference_direction")
        elif start_counts["pass"] > 0 and start_counts["fail"] > 0:
            verdict = "inconclusive"
            reasons.append("flaky_oracle_start_direction")
        elif start_counts["pass"] == len(start_runs):
            verdict = "blocked"
            reasons.append("verifier_passes_starting_state")
        elif ref_counts["fail"] == len(ref_runs):
            verdict = "not_verified"
            reasons.append("reference_fails_verifier")
        elif any(sr.get("failure_class") != declared_fc for sr in start_runs):
            verdict = "inconclusive"
            reasons.append("wrong_or_missing_start_failure_class")
        else:
            verdict = "verified"

    verdict, _rbg_fav_fs, _, _ = _rbg_guard_favourable(
        surface="oracle_task",
        candidate_verdict=verdict,
        records={"packet": packet, "oracle_record": oracle_record},
        as_of_utc=as_of_utc,
        unknown_verdict="inconclusive",
        polarity_unknown_verdict="inconclusive",
    )
    # Waiver ceiling is strictly declared_unverified: NEVER upgrades to verified or clears blocked!
    waiver_applied = False
    if waiver_requested and waiver_reason and verdict in ("incomplete", "inconclusive", "not_verified"):
        verdict = "declared_unverified"
        reasons.append("waived_ceiling_declared_unverified")
        waiver_applied = True

    label_contradicts = (
        ("verified" in label_claims and verdict != "verified")
        or ("gold" in label_claims and (verdict != "verified" or review_status != "reviewed"))
        or (any(x in label_claims for x in ("reviewed", "human_reviewed", "approved")) and review_status != "reviewed")
    )

    out: dict[str, Any] = {
        "schema": VERDICT_SCHEMA,
        "task_id": task_id,
        "packet_digest": packet_digest,
        "starting_state_digest": st_digest,
        "verifier_digest": ver_digest,
        "reference_solution_digest": ref_digest,
        "oracle_seal": oracle_seal_used,
        "as_of_utc": as_of_iso,
        "declared_failure_class": declared_fc,
        "policy": eff_policy,
        "verdict": verdict,
        "reasons": sorted(set(reasons)),
        "custody_status": custody["custody_status"],
        "custody_leak_count": custody["leak_count"],
        "custody_leaks": custody["leaks"],
        "custody_scan_scope_limit": CUSTODY_SCAN_SCOPE_LIMIT,
        "custody_absence_claimable": False,
        "review_status": review_status,
        "review_reasons": review_reasons,
        "generator_label": generator_label,
        "generator_provenance_status": "declared_claim_unattested",
        "created_at_utc": created_iso or "unknown",
        "label_claims": label_claims,
        "label_contradicts_verdict": label_contradicts,
        "waiver_requested": waiver_requested,
        "waiver_applied": waiver_applied,
        "waiver_ceiling": "declared_unverified",
        "reference_counts": ref_counts,
        "start_counts": start_counts,
        "ungraded_run_count": ref_counts["ungraded"] + start_counts["ungraded"],
        "absence_claimable": False,
    }
    out["verdict_seal"] = _seal(PREFIX_VERDICT, out)
    return out


def verify_task_verdict(
    verdict_record: Mapping[str, Any],
    packet: Mapping[str, Any] | None,
    oracle_record: Mapping[str, Any] | None,
    *,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
) -> None:
    """Re-derive verdict from raw packet + oracle record and reject disagreements (incl. re-sealed)."""
    if not isinstance(verdict_record, Mapping) or verdict_record.get("schema") != VERDICT_SCHEMA:
        raise OracleTaskFailure("invalid_verdict_schema", f"Expected schema {VERDICT_SCHEMA!r}")
    seal = verdict_record.get("verdict_seal")
    if not isinstance(seal, str) or not seal.startswith(PREFIX_VERDICT):
        raise OracleTaskFailure("missing_verdict_seal", "Verdict missing valid otkv: seal")
    if _seal(PREFIX_VERDICT, verdict_record, omit_keys=("verdict_seal",)) != seal:
        raise OracleTaskFailure("verdict_seal_mismatch", "Verdict seal mismatch")
    if verdict_record.get("absence_claimable") is not False:
        raise OracleTaskFailure("invariant_violation", "absence_claimable must strictly be false")
    if verdict_record.get("custody_absence_claimable") is not False:
        raise OracleTaskFailure("invariant_violation", "custody_absence_claimable must strictly be false")
    expected = evaluate_task_packet(packet, oracle_record, as_of_utc=as_of_utc, policy=policy)
    if _canonical_json(verdict_record) != _canonical_json(expected):
        raise OracleTaskFailure("verdict_rederivation_mismatch", "Supplied verdict disagrees with re-derivation")


def aggregate_trials(trials: Sequence[Mapping[str, Any]] | None) -> dict[str, Any]:
    """Aggregate trial records keeping ``ungraded`` first-class (never coerced to 0/fail/pass)."""
    if trials is None:
        raw_list: Sequence[Mapping[str, Any]] = []
    elif not isinstance(trials, list):
        raise OracleTaskFailure("type_error", "trials must be a list or null")
    else:
        raw_list = trials

    pass_count = 0
    fail_count = 0
    ungraded_count = 0
    ungraded_by_reason: dict[str, int] = {}
    seen_ids: set[str] = set()
    known_tokens_sum = 0
    any_unknown_spend = False
    any_known_spend = False
    known_duration_sum = 0.0
    any_unknown_duration = False

    for idx, t in enumerate(raw_list):
        if not isinstance(t, Mapping):
            raise OracleTaskFailure("type_error", f"trials[{idx}] must be an object")
        _reject_unknown_keys(t, ALLOWED_TRIAL_KEYS, context=f"trials[{idx}]")
        tid = t.get("trial_id")
        if not isinstance(tid, str) or not tid.strip():
            raise OracleTaskFailure("invalid_trial_id", f"trials[{idx}].trial_id must be a non-empty string")
        if tid in seen_ids:
            raise OracleTaskFailure("duplicate_trial_id", f"Duplicate trial_id {tid!r}")
        seen_ids.add(tid)

        outcome = t.get("outcome")
        if not isinstance(outcome, str) or outcome not in VALID_RUN_OUTCOMES:
            raise OracleTaskFailure(
                "invalid_trial_outcome",
                f"trials[{idx}].outcome must be exact lowercase one of {sorted(VALID_RUN_OUTCOMES)}, got {outcome!r}",
            )
        reason_cls = t.get("reason_class")
        if outcome == "ungraded":
            if not isinstance(reason_cls, str) or reason_cls not in VALID_UNGRADED_REASONS:
                raise OracleTaskFailure(
                    "invalid_ungraded_reason",
                    f"trials[{idx}] ungraded requires reason_class in {sorted(VALID_UNGRADED_REASONS)}, got {reason_cls!r}",
                )
            ungraded_count += 1
            ungraded_by_reason[reason_cls] = ungraded_by_reason.get(reason_cls, 0) + 1
            any_unknown_spend = True
            any_unknown_duration = True
        elif outcome == "pass":
            pass_count += 1
        else:
            fail_count += 1

        spend = t.get("spend")
        if spend is None:
            any_unknown_spend = True
            any_unknown_duration = True
        else:
            if not isinstance(spend, Mapping):
                raise OracleTaskFailure("type_error", f"trials[{idx}].spend must be object or null")
            _reject_unknown_keys(spend, ALLOWED_SPEND_KEYS, context=f"trials[{idx}].spend")
            sp_status = spend.get("spend_status", "unknown")
            if sp_status not in VALID_SPEND_STATUSES:
                raise OracleTaskFailure("invalid_spend_status", f"trials[{idx}].spend.spend_status invalid: {sp_status!r}")
            toks = spend.get("tokens")
            if toks is None or sp_status != "known" or outcome == "ungraded":
                any_unknown_spend = True
                if isinstance(toks, int) and not isinstance(toks, bool) and 0 <= toks <= 100_000_000:
                    known_tokens_sum += toks
                    any_known_spend = True
            else:
                known_tokens_sum += _require_strict_int(toks, field=f"trials[{idx}].spend.tokens", minimum=0, maximum=100_000_000)
                any_known_spend = True
            dur = spend.get("duration_seconds")
            if dur is None or sp_status != "known" or outcome == "ungraded":
                any_unknown_duration = True
            else:
                known_duration_sum += _require_strict_float(dur, field=f"trials[{idx}].spend.duration_seconds", minimum=0.0, maximum=86_400.0)

    total = len(raw_list)
    graded = pass_count + fail_count
    if total == 0:
        spend_coverage = "unknown"
    elif any_unknown_spend:
        spend_coverage = "partial" if any_known_spend else "unknown"
    else:
        spend_coverage = "complete"

    billing_status = "complete" if (total > 0 and spend_coverage == "complete" and not any_unknown_duration and ungraded_count == 0) else "partial_or_unknown"

    out: dict[str, Any] = {
        "schema": TRIAL_AGGREGATE_SCHEMA,
        "total_trials": total,
        "graded_count": graded,
        "pass_count": pass_count,
        "fail_count": fail_count,
        "ungraded_count": ungraded_count,
        "ungraded_counts_by_reason": dict(sorted(ungraded_by_reason.items())),
        "denominator_policy": "all_trials_including_ungraded",
        "pass_rate_all_trials": round(pass_count / total, 6) if total > 0 else None,
        "pass_rate_graded_only": round(pass_count / graded, 6) if graded > 0 else None,
        "ungraded_rate": round(ungraded_count / total, 6) if total > 0 else None,
        "ungraded_coerced_to_zero": False,
        "spend_coverage": spend_coverage,
        "total_tokens": known_tokens_sum if spend_coverage == "complete" else None,
        "known_tokens_subtotal": known_tokens_sum,
        "total_duration_seconds": round(known_duration_sum, 6) if not any_unknown_duration and total > 0 else None,
        "billing_status": billing_status,
        "absence_claimable": False,
    }
    out["aggregate_seal"] = _seal(PREFIX_AGGREGATE, out)
    return out


def export_oracle_task_kg_triples(
    verdict_record: Mapping[str, Any],
    *,
    trial_aggregate: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Export task verdict, review/custody status, and ungraded counts verbatim (zero verifier/reference material)."""
    root = f"otkv:{verdict_record['verdict_seal'][5:21]}"
    prov = verdict_record["verdict_seal"]
    triples: list[dict[str, Any]] = [
        {"subject": root, "predicate": "oracle_task_id", "object": str(verdict_record["task_id"]), "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "oracle_task_verdict", "object": str(verdict_record["verdict"]), "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "oracle_custody_status", "object": str(verdict_record["custody_status"]), "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "oracle_review_status", "object": str(verdict_record["review_status"]), "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "oracle_ungraded_run_count", "object": str(verdict_record["ungraded_run_count"]), "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "oracle_label_contradicts_verdict", "object": str(bool(verdict_record["label_contradicts_verdict"])).lower(), "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "oracle_absence_claimable", "object": "false", "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "oracle_custody_absence_claimable", "object": "false", "provenance": prov, "inferred": False},
    ]
    if trial_aggregate is not None:
        aprov = trial_aggregate["aggregate_seal"]
        triples.extend(
            [
                {"subject": root, "predicate": "oracle_trial_total", "object": str(trial_aggregate["total_trials"]), "provenance": aprov, "inferred": False},
                {"subject": root, "predicate": "oracle_trial_pass_count", "object": str(trial_aggregate["pass_count"]), "provenance": aprov, "inferred": False},
                {"subject": root, "predicate": "oracle_trial_fail_count", "object": str(trial_aggregate["fail_count"]), "provenance": aprov, "inferred": False},
                {"subject": root, "predicate": "oracle_trial_ungraded_count", "object": str(trial_aggregate["ungraded_count"]), "provenance": aprov, "inferred": False},
                {"subject": root, "predicate": "oracle_denominator_policy", "object": str(trial_aggregate["denominator_policy"]), "provenance": aprov, "inferred": False},
                {"subject": root, "predicate": "oracle_spend_coverage", "object": str(trial_aggregate["spend_coverage"]), "provenance": aprov, "inferred": False},
                {"subject": root, "predicate": "oracle_billing_status", "object": str(trial_aggregate["billing_status"]), "provenance": aprov, "inferred": False},
            ]
        )
    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": root,
        "verdict": verdict_record["verdict"],
        "custody_status": verdict_record["custody_status"],
        "ungraded_run_count": verdict_record["ungraded_run_count"],
        "absence_claimable": False,
        "custody_absence_claimable": False,
        "triple_count": len(triples),
        "triples": triples,
    }
