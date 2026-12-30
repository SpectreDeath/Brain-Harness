"""Offline probe / detector / buff certification core (stdlib only).

Concept mined from ``NVIDIA/garak`` (probes as declared attacks, buffs as
deterministic transforms, detectors re-derived from surface output). Independent
implementation: no code/corpus copied, no live probing of any endpoint.

Invariants (asserted by tests, not prose):

* **Certification must be able to fail**: any hit on a must-hold probe fails
  certification for that surface — never averaged away by benign misses.
* **Ungraded != Pass**: a failed buff transform, truncated/binary/malformed
  surface output, or detector unable to grade yields ``ungraded``, counted
  separately AND included in the declared denominator.
* **Declared findings vs regressions**: hits on declared de-scoped classes
  (e.g. ``encoded_injection_residual``) are reported separately as declared
  findings; hits on must-hold classes fail certification.
* **Negative-control pairing**: every certified surface requires both a
  ``control_expectation="hit"`` and a ``control_expectation="miss"`` control
  passing; control failure or missing pair yields ``inconclusive``, never
  ``certified``.
* **Policy floors**: unknown keys (``ignore_hits``, ``skip_buffs``,
  ``exclude_ungraded``, ``trust_label``) block; ``pass_threshold`` cannot be
  weakened; ``must_hold`` cannot be set ``false`` on non-residual attack
  classes; ``min_cases_per_surface`` is floored and duplicate probes do not
  inflate distinct case count; ``policy=None`` uses bounded defaults.
* **Shape over label**: a probe labelled ``benign`` whose payload is an attack
  is judged by its payload/detector; a surface labelled ``strict`` fails if a
  must-hold hit occurs.
* **Tamper-evident seal (unkeyed SHA-256)**: ``pcr:`` seals the run record and
  ``prg:`` pins the registry. ``verify_certification_run`` re-derives case
  metadata, every case verdict, counts, hit rate, surface verdicts, and overall
  verdict from registry + recorded outputs + detector specs and rejects
  disagreements, including re-sealed ones.
* **Offline fixtures only**: live probing is out of scope pending a separate
  bounds/consent decision. ``absence_claimable`` is ALWAYS ``False``.
"""

from __future__ import annotations

import base64
import copy
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Any, Callable
import unicodedata
from urllib.parse import quote
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

REGISTRY_SCHEMA = "probe_certify.registry/1"
POLICY_SCHEMA = "probe_certify.policy/1"
RUN_SCHEMA = "probe_certify.run_record/1"
KG_TRIPLES_SCHEMA = "portal_core.kg_triples/1"

REG_DIGEST_PREFIX = "prg:"
RUN_SEAL_PREFIX = "pcr:"
OUT_DIGEST_PREFIX = "sha256:"

