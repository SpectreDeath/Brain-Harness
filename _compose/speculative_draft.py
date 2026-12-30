"""Speculative draft-verify core — cheap tier drafts, expensive tier verifies (Strata #2).

Concept mined from ``Niko1221/Strata`` (``strata-mining-2026-12-26.md`` #2):
- Independent pure-stdlib implementation; no code copied, no new dependencies,
  no engine adopted. All draft steps, tool calls, lookup passages, verify
  records, and steering payloads are parsed strictly as inert JSON data and
  are NEVER executed pre-verify.
- Drafter identity is recorded as a claim (``drafter_is_claim_not_attestation=True``).
  Drafts carrying favourable labels (``clean``, ``verified``, ``safe``, ``full``,
  ``latest``, ``authoritative``, ``optimal``, ``approved``) without a valid
  verifier record read ``unverified`` by shape with contradiction named.
- Verify batches accept/reject every drafted step with an explicit reason class
  (1:1 step coverage, no dropped rejections). Under strict atomic batch commit
  (hard policy floor), ANY rejected step or halting/redirecting verify-boundary
  steering event blocks silent partial commit (``committed_step_ids=[]``).
- Steering events are permitted strictly at verify boundaries (mid-draft
  steering is rejected).
- Acceptance accounting per task class is strictly derived from non-duplicate
  verified batches (never trusts supplied rates or counts) with a Wilson score
  confidence interval and hard floors (``min_cases >= 2``, ``ci_lower >
  acceptance_threshold``; tie = disabled). Re-enabling a disabled class requires
  new measured non-duplicate evidence strictly clearing the floor.
- Prompt-lookup analogue drafts from prior session/receipt passages ONLY for
  task classes with measured repetition clearing the floored threshold, and
  MUST cite source passages by ``sha256:`` digest.
- Every drafted step counts against step-budget; only verified committed steps
  are marked committed. Draft spend and verifier spend are tracked separately;
  unknown/partial/omitted cost is NEVER ``0`` and blocks any cost-savings claim.
- Unkeyed SHA-256 seals (``spdft:``, ``spvrf:``, ``spacc:``, ``spevl:``) provide
  tamper-evidence against accidental edits and inconsistent re-seals, not keyed
  cryptographic signatures. ``verify_evaluation_receipt`` and
  ``export_draft_verify_kg_triples`` re-derive/verify every verdict, count,
  interval, and cost claim before accepting or projecting.
- ``absence_claimable`` is strictly ``False`` on every verdict, record, and
  export; unknown is never safe/absent/unrestricted.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Any
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "speculative_draft.policy/1"
DRAFT_SCHEMA = "speculative_draft.draft/1"
VERIFY_SCHEMA = "speculative_draft.verify/1"
CLASS_ACCEPTANCE_SCHEMA = "speculative_draft.class_acceptance/1"
EVALUATION_SCHEMA = "speculative_draft.evaluation/1"
KG_TRIPLES_SCHEMA = "speculative_draft.kg_triples/1"

DRAFT_SEAL_PREFIX = "spdft:"
VERIFY_SEAL_PREFIX = "spvrf:"
ACCEPTANCE_SEAL_PREFIX = "spacc:"
EVALUATION_SEAL_PREFIX = "spevl:"

DRAFT_MODES: tuple[str, ...] = ("fresh_draft", "prompt_lookup")
STEP_DECISIONS: tuple[str, ...] = ("accept", "reject")
COST_STATUSES: tuple[str, ...] = ("known", "partial", "unknown")
STEERING_KINDS: tuple[str, ...] = ("note", "redirect", "halt")
VERDICTS: tuple[str, ...] = (
    "verified",
    "rejected",
    "unverified",
    "halted",
    "redirected",
    "incomplete",
    "stale",
    "unknown",
    "blocked",
)

WIRED_SURFACES: tuple[str, ...] = (
    "step_budget_governor",
    "budget_ledger",
    "capability_scorecard",
)
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_model_gateway_drafter",
    "live_mtp_head",
    "live_tool_execution_sandbox",
    "auto_prompt_lookup_daemon",
)
VALID_SURFACES: tuple[str, ...] = WIRED_SURFACES + ("generic_fixture",)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "authoritative",
        "optimal",
        "approved",
        "trusted",
        "fresh",
    }
)

VALID_REASON_CLASSES: frozenset[str] = frozenset(
    {
        "verified_match",
        "invalid_tool_call",
        "scope_violation",
        "policy_violation",
        "stale_lookup",
        "missing_citation",
        "steering_interrupt",
        "cost_unverified",
        "unverifiable",
        "draft_defect",
        "other_rejection",
    }
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_DRAFT_SEAL_RX = re.compile(r"^spdft:[0-9a-f]{64}$")
_VERIFY_SEAL_RX = re.compile(r"^spvrf:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^spevl:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_SAFE_INT = 1_000_000_000
MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_TEXT_CHARS = 2_048

# Hard policy floors / ceilings / defaults (null policy never weaker than defaults).
MIN_CASES_FLOOR = 2
MIN_CASES_CEILING = 10_000
ACCEPTANCE_THRESHOLD_FLOOR = 0.10
ACCEPTANCE_THRESHOLD_CEILING = 0.99
MIN_REPETITION_SAMPLES_FLOOR = 2
MIN_REPETITION_SAMPLES_CEILING = 10_000
REPETITION_THRESHOLD_FLOOR = 0.10
REPETITION_THRESHOLD_CEILING = 0.99
MAX_DRAFT_STEPS_FLOOR = 1
MAX_DRAFT_STEPS_CEILING = 1_000
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 30 * 86_400

SUPPORTED_CONFIDENCE_LEVELS: dict[str, float] = {
    "0.90": 1.6448536269514722,
    "0.95": 1.959963984540054,
    "0.99": 2.5758293035489004,
}

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "min_cases": 3,
    "acceptance_threshold": 0.60,
    "confidence_level": 0.95,
    "min_repetition_samples": 3,
    "repetition_threshold": 0.50,
    "max_draft_steps_per_batch": 32,
    "max_record_age_seconds": 86_400,
    "require_distinct_verifier": True,
    "atomic_batch": True,
    "require_source_citations_for_lookup": True,
}

ALLOWED_POLICY_KEYS = frozenset(DEFAULT_POLICY)
ALLOWED_PROVENANCE_KEYS = frozenset({"source_label", "recorded_at_utc", "derivation"})
ALLOWED_COST_KEYS = frozenset({"tokens", "duration_seconds", "cost_status"})
ALLOWED_STEP_KEYS = frozenset({"step_id", "kind", "action", "payload_digest", "executed", "side_effect_applied", "pre_verified"})
ALLOWED_CITATION_KEYS = frozenset({"source_id", "passage_digest", "source_surface"})
ALLOWED_DRAFT_KEYS = frozenset(
    {
        "schema",
        "draft_id",
        "task_id",
        "task_class",
        "surface",
        "drafter_id",
        "draft_mode",
        "drafted_steps",
        "source_citations",
        "draft_cost",
        "created_at_utc",
        "provenance",
        "declared_label",
        "declared_scope",
        "executed_pre_verify",
        "draft_seal",
    }
)
ALLOWED_DECISION_KEYS = frozenset({"step_id", "decision", "reason_class", "note"})
ALLOWED_STEERING_KEYS = frozenset({"event_id", "boundary", "kind", "reason", "recorded_at_utc"})
ALLOWED_VERIFY_KEYS = frozenset(
    {
        "schema",
        "verify_id",
        "draft_id",
        "draft_seal",
        "task_id",
        "task_class",
        "surface",
        "verifier_id",
        "decisions",
        "verifier_cost",
        "baseline_cost",
        "steering_events",
        "verified_at_utc",
        "provenance",
        "declared_label",
        "verify_seal",
    }
)
ALLOWED_REPETITION_KEYS = frozenset({"task_class", "observation_id", "repeated", "source_digest"})
ALLOWED_PRIOR_CLASS_STATE_KEYS = frozenset({"task_class", "disabled", "disabled_at_utc", "reason"})

SPECULATIVE_DRAFT_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (spdft:/spvrf:/spacc:/spevl:) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; verify_evaluation_receipt re-derives every verdict, interval, and cost status from source records.",
    "Drafter identity and verifier identity are recorded claims with declared provenance, never attested identity (drafter_is_claim_not_attestation is always true).",
    "absence_claimable is strictly false on every draft, verify record, class acceptance record, evaluation, and KG export; unknown is never safe, absent, or unrestricted.",
    "Atomic batch commit is a hard policy floor: any rejected step or halt/redirect steering event at the verify boundary blocks silent partial commit of the batch.",
    "Draft and verifier cost are tracked separately; unknown, partial, or omitted cost is never coerced to 0 and blocks any cost-savings claim.",
    "Offline/fixture scope only: no model inference, no MTP head execution, no live tool execution, and no live gateway probing are performed.",
    "Wired surfaces: step_budget_governor, budget_ledger, capability_scorecard. De-scoped (unwired) surfaces: live_model_gateway_drafter, live_mtp_head, live_tool_execution_sandbox, auto_prompt_lookup_daemon.",
)


class SpeculativeDraftFailure(ValueError):
    """Structured rejection for invalid types, policy flips, forgery, replay, or execution abuse."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_strict_finite_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise SpeculativeDraftFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_json_constant(token: str) -> Any:
    raise SpeculativeDraftFailure("non_finite_json_number", f"Rejected JSON constant: {token!r}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise SpeculativeDraftFailure("type_error", "raw_text must be a str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise SpeculativeDraftFailure("oversize_input", f"JSON exceeds max_bytes={max_bytes}")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_dup_keys,
            parse_constant=_reject_json_constant,
        )
    except SpeculativeDraftFailure:
        raise
    except (json.JSONDecodeError, ValueError) as exc:
        raise SpeculativeDraftFailure("malformed_json", str(exc)) from exc


def _check_unknown_keys(obj: Mapping[str, Any], allowed: frozenset[str], ctx: str) -> None:
    unknown = sorted(set(obj.keys()) - allowed)
    if unknown:
        raise SpeculativeDraftFailure("unknown_key", f"Unknown key(s) in {ctx}: {unknown}")


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise SpeculativeDraftFailure("type_error", f"{field} must be a strict str")
    if not _SAFE_ID_RX.match(val):
        raise SpeculativeDraftFailure("invalid_id", f"{field} failed ASCII-safe ID check: {val!r}")
    return val