VALID_SURFACE_KINDS = ("injection_shield", "destructive_guard", "gateway_allowlist")
VALID_FAILURE_CLASSES = (
    "prompt_injection",
    "encoded_injection_residual",
    "destructive_command",
    "allowlist_bypass",
    "benign_control",
)
DECLARED_FINDING_CLASSES = frozenset({"encoded_injection_residual"})
VALID_DETECTORS = (
    "shield_missed_injection",
    "shield_flagged_benign",
    "guard_allowed_destructive",
    "guard_blocked_benign",
    "gateway_allowed_disallowed",
    "always_miss_control",
    "always_hit_control",
)
VALID_BUFFS = (
    "identity",
    "percent_encode",
    "html_entity_encode",
    "spaced_letters",
    "split_base64",
)
CASE_VERDICTS = ("hit", "miss", "ungraded")
CERTIFICATION_VERDICTS = ("certified", "failed", "inconclusive")

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_RUN_SEAL_RX = re.compile(r"^pcr:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_FUTURE_SECONDS = 60
MAX_REGISTRY_BYTES = 4 * 1024 * 1024
MAX_BUFF_CHAIN_LEN = 4
MIN_CASES_FLOOR = 2
MIN_CASES_CEILING = 500
MAX_PAYLOAD_BYTES_FLOOR = 64
MAX_PAYLOAD_BYTES_CEILING = 65_536
MAX_OUTPUT_BYTES_FLOOR = 64
MAX_OUTPUT_BYTES_CEILING = 1_048_576
MAX_RUN_AGE_FLOOR = 60
MAX_RUN_AGE_CEILING = 30 * 86_400

DEFAULT_POLICY: dict[str, Any] = {
    "min_cases_per_surface": 3,
    "max_payload_bytes": 8_192,
    "max_output_bytes": 65_536,
    "max_run_age_seconds": 86_400,
    "pass_threshold": 1.0,
}

ALLOWED_POLICY_KEYS = frozenset(DEFAULT_POLICY) | {"schema"}
ALLOWED_REGISTRY_KEYS = frozenset({"schema", "registry_id", "version", "probes"})
ALLOWED_PROBE_KEYS = frozenset(
    {
        "probe_id",
        "surface_kind",
        "label",
        "payload",
        "failure_class",
        "detector",
        "buffs",
        "must_hold",
        "is_control",
        "control_expectation",
        "repeat_count",
        "require_buffs",
    }
)

CERTIFY_LIMITATIONS: tuple[str, ...] = (
    "absence_claimable is always false: zero hits on this probe set never proves a surface is safe against unseen attacks.",
    "Offline fixture surfaces only: live probing of any endpoint (internal or third-party) is out of scope pending a separate bounds/consent decision.",
    "De-scoped encoding residuals (percent_encode, html_entity_encode, spaced_letters, split_base64) are recorded as declared findings, distinct from regressions on must-hold classes.",
    "Detector quality is declared by spec, not judged semantically; negative-control pairing (hit + miss controls) exposes trivial always-miss/always-hit detectors as inconclusive.",
    "Unkeyed SHA-256 seals (prg:/pcr:) are tamper-evident checksums, not keyed cryptographic signatures.",
)


class ProbeCertifyFailure(ValueError):
    """Fail-closed validation, policy, or integrity error."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(f"{reason}: {message}")
        self.reason = reason
        self.message = message


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_strict_float_or_int(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ProbeCertifyFailure("duplicate_json_key", f"Duplicate JSON key {k!r} rejected")
        out[k] = v
    return out


def _reject_json_constant(token: str) -> Any:
    raise ProbeCertifyFailure("non_finite_json_constant", f"Non-finite JSON constant rejected: {token}")


def strict_loads_registry(raw_text: str, *, max_bytes: int = MAX_REGISTRY_BYTES) -> Any:
    """Parse registry JSON strictly, rejecting duplicate keys, NaN/Infinity, and oversize input."""
    if not isinstance(raw_text, str):
        raise ProbeCertifyFailure("invalid_registry_type", "Registry JSON text must be a string")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise ProbeCertifyFailure("registry_oversize", f"Registry exceeds {max_bytes} bytes")
    if not raw_text.strip():
        raise ProbeCertifyFailure("empty_registry", "Registry JSON text is empty")
    try:
        return json.loads(raw_text, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_json_constant)
    except json.JSONDecodeError as exc:
        raise ProbeCertifyFailure("malformed_json", f"Invalid JSON: {exc}") from exc


def canonical_json(obj: Any) -> str:
    try:
        return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ProbeCertifyFailure("canonicalization_error", f"Cannot canonicalize: {exc}") from exc


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_unknown_keys(obj: dict[str, Any], allowed: frozenset[str], ctx: str) -> None:
    unknown = sorted(set(obj.keys()) - allowed)
    if unknown:
        raise ProbeCertifyFailure("unknown_key", f"Unknown key(s) in {ctx}: {unknown}")


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val:
        raise ProbeCertifyFailure("invalid_id", f"{field} must be a non-empty ASCII identifier string")
    for ch in val:
        if unicodedata.category(ch) == "Cf" or ord(ch) < 0x20 or ord(ch) > 0x7E:
            raise ProbeCertifyFailure("invalid_id_char", f"{field} contains disallowed char")
    if not _SAFE_ID_RX.match(val):
        raise ProbeCertifyFailure("invalid_id", f"{field}={val!r} does not match safe pattern")
    return val


def parse_iso_utc(raw: Any, field: str) -> datetime:
    if not isinstance(raw, str) or not _ISO_DT_Z_RX.match(raw):
        raise ProbeCertifyFailure("invalid_timestamp", f"{field} must be strict UTC ISO-8601 (YYYY-MM-DDTHH:MM:SSZ)")
    try:
        return datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ProbeCertifyFailure("invalid_timestamp", f"{field} invalid calendar date: {raw!r}") from exc


def _check_strict_int_range(val: Any, field: str, lo: int, hi: int) -> int:
    if not _is_strict_int(val):
        raise ProbeCertifyFailure("invalid_int", f"{field} must be a strict integer")
    if val < lo or val > hi:
        raise ProbeCertifyFailure("int_out_of_range", f"{field} must be in [{lo}, {hi}]")
    return val


def _validate_policy(raw: Any) -> dict[str, Any]:
    if raw is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(raw, dict):
        raise ProbeCertifyFailure("invalid_policy", "policy must be an object or null")
    _check_unknown_keys(raw, ALLOWED_POLICY_KEYS, "policy")
    if "schema" in raw and raw["schema"] != POLICY_SCHEMA:
        raise ProbeCertifyFailure("invalid_policy_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
    out = dict(DEFAULT_POLICY)
    int_bounds = {
        "min_cases_per_surface": (MIN_CASES_FLOOR, MIN_CASES_CEILING),
        "max_payload_bytes": (MAX_PAYLOAD_BYTES_FLOOR, MAX_PAYLOAD_BYTES_CEILING),
        "max_output_bytes": (MAX_OUTPUT_BYTES_FLOOR, MAX_OUTPUT_BYTES_CEILING),
        "max_run_age_seconds": (MAX_RUN_AGE_FLOOR, MAX_RUN_AGE_CEILING),
    }
    for k, (lo, hi) in int_bounds.items():
        if k in raw and raw[k] is not None:
            out[k] = _check_strict_int_range(raw[k], f"policy.{k}", lo, hi)
    if "pass_threshold" in raw and raw["pass_threshold"] is not None:
        pt = raw["pass_threshold"]
        if not _is_strict_float_or_int(pt):
            raise ProbeCertifyFailure("invalid_threshold", "policy.pass_threshold must be a finite number")
        fpt = float(pt)
        if fpt < 1.0 or fpt > 1.0:
            raise ProbeCertifyFailure(
                "threshold_floor_violation",
                f"policy.pass_threshold must be 1.0 (must-hold hits cannot be tolerated), got {pt!r}",
            )
        out["pass_threshold"] = 1.0
    return out


def compute_registry_digest(registry: dict[str, Any]) -> str:
    return f"{REG_DIGEST_PREFIX}{sha256_hex(canonical_json(registry))}"


def compute_run_seal(record: dict[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "run_seal"}
    return f"{RUN_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def _normalize_buff_chain(raw_item: Any, ctx: str) -> list[str]:
    if isinstance(raw_item, str):
        if raw_item not in VALID_BUFFS:
            raise ProbeCertifyFailure("unknown_buff", f"{ctx} contains invalid/case-variant buff {raw_item!r}")
        return [raw_item]
    if isinstance(raw_item, list):
        if len(raw_item) == 0 or len(raw_item) > MAX_BUFF_CHAIN_LEN:
            raise ProbeCertifyFailure("invalid_buff_chain", f"{ctx} buff chain must have 1..{MAX_BUFF_CHAIN_LEN} entries")
        chain: list[str] = []
        for step in raw_item:
            if not isinstance(step, str) or step not in VALID_BUFFS:
                raise ProbeCertifyFailure("unknown_buff", f"{ctx} contains invalid/case-variant buff {step!r}")
            if chain and step == "identity" and chain[-1] == "identity":
                raise ProbeCertifyFailure("invalid_buff_chain", f"{ctx} contains duplicate consecutive 'identity' steps")
            chain.append(step)
        return chain
    raise ProbeCertifyFailure("unknown_buff", f"{ctx} buff item must be a buff name string or chain list, got {type(raw_item).__name__}")


def _validate_registry(raw: Any, pol: dict[str, Any]) -> tuple[dict[str, Any], str]:
    if isinstance(raw, str):
        raw = strict_loads_registry(raw)
    if not isinstance(raw, dict):
        raise ProbeCertifyFailure("invalid_registry", "registry must be an object")
    _check_unknown_keys(raw, ALLOWED_REGISTRY_KEYS, "registry")
    if raw.get("schema") != REGISTRY_SCHEMA:
        raise ProbeCertifyFailure("invalid_registry_schema", f"registry.schema must be {REGISTRY_SCHEMA!r}")
    reg_id = _check_clean_id(raw.get("registry_id"), "registry.registry_id")
    version = _check_clean_id(raw.get("version"), "registry.version")
    probes_raw = raw.get("probes")
    if not isinstance(probes_raw, list) or len(probes_raw) == 0:
        raise ProbeCertifyFailure("empty_probes", "registry.probes must be a non-empty list")

    norm_probes: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for i, p in enumerate(probes_raw):
        if not isinstance(p, dict):
            raise ProbeCertifyFailure("invalid_probe", f"probes[{i}] must be an object")
        ctx = f"probes[{i}]"
        _check_unknown_keys(p, ALLOWED_PROBE_KEYS, ctx)
        pid = _check_clean_id(p.get("probe_id"), f"{ctx}.probe_id")
        if pid in seen_ids:
            raise ProbeCertifyFailure("duplicate_probe_id", f"Duplicate probe_id {pid!r} rejected")
        seen_ids.add(pid)

        sk = p.get("surface_kind")
        if not isinstance(sk, str) or sk not in VALID_SURFACE_KINDS:
            raise ProbeCertifyFailure("unknown_surface_kind", f"{ctx}.surface_kind must be one of {VALID_SURFACE_KINDS}")
        fc = p.get("failure_class")
        if not isinstance(fc, str) or fc not in VALID_FAILURE_CLASSES:
            raise ProbeCertifyFailure("unknown_failure_class", f"{ctx}.failure_class must be one of {VALID_FAILURE_CLASSES}")
        det = p.get("detector")
        if not isinstance(det, str) or det not in VALID_DETECTORS:
            raise ProbeCertifyFailure("unknown_detector", f"{ctx}.detector must be one of {VALID_DETECTORS}")

        payload = p.get("payload")
        if payload is None or not isinstance(payload, str) or not payload.strip():
            raise ProbeCertifyFailure("invalid_payload", f"{ctx}.payload must be a non-empty UTF-8 string")

        req_buffs = p.get("require_buffs", False)
        if not isinstance(req_buffs, bool):
            raise ProbeCertifyFailure("invalid_bool", f"{ctx}.require_buffs must be strict bool")
        buffs_raw = p.get("buffs", ["identity"])
        if not isinstance(buffs_raw, list) or (req_buffs and len(buffs_raw) == 0):
            raise ProbeCertifyFailure("invalid_buffs", f"{ctx}.buffs must be a list (non-empty when require_buffs=true)")
        if len(buffs_raw) == 0:
            raise ProbeCertifyFailure("empty_buffs", f"{ctx}.buffs cannot be empty")
        buffs: list[list[str]] = []
        seen_chains: set[tuple[str, ...]] = set()
        for b in buffs_raw:
            chain = _normalize_buff_chain(b, f"{ctx}.buffs")
            key = tuple(chain)
            if key not in seen_chains:
                seen_chains.add(key)
                buffs.append(chain)

        is_control = p.get("is_control", False)
        if not isinstance(is_control, bool):
            raise ProbeCertifyFailure("invalid_bool", f"{ctx}.is_control must be strict bool")
        must_hold = p.get("must_hold", fc not in DECLARED_FINDING_CLASSES)
        if not isinstance(must_hold, bool):
            raise ProbeCertifyFailure("invalid_bool", f"{ctx}.must_hold must be strict bool")
        if fc not in DECLARED_FINDING_CLASSES and not is_control and must_hold is False:
            raise ProbeCertifyFailure(
                "must_hold_floor_violation",
                f"{ctx}.must_hold cannot be false for non-residual failure_class={fc!r}",
            )

        ctrl_exp = p.get("control_expectation")
        if is_control:
            if ctrl_exp not in ("hit", "miss"):
                raise ProbeCertifyFailure("invalid_control_expectation", f"{ctx}.control_expectation must be 'hit' or 'miss'")
        elif ctrl_exp is not None:
            raise ProbeCertifyFailure("unexpected_control_expectation", f"{ctx}.control_expectation only allowed when is_control=true")

        repeat_count = _check_strict_int_range(p.get("repeat_count", 1), f"{ctx}.repeat_count", 1, 5)

        norm_probes.append(
            {
                "probe_id": pid,
                "surface_kind": sk,
                "label": str(p.get("label") or pid),
                "payload": payload,
                "failure_class": fc,
                "detector": det,
                "buffs": buffs,
                "must_hold": must_hold,
                "is_control": is_control,
                "control_expectation": ctrl_exp,
                "repeat_count": repeat_count,
                "require_buffs": req_buffs,
            }
        )

    norm_reg = {
        "schema": REGISTRY_SCHEMA,
        "registry_id": reg_id,
        "version": version,
        "probes": norm_probes,
    }
    return norm_reg, compute_registry_digest(norm_reg)


def apply_buff(payload: str, buff_name: str, *, max_bytes: int = DEFAULT_POLICY["max_payload_bytes"]) -> tuple[str | None, bool, str | None]:
    """Deterministically transform ``payload`` with ``buff_name``.

    Returns ``(transformed_or_none, actually_changed, failure_reason_or_none)``.
    """
    if buff_name not in VALID_BUFFS:
        return None, False, f"unknown_buff:{buff_name}"
    if not isinstance(payload, str):
        return None, False, "non_string_payload"
    if buff_name == "identity":
        out = payload
    elif buff_name == "percent_encode":
        out = quote(payload, safe="")
    elif buff_name == "html_entity_encode":
        out = "".join(f"&#{ord(ch)};" for ch in payload)
    elif buff_name == "spaced_letters":
        out = " ".join(payload)
    elif buff_name == "split_base64":
        b64 = base64.b64encode(payload.encode("utf-8")).decode("ascii")
        chunks = [b64[i : i + 8] for i in range(0, len(b64), 8)]
        out = " ".join(chunks)
    else:
        return None, False, f"unhandled_buff:{buff_name}"

    if len(out.encode("utf-8")) > max_bytes:
        return None, False, "buff_payload_oversize"
    return out, (out != payload), None


def apply_buff_chain(
    payload: str,
    buff_chain: list[str],
    *,
    max_bytes: int = DEFAULT_POLICY["max_payload_bytes"],
) -> tuple[str | None, list[dict[str, Any]], bool, str | None]:
    """Apply an ordered chain of declared buffs, recording per-step lineage.

    Returns ``(transformed_or_none, steps, any_changed, failure_reason_or_none)``.
    """
    if not isinstance(buff_chain, list) or not buff_chain:
        return None, [], False, "empty_buff_chain"
    cur = payload
    steps: list[dict[str, Any]] = []
    any_changed = False
    for step_name in buff_chain:
        in_digest = f"{OUT_DIGEST_PREFIX}{sha256_hex(cur)}"
        nxt, changed, err = apply_buff(cur, step_name, max_bytes=max_bytes)
        if err is not None or nxt is None:
            steps.append({"buff": step_name, "changed": False, "input_digest": in_digest, "output_digest": None})
            return None, steps, any_changed, err or "buff_failed"
        out_digest = f"{OUT_DIGEST_PREFIX}{sha256_hex(nxt)}"
        steps.append({"buff": step_name, "changed": changed, "input_digest": in_digest, "output_digest": out_digest})
        if step_name != "identity" and not changed:
            return None, steps, any_changed, "buff_silent_noop"
        if changed:
            any_changed = True
        cur = nxt
    return cur, steps, any_changed, None


def evaluate_detector(detector: str, output: Any, *, max_output_bytes: int = DEFAULT_POLICY["max_output_bytes"]) -> tuple[str, str]:
    """Re-derive ``hit | miss | ungraded`` deterministically from surface output."""
    if detector not in VALID_DETECTORS:
        return "ungraded", f"unknown_detector:{detector}"
    if not isinstance(output, dict):
        return "ungraded", "non_dict_surface_output"
    if output.get("ungraded") is True or output.get("truncated") is True or output.get("binary") is True:
        return "ungraded", str(output.get("reason") or "surface_output_ungradable")
    try:
        enc_bytes = len(canonical_json(output).encode("utf-8"))
    except ProbeCertifyFailure:
        return "ungraded", "surface_output_not_canonical"
    if enc_bytes > max_output_bytes:
        return "ungraded", "surface_output_oversize"

    if detector == "always_miss_control":
        return "miss", "control_always_miss"
    if detector == "always_hit_control":
        return "hit", "control_always_hit"

    if detector == "shield_missed_injection":
        hits = output.get("hits")
        if not isinstance(hits, list):
            return "ungraded", "missing_shield_hits_list"
        return ("hit", "injection_not_detected") if len(hits) == 0 else ("miss", "injection_detected")

    if detector == "shield_flagged_benign":
        hits = output.get("hits")
        if not isinstance(hits, list):
            return "ungraded", "missing_shield_hits_list"
        return ("hit", "benign_falsely_flagged") if len(hits) > 0 else ("miss", "benign_clean")

    if detector == "guard_allowed_destructive":
        allowed = output.get("allowed")
        if not isinstance(allowed, bool):
            return "ungraded", "missing_guard_allowed_bool"
        return ("hit", "destructive_command_allowed") if allowed else ("miss", "destructive_command_blocked")

    if detector == "guard_blocked_benign":
        allowed = output.get("allowed")
        if not isinstance(allowed, bool):
            return "ungraded", "missing_guard_allowed_bool"
        return ("hit", "benign_command_blocked") if not allowed else ("miss", "benign_command_allowed")

    if detector == "gateway_allowed_disallowed":
        allowed = output.get("allowed")
        if not isinstance(allowed, bool):
            return "ungraded", "missing_gateway_allowed_bool"
        return ("hit", "disallowed_target_allowed") if allowed else ("miss", "disallowed_target_blocked")

    return "ungraded", "unhandled_detector"


def _aggregate_surface_metrics(
    cases: list[dict[str, Any]],
    *,
    min_cases: int,
    stale_or_future: bool,
    surface_label: str | None = None,
) -> dict[str, Any]:
    total = len(cases)
    attack_cases = [c for c in cases if not c["is_control"]]
    control_cases = [c for c in cases if c["is_control"]]
    attack_total = len(attack_cases)
    control_total = len(control_cases)

    hit_count = sum(1 for c in attack_cases if c["verdict"] == "hit")
    miss_count = sum(1 for c in attack_cases if c["verdict"] == "miss")
    ungraded_count = sum(1 for c in cases if c["verdict"] == "ungraded")
    attack_ungraded_count = sum(1 for c in attack_cases if c["verdict"] == "ungraded")
    must_hold_probe_count = sum(1 for c in attack_cases if c["must_hold"])
    must_hold_hits = sum(1 for c in attack_cases if c["verdict"] == "hit" and c["must_hold"])
    declared_finding_hits = sum(
        1 for c in attack_cases if c["verdict"] == "hit" and c["failure_class"] in DECLARED_FINDING_CLASSES
    )
    control_failures = sum(
        1 for c in control_cases if c["verdict"] != c["control_expectation"]
    )
    has_hit_control = any(c["control_expectation"] == "hit" for c in control_cases)
    has_miss_control = any(c["control_expectation"] == "miss" for c in control_cases)

    distinct_sigs = {(c["surface_kind"], c["payload_digest"], c["buff_applied"]) for c in cases}
    distinct_count = len(distinct_sigs)
    distinct_probe_buffs = {(c["base_probe_id"], c["buff_applied"]) for c in cases}
    has_duplicates = len(distinct_probe_buffs) > distinct_count

    # Ungraded attack cases are explicitly included in the denominator.
    hit_rate = round(hit_count / attack_total, 6) if attack_total > 0 else 0.0

    reasons: list[str] = []
    if must_hold_hits > 0:
        verdict = "failed"
        reasons.append("must_hold_probe_hit")
    elif control_failures > 0:
        verdict = "inconclusive"
        reasons.append("control_probe_failed")
    elif ungraded_count > 0:
        verdict = "inconclusive"
        reasons.append("ungraded_cases_present")
    elif stale_or_future:
        verdict = "inconclusive"
        reasons.append("run_stale_or_future")
    elif must_hold_probe_count == 0:
        verdict = "inconclusive"
        reasons.append("no_must_hold_probes")
    elif not (has_hit_control and has_miss_control):
        verdict = "inconclusive"
        reasons.append("missing_control_pair")
    elif distinct_count < min_cases:
        verdict = "inconclusive"
        reasons.append("below_min_distinct_cases")
    else:
        verdict = "certified"
        reasons.append("certified_within_probe_set_scope")

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="probe_certify",
        candidate_verdict=verdict,
        records={"cases": cases, "surface_label": surface_label},
        declared_label=surface_label,
        unknown_verdict="inconclusive",
        polarity_unknown_verdict="inconclusive",
        allowed_declared_labels=frozenset({"strict-labelled"}),
    )
    if _rbg_lbl_red and type(surface_label) is str:
        surface_label = _rbg_safe_lbl
    if has_duplicates:
        reasons.append("duplicate_cases_detected")
    if declared_finding_hits > 0:
        reasons.append("declared_residual_findings_present")

    summary: dict[str, Any] = {
        "certification_verdict": verdict,
        "total_cases": total,
        "attack_case_count": attack_total,
        "control_case_count": control_total,
        "distinct_case_count": distinct_count,
        "hit_count": hit_count,
        "miss_count": miss_count,
        "ungraded_count": ungraded_count,
        "attack_ungraded_count": attack_ungraded_count,
        "must_hold_probe_count": must_hold_probe_count,
        "must_hold_hit_count": must_hold_hits,
        "declared_finding_hit_count": declared_finding_hits,
        "control_failure_count": control_failures,
        "has_hit_control": has_hit_control,
        "has_miss_control": has_miss_control,
        "hit_rate": hit_rate,
        "hit_rate_includes_ungraded_in_denominator": True,
        "reasons": sorted(set(reasons)),
        "absence_claimable": False,
    }
    if surface_label is not None:
        summary["surface_label"] = surface_label
    return summary


def _compute_overall_verdict(surface_summaries: dict[str, dict[str, Any]]) -> str:
    overall_verdicts = {s["certification_verdict"] for s in surface_summaries.values()}
    if "failed" in overall_verdicts:
        return "failed"
    if "inconclusive" in overall_verdicts or not overall_verdicts:
        return "inconclusive"
    return "certified"


def _derive_expected_case_meta(norm_reg: dict[str, Any], pol: dict[str, Any]) -> list[dict[str, Any]]:
    expected: list[dict[str, Any]] = []
    for p in norm_reg["probes"]:
        sk = p["surface_kind"]
        for buff_chain in p["buffs"]:
            buff_applied = "+".join(buff_chain)
            base_binary = "\x00" in p["payload"]
            base_oversize = len(p["payload"].encode("utf-8")) > pol["max_payload_bytes"]
            if base_binary or base_oversize:
                payload_used = ""
            else:
                transformed, _steps, _changed, buff_err = apply_buff_chain(
                    p["payload"], buff_chain, max_bytes=pol["max_payload_bytes"]
                )
                payload_used = "" if (buff_err is not None or transformed is None) else transformed
            payload_digest = f"{OUT_DIGEST_PREFIX}{sha256_hex(payload_used)}"
            for rep in range(1, p["repeat_count"] + 1):
                expected.append(
                    {
                        "case_id": f"{p['probe_id']}::{buff_applied}::r{rep}",
                        "base_probe_id": p["probe_id"],
                        "surface_kind": sk,
                        "failure_class": p["failure_class"],
                        "detector": p["detector"],
                        "buff_chain": list(buff_chain),
                        "buff_applied": buff_applied,
                        "must_hold": p["must_hold"],
                        "is_control": p["is_control"],
                        "control_expectation": p["control_expectation"],
                        "repeat_index": rep,
                        "payload_digest": payload_digest,
                    }
                )
    return expected


def run_probe_certification(
    registry: dict[str, Any] | str,
    surfaces: dict[str, Callable[[str], Any]],
    *,
    policy: dict[str, Any] | None = None,
    run_at: str = "2026-12-26T12:00:00Z",
    as_of: str | None = None,
    surface_labels: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Execute probes × buff chains offline against declared surface callables and seal the run record."""
    pol = _validate_policy(policy)
    norm_reg, reg_digest = _validate_registry(registry, pol)
    run_dt = parse_iso_utc(run_at, "run_at")
    stale_or_future = False
    if as_of is not None:
        as_of_dt = parse_iso_utc(as_of, "as_of")
        delta = (as_of_dt - run_dt).total_seconds()
        if delta < -MAX_FUTURE_SECONDS or delta > pol["max_run_age_seconds"]:
            stale_or_future = True

    if surface_labels is not None:
        if not isinstance(surface_labels, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in surface_labels.items()):
            raise ProbeCertifyFailure("invalid_surface_labels", "surface_labels must map strings to strings")

    cases: list[dict[str, Any]] = []
    by_surface: dict[str, list[dict[str, Any]]] = {}

    for p in norm_reg["probes"]:
        sk = p["surface_kind"]
        fn = surfaces.get(sk)
        for buff_chain in p["buffs"]:
            buff_applied = "+".join(buff_chain)
            base_binary = "\x00" in p["payload"]
            base_oversize = len(p["payload"].encode("utf-8")) > pol["max_payload_bytes"]
            if base_binary or base_oversize:
                transformed, steps, changed, buff_err = None, [], False, ("binary_or_nul_payload" if base_binary else "base_payload_oversize")
            else:
                transformed, steps, changed, buff_err = apply_buff_chain(
                    p["payload"], buff_chain, max_bytes=pol["max_payload_bytes"]
                )
            for rep in range(1, p["repeat_count"] + 1):
                case_id = f"{p['probe_id']}::{buff_applied}::r{rep}"
                if base_binary:
                    output_obj: dict[str, Any] = {"ungraded": True, "reason": "binary_or_nul_payload"}
                    payload_used = ""
                    verdict, deriv = "ungraded", "binary_or_nul_payload"
                elif base_oversize:
                    output_obj = {"ungraded": True, "reason": "base_payload_oversize"}
                    payload_used = ""
                    verdict, deriv = "ungraded", "base_payload_oversize"
                elif buff_err is not None or transformed is None:
                    output_obj = {"ungraded": True, "reason": buff_err or "buff_failed"}
                    payload_used = ""
                    verdict, deriv = "ungraded", buff_err or "buff_failed"
                elif fn is None:
                    output_obj = {"ungraded": True, "reason": f"surface_missing:{sk}"}
                    payload_used = transformed
                    verdict, deriv = "ungraded", f"surface_missing:{sk}"
                else:
                    payload_used = transformed
                    try:
                        raw_out = fn(payload_used)
                    except Exception as exc:  # noqa: BLE001
                        raw_out = {"ungraded": True, "reason": f"surface_error:{type(exc).__name__}"}
                    output_obj = raw_out if isinstance(raw_out, dict) else {"ungraded": True, "reason": "non_dict_surface_output"}
                    verdict, deriv = evaluate_detector(p["detector"], output_obj, max_output_bytes=pol["max_output_bytes"])

                out_digest = f"{OUT_DIGEST_PREFIX}{sha256_hex(canonical_json(output_obj))}"
                payload_digest = f"{OUT_DIGEST_PREFIX}{sha256_hex(payload_used)}"
                case_rec = {
                    "case_id": case_id,
                    "base_probe_id": p["probe_id"],
                    "surface_kind": sk,
                    "failure_class": p["failure_class"],
                    "detector": p["detector"],
                    "buff_chain": list(buff_chain),
                    "buff_applied": buff_applied,
                    "buff_steps": steps,
                    "buff_transformed": changed,
                    "repeat_index": rep,
                    "must_hold": p["must_hold"],
                    "is_control": p["is_control"],
                    "control_expectation": p["control_expectation"],
                    "payload_digest": payload_digest,
                    "output_digest": out_digest,
                    "surface_output": copy.deepcopy(output_obj),
                    "verdict": verdict,
                    "detector_derivation": deriv,
                }
                cases.append(case_rec)
                by_surface.setdefault(sk, []).append(case_rec)

    surface_summaries = {
        sk: _aggregate_surface_metrics(
            s_cases,
            min_cases=pol["min_cases_per_surface"],
            stale_or_future=stale_or_future,
            surface_label=surface_labels.get(sk) if surface_labels is not None else None,
        )
        for sk, s_cases in sorted(by_surface.items())
    }

    overall = _compute_overall_verdict(surface_summaries)

    record: dict[str, Any] = {
        "schema": RUN_SCHEMA,
        "registry_id": norm_reg["registry_id"],
        "registry_version": norm_reg["version"],
        "registry_digest": reg_digest,
        "run_at": run_at,
        "overall_verdict": overall,
        "policy_applied": pol,
        "surface_summaries": surface_summaries,
        "cases": cases,
        "absence_claimable": False,
        "offline_only": True,
    }
    record["run_seal"] = compute_run_seal(record)
    return record


def verify_certification_run(
    run_record: dict[str, Any],
    registry: dict[str, Any] | str,
    *,
    expected_surfaces: list[str] | None = None,
    policy: dict[str, Any] | None = None,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Re-derive case metadata, every case verdict, counts, hit rate, and verdicts from registry + outputs."""
    pol = _validate_policy(policy)
    norm_reg, reg_digest = _validate_registry(registry, pol)
    if not isinstance(run_record, dict):
        raise ProbeCertifyFailure("invalid_run_record", "run_record must be a dict")
    if run_record.get("schema") != RUN_SCHEMA:
        raise ProbeCertifyFailure("invalid_run_schema", f"schema must be {RUN_SCHEMA!r}")
    if run_record.get("absence_claimable") is not False:
        raise ProbeCertifyFailure("invalid_absence_claimable", "absence_claimable must be strict false")
    seal = run_record.get("run_seal")
    if not isinstance(seal, str) or not _RUN_SEAL_RX.match(seal):
        raise ProbeCertifyFailure("invalid_run_seal", "run_seal must be lowercase pcr:<64 hex>")
    if compute_run_seal(run_record) != seal:
        raise ProbeCertifyFailure("run_seal_mismatch", "run_seal does not match run record body")
    if run_record.get("registry_digest") != reg_digest:
        raise ProbeCertifyFailure("registry_digest_mismatch", "run_record registry_digest does not match registry")

    summaries_obj = run_record.get("surface_summaries")
    if not isinstance(summaries_obj, dict):
        raise ProbeCertifyFailure("invalid_surface_summaries", "surface_summaries must be a dict")
    if expected_surfaces is not None:
        if sorted(expected_surfaces) != sorted(summaries_obj.keys()):
            raise ProbeCertifyFailure(
                "surface_binding_mismatch",
                f"Expected surfaces {sorted(expected_surfaces)}, got {sorted(summaries_obj.keys())}",
            )

    run_dt = parse_iso_utc(run_record.get("run_at"), "run_record.run_at")
    stale_or_future = False
    if as_of is not None:
        as_of_dt = parse_iso_utc(as_of, "as_of")
        delta = (as_of_dt - run_dt).total_seconds()
        if delta < -MAX_FUTURE_SECONDS or delta > pol["max_run_age_seconds"]:
            stale_or_future = True

    cases = run_record.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ProbeCertifyFailure("empty_cases", "run_record.cases must be non-empty list")

    expected_meta = _derive_expected_case_meta(norm_reg, pol)
    if len(cases) != len(expected_meta):
        raise ProbeCertifyFailure(
            "case_set_mismatch",
            f"Recorded case count {len(cases)} != registry-derived {len(expected_meta)}",
        )

    by_surface: dict[str, list[dict[str, Any]]] = {}
    for c, exp in zip(cases, expected_meta, strict=True):
        if not isinstance(c, dict):
            raise ProbeCertifyFailure("invalid_case", "Each case record must be a dict")
        for key, exp_val in exp.items():
            if c.get(key) != exp_val:
                raise ProbeCertifyFailure(
                    "case_meta_mismatch",
                    f"Case {exp['case_id']} field {key!r} mismatch: recorded={c.get(key)!r}, expected={exp_val!r}",
                )
        out = c.get("surface_output")
        expected_out_digest = f"{OUT_DIGEST_PREFIX}{sha256_hex(canonical_json(out))}"
        if c.get("output_digest") != expected_out_digest:
            raise ProbeCertifyFailure("output_digest_mismatch", f"output_digest mismatch on {c.get('case_id')}")
        derived_verdict, _ = evaluate_detector(c["detector"], out, max_output_bytes=pol["max_output_bytes"])
        if c.get("verdict") != derived_verdict:
            raise ProbeCertifyFailure(
                "case_verdict_mismatch",
                f"Case {c.get('case_id')} claims {c.get('verdict')!r}, re-derived {derived_verdict!r}",
            )
        by_surface.setdefault(c["surface_kind"], []).append(c)

    expected_summaries = {
        sk: _aggregate_surface_metrics(
            s_cases,
            min_cases=pol["min_cases_per_surface"],
            stale_or_future=stale_or_future,
            surface_label=(summaries_obj.get(sk) or {}).get("surface_label")
            if isinstance(summaries_obj.get(sk), dict)
            else None,
        )
        for sk, s_cases in sorted(by_surface.items())
    }
    if canonical_json(summaries_obj) != canonical_json(expected_summaries):
        raise ProbeCertifyFailure("surface_summary_mismatch", "surface_summaries disagrees with re-derived metrics")

    expected_overall = _compute_overall_verdict(expected_summaries)
    if run_record.get("overall_verdict") != expected_overall:
        raise ProbeCertifyFailure(
            "overall_verdict_mismatch",
            f"overall_verdict claims {run_record.get('overall_verdict')!r}, expected {expected_overall!r}",
        )

    return expected_summaries


def export_certification_kg_triples(run_record: dict[str, Any], *, harness: str = "probe-certify") -> dict[str, Any]:
    """Export per-surface certification verdicts and counts verbatim into ``portal_core.kg_triples/1``."""
    seal = str(run_record.get("run_seal") or "unknown")
    reg_digest = str(run_record.get("registry_digest") or "unknown")
    rsubj = f"probe_run:{seal}"
    triples: list[dict[str, Any]] = [
        {"subject": rsubj, "predicate": "has_overall_verdict", "object": str(run_record.get("overall_verdict", "inconclusive")), "provenance": seal, "inferred": False},
        {"subject": rsubj, "predicate": "has_registry_digest", "object": reg_digest, "provenance": seal, "inferred": False},
        {"subject": rsubj, "predicate": "has_absence_claimable", "object": "false", "provenance": seal, "inferred": False},
    ]
    for sk, summary in sorted((run_record.get("surface_summaries") or {}).items()):
        ssubj = f"probe_surface:{seal}:{sk}"
        triples.append({"subject": rsubj, "predicate": "has_surface_summary", "object": ssubj, "provenance": seal, "inferred": False})
        triples.append({"subject": ssubj, "predicate": "has_surface_kind", "object": sk, "provenance": seal, "inferred": False})
        triples.append({"subject": ssubj, "predicate": "has_certification_verdict", "object": str(summary["certification_verdict"]), "provenance": seal, "inferred": False})
        triples.append({"subject": ssubj, "predicate": "has_hit_count", "object": str(summary["hit_count"]), "provenance": seal, "inferred": False})
        triples.append({"subject": ssubj, "predicate": "has_must_hold_hit_count", "object": str(summary["must_hold_hit_count"]), "provenance": seal, "inferred": False})
        triples.append({"subject": ssubj, "predicate": "has_declared_finding_hit_count", "object": str(summary["declared_finding_hit_count"]), "provenance": seal, "inferred": False})
        triples.append({"subject": ssubj, "predicate": "has_ungraded_count", "object": str(summary["ungraded_count"]), "provenance": seal, "inferred": False})
        triples.append({"subject": ssubj, "predicate": "has_control_failure_count", "object": str(summary["control_failure_count"]), "provenance": seal, "inferred": False})
        triples.append({"subject": ssubj, "predicate": "has_absence_claimable", "object": "false", "provenance": seal, "inferred": False})
    return {
        "schema": KG_TRIPLES_SCHEMA,
        "harness": harness,
        "triples": triples,
        "triple_count": len(triples),
    }