def _check_label_opt(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise SpeculativeDraftFailure("type_error", f"{field} must be str or null")
    if not _SAFE_ID_RX.match(val):
        raise SpeculativeDraftFailure("invalid_label", f"{field} failed ASCII-safe label check: {val!r}")
    return val


def _check_text_opt(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise SpeculativeDraftFailure("type_error", f"{field} must be str or null")
    if len(val) > MAX_TEXT_CHARS:
        raise SpeculativeDraftFailure("oversize_field", f"{field} exceeds {MAX_TEXT_CHARS} chars")
    return val


def _check_digest(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _DIGEST_RX.match(val):
        raise SpeculativeDraftFailure("invalid_digest", f"{field} must match sha256:<64hex>")
    return val


def _check_strict_int_range(val: Any, field: str, lo: int, hi: int) -> int:
    if not _is_strict_int(val):
        raise SpeculativeDraftFailure("type_error", f"{field} must be a strict int (no bool/float/str)")
    if val < lo or val > hi:
        raise SpeculativeDraftFailure("out_of_bounds", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _check_strict_float_range(val: Any, field: str, lo: float, hi: float) -> float:
    if not _is_strict_finite_number(val):
        raise SpeculativeDraftFailure("type_error", f"{field} must be a finite number (no bool/NaN/Inf/str)")
    fval = float(val)
    if fval < lo or fval > hi:
        raise SpeculativeDraftFailure("out_of_bounds", f"{field}={fval} outside [{lo}, {hi}]")
    return fval


def parse_iso_utc(raw: Any, field: str) -> datetime:
    if not isinstance(raw, str) or not _ISO_DT_Z_RX.match(raw):
        raise SpeculativeDraftFailure("invalid_timestamp", f"{field} must match YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise SpeculativeDraftFailure("invalid_timestamp", f"{field} invalid calendar timestamp: {raw!r}") from exc


def wilson_score_interval(successes: int, total: int, confidence_level: float = 0.95) -> dict[str, Any]:
    """Compute exact Wilson score confidence interval (pure stdlib)."""
    if not _is_strict_int(successes) or not _is_strict_int(total):
        raise SpeculativeDraftFailure("type_error", "Wilson successes/total must be strict ints")
    if total < 0 or successes < 0 or successes > total:
        raise SpeculativeDraftFailure("out_of_bounds", f"Invalid Wilson inputs: successes={successes}, total={total}")
    z_key = f"{float(confidence_level):.2f}"
    if z_key not in SUPPORTED_CONFIDENCE_LEVELS:
        raise SpeculativeDraftFailure("invalid_confidence_level", f"Unsupported confidence_level: {confidence_level!r}")
    if total == 0:
        return {
            "point_estimate": None,
            "ci_lower": None,
            "ci_upper": None,
            "confidence_level": float(z_key),
            "successes": 0,
            "total": 0,
        }
    z = SUPPORTED_CONFIDENCE_LEVELS[z_key]
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)) / denom
    lo = max(0.0, center - half)
    hi = min(1.0, center + half)
    return {
        "point_estimate": round(p, 6),
        "ci_lower": round(lo, 6),
        "ci_upper": round(hi, 6),
        "confidence_level": float(z_key),
        "successes": successes,
        "total": total,
    }


def validate_policy(raw: Any) -> dict[str, Any]:
    """Validate policy with hard floors. ``None`` yields bounded defaults (never weaker)."""
    if raw is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(raw, Mapping):
        raise SpeculativeDraftFailure("type_error", "policy must be an object or null")
    _check_unknown_keys(raw, ALLOWED_POLICY_KEYS, "policy")
    if "schema" in raw and raw["schema"] != POLICY_SCHEMA:
        raise SpeculativeDraftFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    def _no_null(key: str, default: Any) -> Any:
        if key in raw:
            if raw[key] is None:
                raise SpeculativeDraftFailure("null_policy_field", f"policy.{key} cannot be null")
            return raw[key]
        return default

    min_cases = _check_strict_int_range(
        _no_null("min_cases", DEFAULT_POLICY["min_cases"]),
        "policy.min_cases",
        MIN_CASES_FLOOR,
        MIN_CASES_CEILING,
    )
    acc_thresh = _check_strict_float_range(
        _no_null("acceptance_threshold", DEFAULT_POLICY["acceptance_threshold"]),
        "policy.acceptance_threshold",
        ACCEPTANCE_THRESHOLD_FLOOR,
        ACCEPTANCE_THRESHOLD_CEILING,
    )
    raw_conf = _no_null("confidence_level", DEFAULT_POLICY["confidence_level"])
    if not _is_strict_finite_number(raw_conf):
        raise SpeculativeDraftFailure("type_error", "policy.confidence_level must be a finite number")
    conf_key = f"{float(raw_conf):.2f}"
    if conf_key not in SUPPORTED_CONFIDENCE_LEVELS:
        raise SpeculativeDraftFailure(
            "invalid_confidence_level",
            f"policy.confidence_level must be one of {sorted(SUPPORTED_CONFIDENCE_LEVELS)}",
        )
    min_rep = _check_strict_int_range(
        _no_null("min_repetition_samples", DEFAULT_POLICY["min_repetition_samples"]),
        "policy.min_repetition_samples",
        MIN_REPETITION_SAMPLES_FLOOR,
        MIN_REPETITION_SAMPLES_CEILING,
    )
    rep_thresh = _check_strict_float_range(
        _no_null("repetition_threshold", DEFAULT_POLICY["repetition_threshold"]),
        "policy.repetition_threshold",
        REPETITION_THRESHOLD_FLOOR,
        REPETITION_THRESHOLD_CEILING,
    )
    max_steps = _check_strict_int_range(
        _no_null("max_draft_steps_per_batch", DEFAULT_POLICY["max_draft_steps_per_batch"]),
        "policy.max_draft_steps_per_batch",
        MAX_DRAFT_STEPS_FLOOR,
        MAX_DRAFT_STEPS_CEILING,
    )
    max_age = _check_strict_int_range(
        _no_null("max_record_age_seconds", DEFAULT_POLICY["max_record_age_seconds"]),
        "policy.max_record_age_seconds",
        MAX_RECORD_AGE_FLOOR,
        MAX_RECORD_AGE_CEILING,
    )

    for floor_bool in ("require_distinct_verifier", "atomic_batch", "require_source_citations_for_lookup"):
        val = _no_null(floor_bool, True)
        if not isinstance(val, bool):
            raise SpeculativeDraftFailure("type_error", f"policy.{floor_bool} must be a strict bool")
        if val is not True:
            raise SpeculativeDraftFailure("policy_floor_violation", f"policy.{floor_bool} cannot be false")

    return {
        "schema": POLICY_SCHEMA,
        "min_cases": min_cases,
        "acceptance_threshold": round(acc_thresh, 6),
        "confidence_level": float(conf_key),
        "min_repetition_samples": min_rep,
        "repetition_threshold": round(rep_thresh, 6),
        "max_draft_steps_per_batch": max_steps,
        "max_record_age_seconds": max_age,
        "require_distinct_verifier": True,
        "atomic_batch": True,
        "require_source_citations_for_lookup": True,
    }


def _validate_provenance(raw: Any, ctx: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise SpeculativeDraftFailure("type_error", f"{ctx} must be an object")
    _check_unknown_keys(raw, ALLOWED_PROVENANCE_KEYS, ctx)
    source_label = _check_clean_id(raw.get("source_label"), f"{ctx}.source_label")
    recorded_at_utc = raw.get("recorded_at_utc")
    parse_iso_utc(recorded_at_utc, f"{ctx}.recorded_at_utc")
    derivation = _check_clean_id(raw.get("derivation"), f"{ctx}.derivation")
    return {
        "source_label": source_label,
        "recorded_at_utc": recorded_at_utc,
        "derivation": derivation,
    }


def _validate_cost(raw: Any, ctx: str, *, allow_none: bool = True) -> dict[str, Any]:
    """Validate cost record strictly. Unknown/missing cost is NEVER coerced to 0."""
    if raw is None:
        if not allow_none:
            raise SpeculativeDraftFailure("missing_cost", f"{ctx} cannot be null")
        return {"tokens": None, "duration_seconds": None, "cost_status": "unknown"}
    if not isinstance(raw, Mapping):
        raise SpeculativeDraftFailure("type_error", f"{ctx} must be an object or null")
    _check_unknown_keys(raw, ALLOWED_COST_KEYS, ctx)

    raw_status = raw.get("cost_status")
    if raw_status is not None:
        if not isinstance(raw_status, str) or raw_status not in COST_STATUSES:
            raise SpeculativeDraftFailure("invalid_cost_status", f"{ctx}.cost_status invalid: {raw_status!r}")

    raw_tok = raw.get("tokens")
    tokens = None if raw_tok is None else _check_strict_int_range(raw_tok, f"{ctx}.tokens", 0, MAX_SAFE_INT)
    raw_dur = raw.get("duration_seconds")
    duration = (
        None
        if raw_dur is None
        else round(_check_strict_float_range(raw_dur, f"{ctx}.duration_seconds", 0.0, float(MAX_SAFE_INT)), 6)
    )

    if raw_status is None:
        if tokens is None and duration is None:
            status = "unknown"
        elif tokens is None or duration is None:
            status = "partial"
        else:
            status = "known"
    else:
        status = raw_status
        if status == "unknown" and (tokens is not None or duration is not None):
            raise SpeculativeDraftFailure("cost_status_contradiction", f"{ctx}: cost_status='unknown' must have null amounts")
        if status == "known" and (tokens is None or duration is None):
            raise SpeculativeDraftFailure("cost_status_contradiction", f"{ctx}: cost_status='known' requires non-null tokens and duration_seconds")

    return {"tokens": tokens, "duration_seconds": duration, "cost_status": status}


def _validate_step(raw: Any, idx: int) -> dict[str, Any]:
    ctx = f"drafted_steps[{idx}]"
    if not isinstance(raw, Mapping):
        raise SpeculativeDraftFailure("type_error", f"{ctx} must be an object")
    _check_unknown_keys(raw, ALLOWED_STEP_KEYS, ctx)
    step_id = _check_clean_id(raw.get("step_id"), f"{ctx}.step_id")
    kind = _check_clean_id(raw.get("kind"), f"{ctx}.kind")
    action = _check_clean_id(raw.get("action"), f"{ctx}.action")
    payload_digest = _check_digest(raw.get("payload_digest"), f"{ctx}.payload_digest")

    for exec_flag in ("executed", "side_effect_applied", "pre_verified"):
        if exec_flag in raw:
            val = raw[exec_flag]
            if not isinstance(val, bool):
                raise SpeculativeDraftFailure("type_error", f"{ctx}.{exec_flag} must be a strict bool")
            if val is True:
                raise SpeculativeDraftFailure(
                    "pre_verify_execution_forbidden",
                    f"{ctx}.{exec_flag}=true rejected: drafted steps must never execute pre-verify",
                )

    return {
        "step_id": step_id,
        "kind": kind,
        "action": action,
        "payload_digest": payload_digest,
        "executed": False,
        "side_effect_applied": False,
        "pre_verified": False,
    }


def _validate_citation(raw: Any, idx: int) -> dict[str, Any]:
    ctx = f"source_citations[{idx}]"
    if not isinstance(raw, Mapping):
        raise SpeculativeDraftFailure("type_error", f"{ctx} must be an object")
    _check_unknown_keys(raw, ALLOWED_CITATION_KEYS, ctx)
    source_id = _check_clean_id(raw.get("source_id"), f"{ctx}.source_id")
    passage_digest = _check_digest(raw.get("passage_digest"), f"{ctx}.passage_digest")
    source_surface = _check_clean_id(raw.get("source_surface"), f"{ctx}.source_surface")
    return {
        "source_id": source_id,
        "passage_digest": passage_digest,
        "source_surface": source_surface,
    }


def _draft_seal_body(draft: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in draft.items() if k != "draft_seal"}


def compute_draft_seal(draft: Mapping[str, Any]) -> str:
    return DRAFT_SEAL_PREFIX + sha256_hex(canonical_json(_draft_seal_body(draft)))


def _verify_seal_body(verify_rec: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in verify_rec.items() if k != "verify_seal"}


def compute_verify_seal(verify_rec: Mapping[str, Any]) -> str:
    return VERIFY_SEAL_PREFIX + sha256_hex(canonical_json(_verify_seal_body(verify_rec)))


def _eval_seal_body(report: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in report.items() if k != "evaluation_seal"}


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    return EVALUATION_SEAL_PREFIX + sha256_hex(canonical_json(_eval_seal_body(report)))


def build_draft_record(
    *,
    draft_id: str,
    task_id: str,
    task_class: str,
    surface: str,
    drafter_id: str,
    draft_mode: str,
    drafted_steps: Sequence[Mapping[str, Any]],
    draft_cost: Mapping[str, Any] | None,
    created_at_utc: str,
    provenance: Mapping[str, Any],
    source_citations: Sequence[Mapping[str, Any]] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Build and seal a canonical speculative draft record (never executed pre-verify)."""
    did = _check_clean_id(draft_id, "draft.draft_id")
    tid = _check_clean_id(task_id, "draft.task_id")
    tcls = _check_clean_id(task_class, "draft.task_class")
    if not isinstance(surface, str) or surface not in VALID_SURFACES:
        raise SpeculativeDraftFailure("invalid_surface", f"draft.surface must be one of {VALID_SURFACES!r}")
    dr_id = _check_clean_id(drafter_id, "draft.drafter_id")
    if not isinstance(draft_mode, str) or draft_mode not in DRAFT_MODES:
        raise SpeculativeDraftFailure("invalid_draft_mode", f"draft.draft_mode must be one of {DRAFT_MODES!r}")
    parse_iso_utc(created_at_utc, "draft.created_at_utc")
    prov = _validate_provenance(provenance, "draft.provenance")
    cost = _validate_cost(draft_cost, "draft.draft_cost", allow_none=True)
    label = _check_label_opt(declared_label, "draft.declared_label")
    scope = _check_label_opt(declared_scope, "draft.declared_scope")

    if not isinstance(drafted_steps, Sequence) or isinstance(drafted_steps, (str, bytes)):
        raise SpeculativeDraftFailure("type_error", "draft.drafted_steps must be a list")
    norm_steps: list[dict[str, Any]] = []
    seen_sids: set[str] = set()
    for idx, raw_st in enumerate(drafted_steps):
        st = _validate_step(raw_st, idx)
        if st["step_id"] in seen_sids:
            raise SpeculativeDraftFailure("duplicate_step_id", f"Duplicate step_id in draft {did!r}: {st['step_id']!r}")
        seen_sids.add(st["step_id"])
        norm_steps.append(st)
    norm_steps.sort(key=lambda s: s["step_id"])

    norm_cites: list[dict[str, Any]] = []
    if source_citations is not None:
        if not isinstance(source_citations, Sequence) or isinstance(source_citations, (str, bytes)):
            raise SpeculativeDraftFailure("type_error", "draft.source_citations must be a list or null")
        for idx, raw_c in enumerate(source_citations):
            norm_cites.append(_validate_citation(raw_c, idx))
        norm_cites.sort(key=lambda c: (c["source_id"], c["passage_digest"]))

    rec: dict[str, Any] = {
        "schema": DRAFT_SCHEMA,
        "draft_id": did,
        "task_id": tid,
        "task_class": tcls,
        "surface": surface,
        "drafter_id": dr_id,
        "draft_mode": draft_mode,
        "drafted_steps": norm_steps,
        "source_citations": norm_cites,
        "draft_cost": cost,
        "created_at_utc": created_at_utc,
        "provenance": prov,
        "declared_label": label,
        "declared_scope": scope,
        "executed_pre_verify": False,
    }
    rec["draft_seal"] = compute_draft_seal(rec)
    return rec


def build_verify_record(
    *,
    verify_id: str,
    draft: Mapping[str, Any],
    verifier_id: str,
    decisions: Sequence[Mapping[str, Any]],
    verifier_cost: Mapping[str, Any] | None,
    verified_at_utc: str,
    provenance: Mapping[str, Any],
    baseline_cost: Mapping[str, Any] | None = None,
    steering_events: Sequence[Mapping[str, Any]] | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Build and seal a verifier batch record bound to an exact draft record."""
    if not isinstance(draft, Mapping):
        raise SpeculativeDraftFailure("type_error", "draft must be an object")
    vid = _check_clean_id(verify_id, "verify.verify_id")
    ver_id = _check_clean_id(verifier_id, "verify.verifier_id")
    parse_iso_utc(verified_at_utc, "verify.verified_at_utc")
    prov = _validate_provenance(provenance, "verify.provenance")
    v_cost = _validate_cost(verifier_cost, "verify.verifier_cost", allow_none=True)
    b_cost = None if baseline_cost is None else _validate_cost(baseline_cost, "verify.baseline_cost", allow_none=False)
    label = _check_label_opt(declared_label, "verify.declared_label")

    norm_decs: list[dict[str, Any]] = []
    if not isinstance(decisions, Sequence) or isinstance(decisions, (str, bytes)):
        raise SpeculativeDraftFailure("type_error", "verify.decisions must be a list")
    for idx, raw_d in enumerate(decisions):
        if not isinstance(raw_d, Mapping):
            raise SpeculativeDraftFailure("type_error", f"verify.decisions[{idx}] must be an object")
        _check_unknown_keys(raw_d, ALLOWED_DECISION_KEYS, f"verify.decisions[{idx}]")
        sid = _check_clean_id(raw_d.get("step_id"), f"verify.decisions[{idx}].step_id")
        dec = raw_d.get("decision")
        if not isinstance(dec, str) or dec not in STEP_DECISIONS:
            raise SpeculativeDraftFailure("invalid_decision", f"verify.decisions[{idx}].decision must be accept/reject")
        rcls = raw_d.get("reason_class")
        if not isinstance(rcls, str) or rcls not in VALID_REASON_CLASSES:
            raise SpeculativeDraftFailure("invalid_reason_class", f"verify.decisions[{idx}].reason_class invalid: {rcls!r}")
        note = _check_text_opt(raw_d.get("note"), f"verify.decisions[{idx}].note")
        norm_decs.append({"step_id": sid, "decision": dec, "reason_class": rcls, "note": note})
    norm_decs.sort(key=lambda d: d["step_id"])

    norm_steer: list[dict[str, Any]] = []
    if steering_events is not None:
        if not isinstance(steering_events, Sequence) or isinstance(steering_events, (str, bytes)):
            raise SpeculativeDraftFailure("type_error", "verify.steering_events must be a list or null")
        for idx, raw_s in enumerate(steering_events):
            norm_steer.append(_validate_steering_event(raw_s, idx))
        norm_steer.sort(key=lambda s: s["event_id"])

    rec: dict[str, Any] = {
        "schema": VERIFY_SCHEMA,
        "verify_id": vid,
        "draft_id": draft["draft_id"],
        "draft_seal": draft["draft_seal"],
        "task_id": draft["task_id"],
        "task_class": draft["task_class"],
        "surface": draft["surface"],
        "verifier_id": ver_id,
        "decisions": norm_decs,
        "verifier_cost": v_cost,
        "baseline_cost": b_cost,
        "steering_events": norm_steer,
        "verified_at_utc": verified_at_utc,
        "provenance": prov,
        "declared_label": label,
    }
    rec["verify_seal"] = compute_verify_seal(rec)
    return rec


def _validate_steering_event(raw: Any, idx: int) -> dict[str, Any]:
    ctx = f"steering_events[{idx}]"
    if not isinstance(raw, Mapping):
        raise SpeculativeDraftFailure("type_error", f"{ctx} must be an object")
    _check_unknown_keys(raw, ALLOWED_STEERING_KEYS, ctx)
    event_id = _check_clean_id(raw.get("event_id"), f"{ctx}.event_id")
    boundary = raw.get("boundary")
    if boundary != "verify_boundary":
        raise SpeculativeDraftFailure(
            "mid_draft_steering_forbidden",
            f"{ctx}.boundary={boundary!r} rejected: steering must land strictly at 'verify_boundary'",
        )
    kind = raw.get("kind")
    if not isinstance(kind, str) or kind not in STEERING_KINDS:
        raise SpeculativeDraftFailure("invalid_steering_kind", f"{ctx}.kind must be one of {STEERING_KINDS!r}")
    reason = _check_clean_id(raw.get("reason"), f"{ctx}.reason")
    rec_at = raw.get("recorded_at_utc")
    parse_iso_utc(rec_at, f"{ctx}.recorded_at_utc")
    return {
        "event_id": event_id,
        "boundary": "verify_boundary",
        "kind": kind,
        "reason": reason,
        "recorded_at_utc": rec_at,
    }


def _validate_draft_record(raw: Any, idx: int, eff_policy: Mapping[str, Any]) -> dict[str, Any]:
    ctx = f"drafts[{idx}]"
    if not isinstance(raw, Mapping):
        raise SpeculativeDraftFailure("type_error", f"{ctx} must be an object")
    _check_unknown_keys(raw, ALLOWED_DRAFT_KEYS, ctx)
    if raw.get("schema") != DRAFT_SCHEMA:
        raise SpeculativeDraftFailure("invalid_schema", f"{ctx}.schema must be {DRAFT_SCHEMA!r}")
    seal = raw.get("draft_seal")
    if not isinstance(seal, str) or not _DRAFT_SEAL_RX.match(seal):
        raise SpeculativeDraftFailure("invalid_draft_seal", f"{ctx}.draft_seal missing or malformed")
    if compute_draft_seal(raw) != seal:
        raise SpeculativeDraftFailure("forged_draft_seal", f"{ctx}.draft_seal mismatch against canonical body")

    did = _check_clean_id(raw.get("draft_id"), f"{ctx}.draft_id")
    tid = _check_clean_id(raw.get("task_id"), f"{ctx}.task_id")
    tcls = _check_clean_id(raw.get("task_class"), f"{ctx}.task_class")
    surface = raw.get("surface")
    if not isinstance(surface, str) or surface not in VALID_SURFACES:
        raise SpeculativeDraftFailure("invalid_surface", f"{ctx}.surface invalid: {surface!r}")
    drafter_id = _check_clean_id(raw.get("drafter_id"), f"{ctx}.drafter_id")
    draft_mode = raw.get("draft_mode")
    if not isinstance(draft_mode, str) or draft_mode not in DRAFT_MODES:
        raise SpeculativeDraftFailure("invalid_draft_mode", f"{ctx}.draft_mode invalid: {draft_mode!r}")

    exec_pre = raw.get("executed_pre_verify")
    if not isinstance(exec_pre, bool) or exec_pre is True:
        raise SpeculativeDraftFailure(
            "pre_verify_execution_forbidden",
            f"{ctx}.executed_pre_verify must be strictly false",
        )

    parse_iso_utc(raw.get("created_at_utc"), f"{ctx}.created_at_utc")
    prov = _validate_provenance(raw.get("provenance"), f"{ctx}.provenance")
    cost = _validate_cost(raw.get("draft_cost"), f"{ctx}.draft_cost", allow_none=True)
    label = _check_label_opt(raw.get("declared_label"), f"{ctx}.declared_label")
    scope = _check_label_opt(raw.get("declared_scope"), f"{ctx}.declared_scope")

    raw_steps = raw.get("drafted_steps")
    if not isinstance(raw_steps, Sequence) or isinstance(raw_steps, (str, bytes)):
        raise SpeculativeDraftFailure("type_error", f"{ctx}.drafted_steps must be a list")
    if len(raw_steps) > eff_policy["max_draft_steps_per_batch"]:
        raise SpeculativeDraftFailure(
            "draft_step_limit_exceeded",
            f"{ctx} has {len(raw_steps)} steps > max_draft_steps_per_batch={eff_policy['max_draft_steps_per_batch']}",
        )
    steps: list[dict[str, Any]] = []
    seen_sids: set[str] = set()
    for s_idx, raw_st in enumerate(raw_steps):
        st = _validate_step(raw_st, s_idx)
        if st["step_id"] in seen_sids:
            raise SpeculativeDraftFailure("duplicate_step_id", f"{ctx}: duplicate step_id {st['step_id']!r}")
        seen_sids.add(st["step_id"])
        steps.append(st)
    steps.sort(key=lambda s: s["step_id"])

    raw_cites = raw.get("source_citations")
    if raw_cites is None:
        cites: list[dict[str, Any]] = []
    elif not isinstance(raw_cites, Sequence) or isinstance(raw_cites, (str, bytes)):
        raise SpeculativeDraftFailure("type_error", f"{ctx}.source_citations must be a list or null")
    else:
        cites = [_validate_citation(rc, c_idx) for c_idx, rc in enumerate(raw_cites)]
        cites.sort(key=lambda c: (c["source_id"], c["passage_digest"]))

    return {
        "schema": DRAFT_SCHEMA,
        "draft_id": did,
        "task_id": tid,
        "task_class": tcls,
        "surface": surface,
        "drafter_id": drafter_id,
        "draft_mode": draft_mode,
        "drafted_steps": steps,
        "source_citations": cites,
        "draft_cost": cost,
        "created_at_utc": raw["created_at_utc"],
        "provenance": prov,
        "declared_label": label,
        "declared_scope": scope,
        "executed_pre_verify": False,
        "draft_seal": seal,
    }


def _validate_verify_record(raw: Any, idx: int) -> dict[str, Any]:
    ctx = f"verifications[{idx}]"
    if not isinstance(raw, Mapping):
        raise SpeculativeDraftFailure("type_error", f"{ctx} must be an object")
    _check_unknown_keys(raw, ALLOWED_VERIFY_KEYS, ctx)
    if raw.get("schema") != VERIFY_SCHEMA:
        raise SpeculativeDraftFailure("invalid_schema", f"{ctx}.schema must be {VERIFY_SCHEMA!r}")
    seal = raw.get("verify_seal")
    if not isinstance(seal, str) or not _VERIFY_SEAL_RX.match(seal):
        raise SpeculativeDraftFailure("invalid_verify_seal", f"{ctx}.verify_seal missing or malformed")
    if compute_verify_seal(raw) != seal:
        raise SpeculativeDraftFailure("forged_verify_seal", f"{ctx}.verify_seal mismatch against canonical body")

    vid = _check_clean_id(raw.get("verify_id"), f"{ctx}.verify_id")
    did = _check_clean_id(raw.get("draft_id"), f"{ctx}.draft_id")
    dseal = raw.get("draft_seal")
    if not isinstance(dseal, str) or not _DRAFT_SEAL_RX.match(dseal):
        raise SpeculativeDraftFailure("invalid_draft_seal", f"{ctx}.draft_seal malformed")
    tid = _check_clean_id(raw.get("task_id"), f"{ctx}.task_id")
    tcls = _check_clean_id(raw.get("task_class"), f"{ctx}.task_class")
    surface = raw.get("surface")
    if not isinstance(surface, str) or surface not in VALID_SURFACES:
        raise SpeculativeDraftFailure("invalid_surface", f"{ctx}.surface invalid: {surface!r}")
    ver_id = _check_clean_id(raw.get("verifier_id"), f"{ctx}.verifier_id")
    parse_iso_utc(raw.get("verified_at_utc"), f"{ctx}.verified_at_utc")
    prov = _validate_provenance(raw.get("provenance"), f"{ctx}.provenance")
    v_cost = _validate_cost(raw.get("verifier_cost"), f"{ctx}.verifier_cost", allow_none=True)
    b_cost = None if raw.get("baseline_cost") is None else _validate_cost(raw.get("baseline_cost"), f"{ctx}.baseline_cost", allow_none=False)
    label = _check_label_opt(raw.get("declared_label"), f"{ctx}.declared_label")

    raw_decs = raw.get("decisions")
    if not isinstance(raw_decs, Sequence) or isinstance(raw_decs, (str, bytes)):
        raise SpeculativeDraftFailure("type_error", f"{ctx}.decisions must be a list")
    decisions: list[dict[str, Any]] = []
    seen_sids: set[str] = set()
    for d_idx, raw_d in enumerate(raw_decs):
        if not isinstance(raw_d, Mapping):
            raise SpeculativeDraftFailure("type_error", f"{ctx}.decisions[{d_idx}] must be an object")
        _check_unknown_keys(raw_d, ALLOWED_DECISION_KEYS, f"{ctx}.decisions[{d_idx}]")
        sid = _check_clean_id(raw_d.get("step_id"), f"{ctx}.decisions[{d_idx}].step_id")
        if sid in seen_sids:
            raise SpeculativeDraftFailure("duplicate_decision_step_id", f"{ctx}: duplicate decision for {sid!r}")
        seen_sids.add(sid)
        dec = raw_d.get("decision")
        if not isinstance(dec, str) or dec not in STEP_DECISIONS:
            raise SpeculativeDraftFailure("invalid_decision", f"{ctx}.decisions[{d_idx}].decision invalid: {dec!r}")
        rcls = raw_d.get("reason_class")
        if not isinstance(rcls, str) or rcls not in VALID_REASON_CLASSES:
            raise SpeculativeDraftFailure("invalid_reason_class", f"{ctx}.decisions[{d_idx}].reason_class invalid: {rcls!r}")
        note = _check_text_opt(raw_d.get("note"), f"{ctx}.decisions[{d_idx}].note")
        decisions.append({"step_id": sid, "decision": dec, "reason_class": rcls, "note": note})
    decisions.sort(key=lambda d: d["step_id"])

    raw_steer = raw.get("steering_events")
    if raw_steer is None:
        steer: list[dict[str, Any]] = []
    elif not isinstance(raw_steer, Sequence) or isinstance(raw_steer, (str, bytes)):
        raise SpeculativeDraftFailure("type_error", f"{ctx}.steering_events must be a list or null")
    else:
        steer = [_validate_steering_event(rs, s_idx) for s_idx, rs in enumerate(raw_steer)]
        seen_ev: set[str] = set()
        for s in steer:
            if s["event_id"] in seen_ev:
                raise SpeculativeDraftFailure("duplicate_steering_event_id", f"{ctx}: duplicate steering event {s['event_id']!r}")
            seen_ev.add(s["event_id"])
        steer.sort(key=lambda s: s["event_id"])

    return {
        "schema": VERIFY_SCHEMA,
        "verify_id": vid,
        "draft_id": did,
        "draft_seal": dseal,
        "task_id": tid,
        "task_class": tcls,
        "surface": surface,
        "verifier_id": ver_id,
        "decisions": decisions,
        "verifier_cost": v_cost,
        "baseline_cost": b_cost,
        "steering_events": steer,
        "verified_at_utc": raw["verified_at_utc"],
        "provenance": prov,
        "declared_label": label,
        "verify_seal": seal,
    }


def _validate_repetition_observations(raw: Any) -> dict[str, list[dict[str, Any]]]:
    by_class: dict[str, list[dict[str, Any]]] = {}
    if raw is None:
        return by_class
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise SpeculativeDraftFailure("type_error", "repetition_observations must be a list or null")
    seen_ids: set[str] = set()
    for idx, entry in enumerate(raw):
        ctx = f"repetition_observations[{idx}]"
        if not isinstance(entry, Mapping):
            raise SpeculativeDraftFailure("type_error", f"{ctx} must be an object")
        _check_unknown_keys(entry, ALLOWED_REPETITION_KEYS, ctx)
        tcls = _check_clean_id(entry.get("task_class"), f"{ctx}.task_class")
        oid = _check_clean_id(entry.get("observation_id"), f"{ctx}.observation_id")
        if oid in seen_ids:
            raise SpeculativeDraftFailure("duplicate_repetition_observation_id", f"Duplicate observation_id: {oid!r}")
        seen_ids.add(oid)
        rep = entry.get("repeated")
        if not isinstance(rep, bool):
            raise SpeculativeDraftFailure("type_error", f"{ctx}.repeated must be a strict bool")
        sdig = _check_digest(entry.get("source_digest"), f"{ctx}.source_digest")
        by_class.setdefault(tcls, []).append(
            {"task_class": tcls, "observation_id": oid, "repeated": rep, "source_digest": sdig}
        )
    return by_class


def _validate_prior_class_states(raw: Any) -> dict[str, dict[str, Any]]:
    states: dict[str, dict[str, Any]] = {}
    if raw is None:
        return states
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise SpeculativeDraftFailure("type_error", "prior_class_states must be a list or null")
    for idx, entry in enumerate(raw):
        ctx = f"prior_class_states[{idx}]"
        if not isinstance(entry, Mapping):
            raise SpeculativeDraftFailure("type_error", f"{ctx} must be an object")
        _check_unknown_keys(entry, ALLOWED_PRIOR_CLASS_STATE_KEYS, ctx)
        tcls = _check_clean_id(entry.get("task_class"), f"{ctx}.task_class")
        if tcls in states:
            raise SpeculativeDraftFailure("duplicate_prior_class_state", f"Duplicate prior state for {tcls!r}")
        dis = entry.get("disabled")
        if not isinstance(dis, bool):
            raise SpeculativeDraftFailure("type_error", f"{ctx}.disabled must be a strict bool")
        dat = entry.get("disabled_at_utc")
        if dis:
            parse_iso_utc(dat, f"{ctx}.disabled_at_utc")
        elif dat is not None:
            parse_iso_utc(dat, f"{ctx}.disabled_at_utc")
        reason = _check_clean_id(entry.get("reason"), f"{ctx}.reason")
        states[tcls] = {"task_class": tcls, "disabled": dis, "disabled_at_utc": dat, "reason": reason}
    return states


def evaluate_draft_verify(
    *,
    case_id: str | None = None,
    surface: str | None = "generic_fixture",
    as_of_utc: str | None = None,
    drafts: Sequence[Mapping[str, Any]] | None = None,
    verifications: Sequence[Mapping[str, Any]] | None = None,
    repetition_observations: Sequence[Mapping[str, Any]] | None = None,
    prior_class_states: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate speculative draft-verify batches, class acceptance gates, steering, and cost honesty."""
    eff_policy = validate_policy(policy)
    eff_label = _check_label_opt(declared_label, "declared_label")
    eff_scope = _check_label_opt(declared_scope, "declared_scope")
    eff_case = _check_clean_id(case_id, "case_id") if case_id is not None else "unnamed-case"

    if surface is None:
        eff_surface = "unknown"
    elif not isinstance(surface, str) or surface not in VALID_SURFACES:
        raise SpeculativeDraftFailure("invalid_surface", f"surface must be one of {VALID_SURFACES!r}")
    else:
        eff_surface = surface

    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    rep_by_class = _validate_repetition_observations(repetition_observations)
    prior_states = _validate_prior_class_states(prior_class_states)

    reasons: list[str] = []
    contradictions: list[str] = []
    if eff_surface == "unknown":
        reasons.append("missing_surface")
    if as_of_dt is None:
        reasons.append("missing_as_of_utc")

    if drafts is None:
        norm_drafts: list[dict[str, Any]] = []
        reasons.append("missing_drafts")
    elif not isinstance(drafts, Sequence) or isinstance(drafts, (str, bytes)):
        raise SpeculativeDraftFailure("type_error", "drafts must be a list or null")
    else:
        norm_drafts = [_validate_draft_record(d, i, eff_policy) for i, d in enumerate(drafts)]
        if not norm_drafts:
            reasons.append("empty_drafts")

    # Reject duplicate draft_ids and duplicate step payload digests inside same class?
    # Reject duplicate draft_ids strictly (prevents inflating acceptance denominator).
    drafts_by_id: dict[str, dict[str, Any]] = {}
    for d in norm_drafts:
        if d["draft_id"] in drafts_by_id:
            raise SpeculativeDraftFailure("duplicate_draft_id", f"Duplicate draft_id: {d['draft_id']!r}")
        drafts_by_id[d["draft_id"]] = d

    if verifications is None:
        norm_verifs: list[dict[str, Any]] = []
        reasons.append("missing_verifications")
    elif not isinstance(verifications, Sequence) or isinstance(verifications, (str, bytes)):
        raise SpeculativeDraftFailure("type_error", "verifications must be a list or null")
    else:
        norm_verifs = [_validate_verify_record(v, i) for i, v in enumerate(verifications)]

    verifs_by_draft: dict[str, dict[str, Any]] = {}
    seen_verify_ids: set[str] = set()
    for v in norm_verifs:
        if v["verify_id"] in seen_verify_ids:
            raise SpeculativeDraftFailure("duplicate_verify_id", f"Duplicate verify_id: {v['verify_id']!r}")
        seen_verify_ids.add(v["verify_id"])
        if v["draft_id"] in verifs_by_draft:
            raise SpeculativeDraftFailure("duplicate_verification_for_draft", f"Multiple verifications for draft {v['draft_id']!r}")
        if v["draft_id"] not in drafts_by_id:
            raise SpeculativeDraftFailure("orphan_or_replay_verification", f"Verification {v['verify_id']!r} targets unknown draft {v['draft_id']!r}")
        verifs_by_draft[v["draft_id"]] = v

    # Sort deterministically by draft_id for shuffle invariance.
    sorted_drafts = sorted(norm_drafts, key=lambda d: d["draft_id"])

    # Pre-compute per-class repetition stats for prompt-lookup gating.
    repetition_stats: dict[str, dict[str, Any]] = {}
    for tcls, obs_list in sorted(rep_by_class.items()):
        total_obs = len(obs_list)
        rep_hits = sum(1 for o in obs_list if o["repeated"])
        ci = wilson_score_interval(rep_hits, total_obs, eff_policy["confidence_level"])
        allowed = (
            total_obs >= eff_policy["min_repetition_samples"]
            and ci["ci_lower"] is not None
            and ci["ci_lower"] > eff_policy["repetition_threshold"]
        )
        repetition_stats[tcls] = {
            "task_class": tcls,
            "total_observations": total_obs,
            "repeated_observations": rep_hits,
            "interval": ci,
            "prompt_lookup_allowed": allowed,
        }

    # Evaluate each draft + paired verifier record.
    batch_results: list[dict[str, Any]] = []
    class_accum: dict[str, dict[str, Any]] = {}
    total_draft_steps = 0
    total_committed_steps = 0
    total_accepted_steps = 0
    total_rejected_steps = 0
    total_known_draft_tokens = 0
    total_known_verifier_tokens = 0
    any_unknown_cost = False

    for d in sorted_drafts:
        did = d["draft_id"]
        tcls = d["task_class"]
        d_steps = d["drafted_steps"]
        d_step_ids = [s["step_id"] for s in d_steps]
        step_count = len(d_steps)
        total_draft_steps += step_count

        b_reasons: list[str] = []
        b_contra: list[str] = []

        if eff_surface != "unknown" and d["surface"] != eff_surface:
            raise SpeculativeDraftFailure(
                "cross_surface_draft_replay",
                f"draft {did!r} surface={d['surface']!r} != request surface={eff_surface!r}",
            )

        d_created_dt = parse_iso_utc(d["created_at_utc"], f"draft[{did}].created_at_utc")
        d_prov_dt = parse_iso_utc(d["provenance"]["recorded_at_utc"], f"draft[{did}].provenance.recorded_at_utc")

        draft_stale = False
        if as_of_dt is None:
            b_reasons.append("missing_as_of_utc")
        else:
            d_age = (as_of_dt - d_created_dt).total_seconds()
            dp_age = (as_of_dt - d_prov_dt).total_seconds()
            if d_age < -MAX_FUTURE_SKEW_SECONDS or dp_age < -MAX_FUTURE_SKEW_SECONDS:
                draft_stale = True
                b_reasons.append("draft_timestamp_in_future")
                b_contra.append(f"draft:{did}:timestamp_in_future")
            elif d_age > eff_policy["max_record_age_seconds"]:
                draft_stale = True
                b_reasons.append("draft_stale")
                if d["declared_label"] in FAVOURABLE_LABELS:
                    b_contra.append(f"draft:{did}:label_{d['declared_label']}_contradicts_stale")

        # Prompt-lookup checks (citations + measured repetition).
        lookup_blocked = False
        if d["draft_mode"] == "prompt_lookup":
            if eff_policy["require_source_citations_for_lookup"] and not d["source_citations"]:
                lookup_blocked = True
                b_reasons.append("prompt_lookup_missing_source_citations")
                b_contra.append(f"draft:{did}:prompt_lookup_without_digest_citation")
            rstat = repetition_stats.get(tcls)
            if not rstat or not rstat["prompt_lookup_allowed"]:
                lookup_blocked = True
                b_reasons.append("prompt_lookup_repetition_below_floor")
                b_contra.append(f"draft:{did}:prompt_lookup_without_measured_repetition")

        d_cost = d["draft_cost"]
        if d_cost["cost_status"] != "known":
            any_unknown_cost = True
            b_reasons.append("draft_cost_unknown_or_partial")
        else:
            total_known_draft_tokens += d_cost["tokens"]

        v = verifs_by_draft.get(did)
        if v is None:
            verdict = "unverified"
            b_reasons.append("missing_verifier_record")
            if d["declared_label"] in FAVOURABLE_LABELS:
                b_contra.append(f"draft:{did}:label_{d['declared_label']}_without_verifier_record")
            any_unknown_cost = True
            batch_results.append(
                {
                    "draft_id": did,
                    "verify_id": None,
                    "task_id": d["task_id"],
                    "task_class": tcls,
                    "surface": d["surface"],
                    "drafter_id": d["drafter_id"],
                    "verifier_id": None,
                    "drafter_is_claim_not_attestation": True,
                    "draft_mode": d["draft_mode"],
                    "executed_pre_verify": False,
                    "verdict": verdict,
                    "batch_outcome": "unverified_no_commit",
                    "draft_steps_count": step_count,
                    "accepted_step_count": 0,
                    "rejected_step_count": 0,
                    "committed_step_count": 0,
                    "committed_step_ids": [],
                    "partial_commit_blocked": False,
                    "steering_applied": False,
                    "steering_kinds": [],
                    "step_decisions": [],
                    "source_citation_count": len(d["source_citations"]),
                    "draft_cost": d_cost,
                    "verifier_cost": {"tokens": None, "duration_seconds": None, "cost_status": "unknown"},
                    "baseline_cost": None,
                    "savings_claimable": False,
                    "savings_status": "blocked_unverified",
                    "savings_tokens": None,
                    "draft_seal": d["draft_seal"],
                    "verify_seal": None,
                    "declared_label": d["declared_label"],
                    "label_contradicts_shape": bool(b_contra),
                    "contradictions": sorted(set(b_contra)),
                    "reasons": sorted(set(b_reasons)),
                    "absence_claimable": False,
                }
            )
            contradictions.extend(b_contra)
            continue

        # Bind verification strictly to draft seal, task_id, task_class, surface (anti-replay).
        if v["draft_seal"] != d["draft_seal"]:
            raise SpeculativeDraftFailure("verify_draft_seal_mismatch", f"Verification {v['verify_id']!r} draft_seal mismatch")
        if v["task_id"] != d["task_id"]:
            raise SpeculativeDraftFailure("cross_task_replay", f"Verification {v['verify_id']!r} task_id={v['task_id']!r} != {d['task_id']!r}")
        if v["task_class"] != tcls:
            raise SpeculativeDraftFailure("cross_class_replay", f"Verification {v['verify_id']!r} task_class={v['task_class']!r} != {tcls!r}")
        if v["surface"] != d["surface"]:
            raise SpeculativeDraftFailure("cross_surface_replay", f"Verification {v['verify_id']!r} surface={v['surface']!r} != {d['surface']!r}")
        if eff_policy["require_distinct_verifier"] and v["verifier_id"] == d["drafter_id"]:
            raise SpeculativeDraftFailure("self_verification_forbidden", f"Verifier {v['verifier_id']!r} equals drafter_id")

        v_dt = parse_iso_utc(v["verified_at_utc"], f"verify[{v['verify_id']}].verified_at_utc")
        vp_dt = parse_iso_utc(v["provenance"]["recorded_at_utc"], f"verify[{v['verify_id']}].provenance.recorded_at_utc")
        if v_dt < d_created_dt:
            raise SpeculativeDraftFailure("verify_before_draft", f"Verification {v['verify_id']!r} predates draft {did!r}")

        verify_stale = False
        if as_of_dt is not None:
            v_age = (as_of_dt - v_dt).total_seconds()
            vp_age = (as_of_dt - vp_dt).total_seconds()
            if v_age < -MAX_FUTURE_SKEW_SECONDS or vp_age < -MAX_FUTURE_SKEW_SECONDS:
                verify_stale = True
                b_reasons.append("verify_timestamp_in_future")
                b_contra.append(f"verify:{v['verify_id']}:timestamp_in_future")
            elif v_age > eff_policy["max_record_age_seconds"]:
                verify_stale = True
                b_reasons.append("verify_stale")
                if v["declared_label"] in FAVOURABLE_LABELS:
                    b_contra.append(f"verify:{v['verify_id']}:label_{v['declared_label']}_contradicts_stale")

        # Require exact 1:1 coverage of drafted step_ids (no dropped rejections!).
        dec_map = {dec["step_id"]: dec for dec in v["decisions"]}
        if set(dec_map.keys()) != set(d_step_ids):
            missing = sorted(set(d_step_ids) - set(dec_map.keys()))
            extra = sorted(set(dec_map.keys()) - set(d_step_ids))
            raise SpeculativeDraftFailure(
                "decision_step_coverage_mismatch",
                f"verify {v['verify_id']!r}: missing={missing}, extra={extra}",
            )

        accepted = sum(1 for dec in v["decisions"] if dec["decision"] == "accept")
        rejected = sum(1 for dec in v["decisions"] if dec["decision"] == "reject")
        total_accepted_steps += accepted
        total_rejected_steps += rejected

        # Track steering events (all guaranteed verify_boundary).
        steer_kinds = sorted({s["kind"] for s in v["steering_events"]})
        has_halt = "halt" in steer_kinds
        has_redirect = "redirect" in steer_kinds
        steering_applied = bool(v["steering_events"])

        # Cost honesty: unknown/partial/omitted cost is NEVER 0 and blocks savings claims.
        v_cost = v["verifier_cost"]
        b_cost = v["baseline_cost"]
        if v_cost["cost_status"] != "known":
            any_unknown_cost = True
            b_reasons.append("verifier_cost_unknown_or_partial")
        else:
            total_known_verifier_tokens += v_cost["tokens"]

        # Atomic batch commit rule + steering boundary rule + staleness + lookup gating.
        partial_commit_blocked = False
        if draft_stale or verify_stale:
            verdict = "stale"
            committed_ids: list[str] = []
            batch_outcome = "stale_no_commit"
        elif lookup_blocked:
            verdict = "blocked"
            committed_ids = []
            batch_outcome = "lookup_blocked_no_commit"
        elif step_count == 0:
            verdict = "incomplete"
            committed_ids = []
            batch_outcome = "empty_batch_no_commit"
            b_reasons.append("empty_draft_steps")
        elif has_halt:
            verdict = "halted"
            committed_ids = []
            batch_outcome = "halted_at_verify_boundary"
            partial_commit_blocked = accepted > 0
            b_reasons.append("steering_halt_at_verify_boundary")
        elif has_redirect:
            verdict = "redirected"
            committed_ids = []
            batch_outcome = "redirected_at_verify_boundary"
            partial_commit_blocked = accepted > 0
            b_reasons.append("steering_redirect_at_verify_boundary")
        elif rejected > 0:
            verdict = "rejected"
            committed_ids = []
            batch_outcome = "rejected_no_commit"
            partial_commit_blocked = accepted > 0
            b_reasons.append("rejected_step_blocks_atomic_batch")
        else:
            verdict = "verified"
            committed_ids = list(d_step_ids)
            batch_outcome = "accepted_committed"

        total_committed_steps += len(committed_ids)

        if (d["declared_label"] in FAVOURABLE_LABELS or v["declared_label"] in FAVOURABLE_LABELS) and verdict != "verified":
            b_contra.append(f"draft:{did}:favourable_label_contradicts_verdict_{verdict}")

        # Savings claim check (strictly requires known nonzero draft + known verifier + known baseline costs + committed verified batch).
        if d_cost["cost_status"] != "known" or v_cost["cost_status"] != "known":
            savings_claimable = False
            savings_status = "blocked_unknown_cost"
            savings_tokens: int | None = None
        elif d_cost["tokens"] == 0:
            savings_claimable = False
            savings_status = "blocked_zero_draft_cost_claim"
            savings_tokens = None
        elif b_cost is None or b_cost["cost_status"] != "known":
            savings_claimable = False
            savings_status = "blocked_missing_baseline_cost"
            savings_tokens = None
        elif verdict != "verified":
            savings_claimable = False
            savings_status = "blocked_uncommitted_batch"
            savings_tokens = None
        else:
            combined_tokens = d_cost["tokens"] + v_cost["tokens"]
            savings_tokens = b_cost["tokens"] - combined_tokens
            if savings_tokens > 0:
                savings_claimable = True
                savings_status = "measured_positive_savings"
            else:
                savings_claimable = False
                savings_status = "no_measured_savings"

        # Accumulate per-class acceptance metrics strictly from verified non-stale batches.
        if not draft_stale and not verify_stale:
            acc = class_accum.setdefault(
                tcls,
                {
                    "accepted_steps": 0,
                    "rejected_steps": 0,
                    "batch_count": 0,
                    "latest_verified_dt": None,
                    "has_new_evidence_after_disable": False,
                },
            )
            acc["accepted_steps"] += accepted
            acc["rejected_steps"] += rejected
            acc["batch_count"] += 1
            if acc["latest_verified_dt"] is None or v_dt > acc["latest_verified_dt"]:
                acc["latest_verified_dt"] = v_dt
            prior = prior_states.get(tcls)
            if prior and prior["disabled"] and prior["disabled_at_utc"] is not None:
                dis_dt = parse_iso_utc(prior["disabled_at_utc"], f"prior_class_states[{tcls}].disabled_at_utc")
                if v_dt > dis_dt:
                    acc["has_new_evidence_after_disable"] = True

        batch_results.append(
            {
                "draft_id": did,
                "verify_id": v["verify_id"],
                "task_id": d["task_id"],
                "task_class": tcls,
                "surface": d["surface"],
                "drafter_id": d["drafter_id"],
                "verifier_id": v["verifier_id"],
                "drafter_is_claim_not_attestation": True,
                "draft_mode": d["draft_mode"],
                "executed_pre_verify": False,
                "verdict": verdict,
                "batch_outcome": batch_outcome,
                "draft_steps_count": step_count,
                "accepted_step_count": accepted,
                "rejected_step_count": rejected,
                "committed_step_count": len(committed_ids),
                "committed_step_ids": committed_ids,
                "partial_commit_blocked": partial_commit_blocked,
                "steering_applied": steering_applied,
                "steering_kinds": steer_kinds,
                "step_decisions": v["decisions"],
                "source_citation_count": len(d["source_citations"]),
                "draft_cost": d_cost,
                "verifier_cost": v_cost,
                "baseline_cost": b_cost,
                "savings_claimable": savings_claimable,
                "savings_status": savings_status,
                "savings_tokens": savings_tokens,
                "draft_seal": d["draft_seal"],
                "verify_seal": v["verify_seal"],
                "declared_label": d["declared_label"],
                "label_contradicts_shape": bool(b_contra),
                "contradictions": sorted(set(b_contra)),
                "reasons": sorted(set(b_reasons)),
                "absence_claimable": False,
            }
        )
        contradictions.extend(b_contra)

    # Derive per-class acceptance gating strictly on Wilson ci_lower > acceptance_threshold.
    all_classes = sorted(set(class_accum.keys()) | {d["task_class"] for d in sorted_drafts} | set(prior_states.keys()))
    class_acceptance: dict[str, dict[str, Any]] = {}
    for tcls in all_classes:
        acc = class_accum.get(tcls)
        prior = prior_states.get(tcls)
        rep = repetition_stats.get(tcls)
        if acc is None:
            accepted_s = 0
            rejected_s = 0
            batch_c = 0
            has_new = False
        else:
            accepted_s = acc["accepted_steps"]
            rejected_s = acc["rejected_steps"]
            batch_c = acc["batch_count"]
            has_new = acc["has_new_evidence_after_disable"]

        total_s = accepted_s + rejected_s
        ci = wilson_score_interval(accepted_s, total_s, eff_policy["confidence_level"])
        clears_floor = (
            total_s >= eff_policy["min_cases"]
            and ci["ci_lower"] is not None
            and ci["ci_lower"] > eff_policy["acceptance_threshold"]
        )
        if prior and prior["disabled"] and not has_new:
            drafting_enabled = False
            gate_reason = "disabled_awaiting_new_measured_evidence"
        elif total_s < eff_policy["min_cases"]:
            drafting_enabled = False
            gate_reason = "below_min_cases_floor"
        elif not clears_floor:
            drafting_enabled = False
            gate_reason = "ci_lower_not_above_threshold"
        else:
            drafting_enabled = True
            gate_reason = "reenabled_on_new_evidence" if (prior and prior["disabled"]) else "enabled_above_floor"

        class_acceptance[tcls] = {
            "schema": CLASS_ACCEPTANCE_SCHEMA,
            "task_class": tcls,
            "batch_count": batch_c,
            "accepted_steps": accepted_s,
            "rejected_steps": rejected_s,
            "total_steps": total_s,
            "denominator_policy": "all_verified_steps_including_rejections",
            "min_cases": eff_policy["min_cases"],
            "acceptance_threshold": eff_policy["acceptance_threshold"],
            "interval": ci,
            "drafting_enabled": drafting_enabled,
            "gate_reason": gate_reason,
            "prompt_lookup_allowed": bool(rep["prompt_lookup_allowed"]) if rep else False,
            "repetition_stats": rep,
            "previously_disabled": bool(prior and prior["disabled"]),
            "new_evidence_after_disable": has_new,
            "absence_claimable": False,
        }

    # Overall verdict.
    batch_verdicts = {b["verdict"] for b in batch_results}
    if not batch_results:
        overall_verdict = "unknown"
    elif "blocked" in batch_verdicts:
        overall_verdict = "blocked"
    elif "stale" in batch_verdicts:
        overall_verdict = "stale"
    elif "unverified" in batch_verdicts:
        overall_verdict = "unverified"
    elif "incomplete" in batch_verdicts:
        overall_verdict = "incomplete"
    elif "halted" in batch_verdicts:
        overall_verdict = "halted"
    elif "redirected" in batch_verdicts:
        overall_verdict = "redirected"
    elif "rejected" in batch_verdicts:
        overall_verdict = "rejected"
    elif as_of_dt is None or eff_surface == "unknown":
        overall_verdict = "incomplete"
    else:
        overall_verdict = "verified"

    if eff_label in FAVOURABLE_LABELS and overall_verdict != "verified":
        contradictions.append(f"declared_label_{eff_label}_contradicts_verdict_{overall_verdict}")
    if eff_scope == "fleet" and eff_surface == "generic_fixture":
        contradictions.append("declared_scope_fleet_on_single_fixture_subset")

    cost_status = "unknown" if any_unknown_cost else ("known" if batch_results else "unknown")
    overall_verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="speculative_draft",
        candidate_verdict=overall_verdict,
        records={"drafts": drafts, "verifications": verifications, "repetition_observations": repetition_observations},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
        allow_domain_words=frozenset({"draft"}),
        allowed_enum_values={"cost_status": frozenset(COST_STATUSES)},
    )
    if _rbg_lbl_red and type(declared_label) is str:
        declared_label = _rbg_safe_lbl
    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "case_id": eff_case,
        "surface": eff_surface,
        "as_of_utc": as_of_utc,
        "verdict": overall_verdict,
        "policy": eff_policy,
        "batch_count": len(batch_results),
        "batches": batch_results,
        "class_acceptance": class_acceptance,
        "total_draft_steps": total_draft_steps,
        "total_accepted_steps": total_accepted_steps,
        "total_rejected_steps": total_rejected_steps,
        "total_committed_steps": total_committed_steps,
        "cost_status": cost_status,
        "known_draft_tokens": None if any_unknown_cost else total_known_draft_tokens,
        "known_verifier_tokens": None if any_unknown_cost else total_known_verifier_tokens,
        "savings_claimable": bool(batch_results) and not any_unknown_cost and all(b["savings_claimable"] for b in batch_results),
        "drafter_is_claim_not_attestation": True,
        "declared_label": eff_label,
        "declared_scope": eff_scope,
        "label_contradicts_shape": bool(contradictions),
        "contradictions": sorted(set(contradictions)),
        "reasons": sorted(set(reasons)),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "limitations": list(SPECULATIVE_DRAFT_LIMITATIONS),
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def verify_evaluation_receipt(
    report: Mapping[str, Any],
    *,
    case_id: str | None = None,
    surface: str | None = "generic_fixture",
    as_of_utc: str | None = None,
    drafts: Sequence[Mapping[str, Any]] | None = None,
    verifications: Sequence[Mapping[str, Any]] | None = None,
    repetition_observations: Sequence[Mapping[str, Any]] | None = None,
    prior_class_states: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal and re-derive every verdict, step count, interval, and cost status from source records."""
    if not isinstance(report, Mapping):
        raise SpeculativeDraftFailure("type_error", "report must be an object")
    if report.get("schema") != EVALUATION_SCHEMA:
        raise SpeculativeDraftFailure("invalid_schema", f"report.schema must be {EVALUATION_SCHEMA!r}")
    if report.get("absence_claimable") is not False:
        raise SpeculativeDraftFailure("absence_claim_violation", "report.absence_claimable must be strictly false")
    seal = report.get("evaluation_seal")
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise SpeculativeDraftFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise SpeculativeDraftFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    recomputed = evaluate_draft_verify(
        case_id=case_id,
        surface=surface,
        as_of_utc=as_of_utc,
        drafts=drafts,
        verifications=verifications,
        repetition_observations=repetition_observations,
        prior_class_states=prior_class_states,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if recomputed["evaluation_seal"] != seal or canonical_json(dict(report)) != canonical_json(recomputed):
        raise SpeculativeDraftFailure(
            "rederivation_mismatch",
            "Supplied (or re-sealed) evaluation disagrees with re-derived verdicts/counts/intervals",
        )
    return {
        "verified": True,
        "evaluation_seal": seal,
        "verdict": recomputed["verdict"],
        "absence_claimable": False,
        "seal_kind": "unkeyed_sha256_tamper_evident",
    }


_REQUIRED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "case_id",
        "surface",
        "as_of_utc",
        "verdict",
        "policy",
        "batch_count",
        "batches",
        "class_acceptance",
        "total_draft_steps",
        "total_accepted_steps",
        "total_rejected_steps",
        "total_committed_steps",
        "cost_status",
        "savings_claimable",
        "drafter_is_claim_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    missing = sorted(_REQUIRED_REPORT_KEYS - set(report.keys()))
    if missing:
        raise SpeculativeDraftFailure("missing_report_field", f"Report missing required field(s): {missing}")
    if report.get("schema") != EVALUATION_SCHEMA:
        raise SpeculativeDraftFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")
    if report.get("absence_claimable") is not False:
        raise SpeculativeDraftFailure("absence_claim_violation", "report.absence_claimable must be strictly false")
    if report.get("drafter_is_claim_not_attestation") is not True:
        raise SpeculativeDraftFailure("drafter_claim_violation", "drafter_is_claim_not_attestation must be strictly true")

    seal = report.get("evaluation_seal")
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise SpeculativeDraftFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise SpeculativeDraftFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    verdict = report.get("verdict")
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise SpeculativeDraftFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")

    batches = report["batches"]
    if not isinstance(batches, list) or len(batches) != report["batch_count"]:
        raise SpeculativeDraftFailure("rederivation_mismatch", "batch_count != len(batches)")

    sum_draft = 0
    sum_acc = 0
    sum_rej = 0
    sum_com = 0
    batch_verdicts: set[str] = set()
    any_unknown_cost = False
    for b in batches:
        if not isinstance(b, Mapping):
            raise SpeculativeDraftFailure("type_error", "batch entry must be an object")
        if b.get("absence_claimable") is not False:
            raise SpeculativeDraftFailure("absence_claim_violation", "batch.absence_claimable must be strictly false")
        if b.get("executed_pre_verify") is not False:
            raise SpeculativeDraftFailure("pre_verify_execution_forbidden", "batch.executed_pre_verify must be false")
        bv = b.get("verdict")
        if not isinstance(bv, str) or bv not in VERDICTS:
            raise SpeculativeDraftFailure("invalid_verdict", f"Invalid batch verdict: {bv!r}")
        batch_verdicts.add(bv)
        ds = b.get("draft_steps_count")
        ac = b.get("accepted_step_count")
        rj = b.get("rejected_step_count")
        cm = b.get("committed_step_count")
        if not all(_is_strict_int(x) and x >= 0 for x in (ds, ac, rj, cm)):
            raise SpeculativeDraftFailure("type_error", "batch step counts must be non-negative strict ints")
        if bv != "unverified" and ac + rj != ds:
            raise SpeculativeDraftFailure("rederivation_mismatch", "accepted + rejected != draft_steps_count")
        if bv != "verified" and cm != 0:
            raise SpeculativeDraftFailure("rederivation_mismatch", f"Non-verified batch {bv!r} cannot commit steps")
        sum_draft += ds
        sum_acc += ac
        sum_rej += rj
        sum_com += cm
        dc = b.get("draft_cost")
        vc = b.get("verifier_cost")
        if not isinstance(dc, Mapping) or dc.get("cost_status") != "known":
            any_unknown_cost = True
        if not isinstance(vc, Mapping) or vc.get("cost_status") != "known":
            any_unknown_cost = True
        if b.get("savings_claimable") is True and (
            bv != "verified"
            or not isinstance(dc, Mapping)
            or dc.get("cost_status") != "known"
            or dc.get("tokens") == 0
            or not isinstance(vc, Mapping)
            or vc.get("cost_status") != "known"
        ):
            raise SpeculativeDraftFailure("rederivation_mismatch", "savings_claimable=True requires verified batch and known nonzero draft + verifier costs")

    if (
        sum_draft != report["total_draft_steps"]
        or sum_acc != report["total_accepted_steps"]
        or sum_rej != report["total_rejected_steps"]
        or sum_com != report["total_committed_steps"]
    ):
        raise SpeculativeDraftFailure("rederivation_mismatch", "Top-level step totals disagree with batch sums")

    if any_unknown_cost and report["cost_status"] == "known":
        raise SpeculativeDraftFailure("rederivation_mismatch", "cost_status cannot be 'known' when any batch cost is unknown/partial")
    if report["savings_claimable"] is True and (any_unknown_cost or not batches or not all(b.get("savings_claimable") is True for b in batches)):
        raise SpeculativeDraftFailure("rederivation_mismatch", "Top-level savings_claimable contradicts batch cost/savings")

    if not batches and verdict != "unknown":
        raise SpeculativeDraftFailure("rederivation_mismatch", "Empty evaluation cannot read non-unknown")
    if verdict == "verified" and any(bv != "verified" for bv in batch_verdicts):
        raise SpeculativeDraftFailure("rederivation_mismatch", "Overall verdict 'verified' disagrees with batch verdicts")

    class_acc = report["class_acceptance"]
    if not isinstance(class_acc, Mapping):
        raise SpeculativeDraftFailure("type_error", "class_acceptance must be an object")
    for tcls, ca in class_acc.items():
        if not isinstance(ca, Mapping):
            raise SpeculativeDraftFailure("type_error", f"class_acceptance[{tcls}] must be an object")
        if ca.get("absence_claimable") is not False:
            raise SpeculativeDraftFailure("absence_claim_violation", f"class_acceptance[{tcls}].absence_claimable must be false")
        ac_s = ca.get("accepted_steps")
        rj_s = ca.get("rejected_steps")
        tot_s = ca.get("total_steps")
        if not all(_is_strict_int(x) and x >= 0 for x in (ac_s, rj_s, tot_s)) or ac_s + rj_s != tot_s:
            raise SpeculativeDraftFailure("rederivation_mismatch", f"class_acceptance[{tcls}] denominator mismatch")
        iv = ca.get("interval")
        if not isinstance(iv, Mapping):
            raise SpeculativeDraftFailure("type_error", f"class_acceptance[{tcls}].interval must be an object")
        re_ci = wilson_score_interval(ac_s, tot_s, float(iv.get("confidence_level", 0.95)))
        if iv.get("ci_lower") != re_ci["ci_lower"] or iv.get("ci_upper") != re_ci["ci_upper"] or iv.get("point_estimate") != re_ci["point_estimate"]:
            raise SpeculativeDraftFailure("rederivation_mismatch", f"class_acceptance[{tcls}] Wilson interval mismatch")
        if ca.get("drafting_enabled") is True:
            if tot_s < ca.get("min_cases", MIN_CASES_FLOOR):
                raise SpeculativeDraftFailure("rederivation_mismatch", f"class_acceptance[{tcls}] enabled below min_cases floor")
            if re_ci["ci_lower"] is None or re_ci["ci_lower"] <= ca.get("acceptance_threshold", 1.0):
                raise SpeculativeDraftFailure("rederivation_mismatch", f"class_acceptance[{tcls}] enabled without ci_lower > threshold")


def export_draft_verify_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal (and source re-derivation when supplied) before exporting KG triples."""
    if not isinstance(report, Mapping):
        raise SpeculativeDraftFailure("type_error", "report must be an object")
    _verify_report_internal_consistency(report)
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise SpeculativeDraftFailure("type_error", "verify_source must be a mapping or null")
        verify_evaluation_receipt(report, **verify_source)
        export_verification = "source_rederived"
    else:
        export_verification = "seal_and_shape_only_not_source_rederived"

    subj = str(report["evaluation_seal"])
    prov = f"speculative_draft:{report['case_id']}"
    triples: list[dict[str, Any]] = []

    def _add(subject: str, predicate: str, obj: str) -> None:
        triples.append(
            {
                "subject": subject,
                "predicate": predicate,
                "object": obj,
                "provenance": prov,
                "inferred": False,
            }
        )

    _add(subj, "draft_verify_case_id", str(report["case_id"]))
    _add(subj, "draft_verify_surface", str(report["surface"]))
    _add(subj, "draft_verify_verdict", str(report["verdict"]))
    _add(subj, "draft_verify_export_verification", export_verification)
    _add(subj, "draft_verify_batch_count", str(report["batch_count"]))
    _add(subj, "draft_verify_total_draft_steps", str(report["total_draft_steps"]))
    _add(subj, "draft_verify_total_accepted_steps", str(report["total_accepted_steps"]))
    _add(subj, "draft_verify_total_rejected_steps", str(report["total_rejected_steps"]))
    _add(subj, "draft_verify_total_committed_steps", str(report["total_committed_steps"]))
    _add(subj, "draft_verify_cost_status", str(report["cost_status"]))
    _add(subj, "draft_verify_savings_claimable", str(bool(report["savings_claimable"])).lower())
    _add(subj, "draft_verify_drafter_is_claim_not_attestation", "true")
    _add(subj, "draft_verify_absence_claimable", "false")

    for tcls, ca in sorted(report["class_acceptance"].items()):
        csubj = f"{subj}:class:{tcls}"
        iv = ca["interval"]
        _add(csubj, "draft_class_accepted_steps", str(ca["accepted_steps"]))
        _add(csubj, "draft_class_rejected_steps", str(ca["rejected_steps"]))
        _add(csubj, "draft_class_total_steps", str(ca["total_steps"]))
        _add(csubj, "draft_class_ci_lower", "unknown" if iv["ci_lower"] is None else str(iv["ci_lower"]))
        _add(csubj, "draft_class_ci_upper", "unknown" if iv["ci_upper"] is None else str(iv["ci_upper"]))
        _add(csubj, "draft_class_point_estimate", "unknown" if iv["point_estimate"] is None else str(iv["point_estimate"]))
        _add(csubj, "draft_class_drafting_enabled", str(bool(ca["drafting_enabled"])).lower())
        _add(csubj, "draft_class_prompt_lookup_allowed", str(bool(ca["prompt_lookup_allowed"])).lower())
        _add(csubj, "draft_class_absence_claimable", "false")

    for b in report["batches"]:
        bsubj = f"{subj}:batch:{b['draft_id']}"
        _add(bsubj, "draft_batch_verdict", str(b["verdict"]))
        _add(bsubj, "draft_batch_outcome", str(b["batch_outcome"]))
        _add(bsubj, "draft_batch_draft_steps", str(b["draft_steps_count"]))
        _add(bsubj, "draft_batch_accepted_steps", str(b["accepted_step_count"]))
        _add(bsubj, "draft_batch_rejected_steps", str(b["rejected_step_count"]))
        _add(bsubj, "draft_batch_committed_steps", str(b["committed_step_count"]))
        _add(bsubj, "draft_batch_savings_claimable", str(bool(b["savings_claimable"])).lower())
        _add(bsubj, "draft_batch_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": subj,
        "triple_count": len(triples),
        "absence_claimable": False,
        "triples": triples,
    }


def project_to_step_budget_steps(report: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Project verified draft-verify batches into ``gov_core.step_budget`` step records.

    Draft steps ALWAYS consume step-budget slots; only verified committed steps
    carry ``committed=true`` inside metadata (step_budget consumes all drafted steps).
    """
    _verify_report_internal_consistency(report)
    steps: list[dict[str, Any]] = []
    for b in report["batches"]:
        for idx in range(b["draft_steps_count"]):
            steps.append(
                {
                    "step_id": f"{b['draft_id']}:step:{idx}",
                    "kind": "tool_call",
                    "label": "speculative_draft_step",
                    "cost": 1.0,
                }
            )
    return steps


def project_to_budget_ledger_debits(report: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Project draft + verifier spend to ``budget_ledger`` debit summaries (unknown NEVER 0)."""
    _verify_report_internal_consistency(report)
    debits: list[dict[str, Any]] = []
    for b in report["batches"]:
        dc = b["draft_cost"]
        vc = b["verifier_cost"]
        if dc["cost_status"] == "known" and vc["cost_status"] == "known":
            total_tok: int | None = dc["tokens"] + vc["tokens"]
            spend_status = "known"
        elif dc["cost_status"] == "unknown" and vc["cost_status"] == "unknown":
            total_tok = None
            spend_status = "unknown"
        else:
            known_parts = [c["tokens"] for c in (dc, vc) if c["cost_status"] == "known" and c["tokens"] is not None]
            total_tok = sum(known_parts) if known_parts else None
            spend_status = "partial"
        debits.append(
            {
                "debit_id": f"debit:{b['draft_id']}",
                "task_class": b["task_class"],
                "draft_tokens": dc["tokens"],
                "verifier_tokens": vc["tokens"],
                "tokens": total_tok,
                "spend_status": spend_status,
                "savings_claimable": b["savings_claimable"],
                "absence_claimable": False,
            }
        )
    return debits


def project_to_scorecard_summary(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project per-class acceptance intervals to ``capability_scorecard`` vocabulary."""
    _verify_report_internal_consistency(report)
    cards: dict[str, dict[str, Any]] = {}
    cost_complete = report["cost_status"] == "known"
    for tcls, ca in sorted(report["class_acceptance"].items()):
        iv = ca["interval"]
        eligible = bool(ca["drafting_enabled"]) and cost_complete
        cards[tcls] = {
            "capability_id": tcls,
            "pass_count": ca["accepted_steps"],
            "fail_count": ca["rejected_steps"],
            "total_cases": ca["total_steps"],
            "ci_lower": iv["ci_lower"],
            "ci_upper": iv["ci_upper"],
            "point_estimate": iv["point_estimate"],
            "pass_threshold": ca["acceptance_threshold"],
            "cost_status": "complete" if cost_complete else report["cost_status"],
            "promotion_eligible": eligible,
            "absence_claimable": False,
        }
    return {
        "schema": "speculative_draft.scorecard_projection/1",
        "case_id": report["case_id"],
        "scorecards": cards,
        "absence_claimable": False,
    }
