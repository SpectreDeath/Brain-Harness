"""Declared degradation mode & variance disclosure in run receipts (Strata #8).

Concept mined from ``Niko1221/Strata`` (``strata-mining-2026-12-26.md`` #8):
- Independent pure-stdlib implementation; no code copied, no new dependencies,
  no engine adopted. All run receipts, contracts, declarations, variance
  records, and policies are parsed strictly as inert JSON data and are NEVER
  executed.
- Declared degradation: a degraded/faster run receipt carries an explicit
  sealed declaration (``dgdc:``) naming ``mode_name``, non-empty
  ``what_reduced`` list, ``expected_quality_cost`` (bounded interval or explicit
  ``unknown`` — never claimed ``none``/``0`` for a reduced mode), and
  ``selector`` / ``selector_kind`` (``policy``/``operator``/``budget``/
  ``runtime_fallback``) recorded strictly as a claim
  (``selector_is_claim_not_attestation=True``).
- Shape over label: observed shape (``loop_count``, ``context_tokens``,
  ``verification_tier``, plus optional ``routed_experts``, ``draft_budget``,
  ``tool_surface``) is compared strictly against the declared contract shape.
  A run labelled ``full``/``standard``/``clean``/``verified``/``latest``/``safe``
  whose observed shape falls below contract reads ``degraded_undeclared`` (or
  ``degraded_declared`` if validly declared) with contradictions named.
- Post-hoc declaration detection: declarations stamped after
  ``receipt.recorded_at_utc`` (or added after verdict during re-derivation) are
  caught and blocked as ``degraded_undeclared`` / ``rederivation_mismatch``.
- Run-to-run variance disclosure: known nondeterminism sources
  (``residency``, ``adaptation``, ``draft_acceptance``, ``quantization``,
  ``batching``, ``non_deterministic_seed``) are recorded with sealed
  ``dgvr:`` entries. Any observed variance source absent from recorded
  disclosures (or unsealed) blocks reproducibility claims
  (``reproducibility_blocked`` / ``claim_blocked=True``). Disclosed variance
  also sets ``reproducibility_eligible=False``.
- Gate discipline: degraded runs cannot satisfy a non-degraded contract or
  promotion gate without an explicit contract allowance naming that mode and
  permitted reductions. Duplicate receipts for the same ``run_id`` with
  conflicting shape/mode/declaration emit ``conflict_duplicate_receipt``.
- Policy floors: unknown keys at every level block fail-closed; ``policy=None``
  uses bounded defaults; null policy fields and strict-type violations block;
  ``hide_degradation``, ``allow_silent_degrade``, ``trust_mode_label``, and
  ``allow_degraded_in_full_contract`` cannot be enabled.
- Unkeyed SHA-256 seals (``dgdc:``, ``dgvr:``, ``dgct:``, ``dgrc:``, ``dgev:``)
  are tamper-evident checksums against accidental edits and inconsistent
  re-seals, not keyed cryptographic signatures. Every no-source surface
  (``verify``, KG export, all projections, and ``gate_promotion``) re-derives
  reduced dimensions, variance gaps, contradictions, and verdicts from embedded
  source records.
- ``absence_claimable`` is strictly ``False`` on every verdict, record, batch
  summary, projection, gate decision, and KG triple. Unknown is never safe,
  absent, deterministic, or unrestricted.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "degradation_mode.policy/1"
DECLARATION_SCHEMA = "degradation_mode.declaration/1"
VARIANCE_SCHEMA = "degradation_mode.variance_source/1"
CONTRACT_SCHEMA = "degradation_mode.contract_shape/1"
RECEIPT_SCHEMA = "degradation_mode.run_receipt/1"
EVALUATION_SCHEMA = "degradation_mode.evaluation/1"
BATCH_EVALUATION_SCHEMA = "degradation_mode.batch_evaluation/1"
KG_TRIPLES_SCHEMA = "degradation_mode.kg_triples/1"

DECL_SEAL_PREFIX = "dgdc:"
VAR_SEAL_PREFIX = "dgvr:"
CONTRACT_SEAL_PREFIX = "dgct:"
RECEIPT_SEAL_PREFIX = "dgrc:"
EVAL_SEAL_PREFIX = "dgev:"

VERIFICATION_TIERS: tuple[str, ...] = ("none", "minimal", "standard", "strict", "full")
VERIFICATION_TIER_RANK: dict[str, int] = {tier: idx for idx, tier in enumerate(VERIFICATION_TIERS)}

CORE_SHAPE_DIMENSIONS: tuple[str, ...] = ("loop_count", "context_tokens", "verification_tier")
OPTIONAL_SHAPE_DIMENSIONS: tuple[str, ...] = ("routed_experts", "draft_budget", "tool_surface")
ALL_REDUCTION_DIMENSIONS: tuple[str, ...] = CORE_SHAPE_DIMENSIONS + OPTIONAL_SHAPE_DIMENSIONS

SELECTOR_KINDS: tuple[str, ...] = ("policy", "operator", "budget", "runtime_fallback")
VARIANCE_KINDS: tuple[str, ...] = (
    "residency",
    "adaptation",
    "draft_acceptance",
    "quantization",
    "batching",
    "non_deterministic_seed",
)

NON_DEGRADED_MODES: frozenset[str] = frozenset({"full", "standard"})
DEGRADED_MODES: frozenset[str] = frozenset({"faster", "degraded", "minimal", "emergency", "reduced", "fast"})
VALID_MODE_NAMES: frozenset[str] = NON_DEGRADED_MODES | DEGRADED_MODES | frozenset({"unknown"})

VERDICTS: tuple[str, ...] = (
    "full_clean",
    "degraded_declared",
    "degraded_undeclared",
    "reproducibility_blocked",
    "conflict_duplicate_receipt",
    "stale_record",
    "incomplete",
    "unknown",
)

WIRED_SURFACES: tuple[str, ...] = (
    "gateway_decision",
    "capability_scorecard",
    "evidence_packet",
)
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_model_gateway_faster_mode",
    "live_kv_expert_residency_probe",
    "live_draft_acceptance_telemetry",
)
VALID_SURFACES: tuple[str, ...] = WIRED_SURFACES + ("generic_fixture",)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "full",
        "standard",
        "latest",
        "safe",
        "deterministic",
        "reproducible",
        "complete",
        "lossless",
        "no_degradation",
        "ok",
    }
)
FLEET_WHOLE_SCOPES: frozenset[str] = frozenset(
    {
        "fleet",
        "whole",
        "whole_fleet",
        "all_runs",
        "all_surfaces",
        "full",
        "fleet_wide",
    }
)

DEGRADATION_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (dgdc:/dgvr:/dgct:/dgrc:/dgev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal / identity relabel remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Selector identity (policy/operator/budget/runtime_fallback), expected quality-cost intervals, and observed shape/variance records are provenance claims, not live runtime attestation (records_are_claims_not_attestation=true, selector_is_claim_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, receipt evaluation, batch summary, projection, gate decision, and KG triple; a full_clean verdict never guarantees no unrecorded reduction or nondeterminism occurred.",
    "Unknown or omitted shape fields, variance flags, or quality-cost estimates read unknown (never zero-cost, lossless, safe, or deterministic).",
    "Offline/fixture scope only; live_model_gateway_faster_mode, live_kv_expert_residency_probe, and live_draft_acceptance_telemetry are de-scoped pending a live-telemetry and model-runtime bounds decision.",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_DECL_SEAL_RX = re.compile(r"^dgdc:[0-9a-f]{64}$")
_VAR_SEAL_RX = re.compile(r"^dgvr:[0-9a-f]{64}$")
_CONTRACT_SEAL_RX = re.compile(r"^dgct:[0-9a-f]{64}$")
_RECEIPT_SEAL_RX = re.compile(r"^dgrc:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^dgev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 31_536_000
MAX_LOOP_COUNT = 10_000
MAX_CONTEXT_TOKENS = 100_000_000
MAX_ROUTED_EXPERTS = 10_000
MAX_DRAFT_BUDGET = 10_000
MAX_TOOL_SURFACE = 10_000
MAX_QUALITY_COST_VALUE = 1_000_000.0
MAX_BATCH_RECEIPTS = 1_000

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "require_declaration_for_degradation": True,
    "allow_silent_degrade": False,
    "hide_degradation": False,
    "trust_mode_label": False,
    "allow_degraded_in_full_contract": False,
    "require_variance_disclosure": True,
    "require_nonzero_quality_cost_or_unknown": True,
    "max_record_age_seconds": 86_400,
    "min_contract_loop_count": 1,
    "min_contract_context_tokens": 100,
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_QUALITY_COST_KEYS: frozenset[str] = frozenset({"status", "lower", "upper", "metric", "unit"})
ALLOWED_SHAPE_KEYS: frozenset[str] = frozenset(ALL_REDUCTION_DIMENSIONS)
ALLOWED_ALLOWANCE_KEYS: frozenset[str] = frozenset({"allowed_modes", "allowed_reductions", "require_declaration"})
ALLOWED_CONTRACT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "contract_id",
        "capability_id",
        "min_shape",
        "allow_degraded_modes",
        "allow_variance_for_reproducibility",
        "contract_seal",
    }
)
ALLOWED_DECLARATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "mode_name",
        "what_reduced",
        "expected_quality_cost",
        "selector",
        "selector_kind",
        "declared_at_utc",
        "notes",
        "declaration_seal",
    }
)
ALLOWED_VARIANCE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "source_id",
        "kind",
        "description",
        "impact_bound",
        "disclosed_at_utc",
        "variance_seal",
    }
)
ALLOWED_RECEIPT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "fleet_id",
        "capability_id",
        "mode_label",
        "declared_label",
        "declared_scope",
        "observed_shape",
        "observed_variance_kinds",
        "recorded_variance_sources",
        "degradation_declaration",
        "recorded_at_utc",
        "artifact_digest",
        "receipt_seal",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "fleet_id",
        "capability_id",
        "as_of_utc",
        "recorded_at_utc",
        "age_seconds",
        "policy",
        "verdict",
        "is_degraded",
        "degradation_declared",
        "degradation_undeclared",
        "declaration_status",
        "mode_label",
        "effective_mode",
        "reduced_dimensions",
        "uncovered_reductions",
        "quality_cost",
        "selector_claim",
        "selector_is_claim_not_attestation",
        "variance_status",
        "variance_disclosed",
        "observed_variance_kinds",
        "recorded_variance_kinds",
        "unrecorded_variance_kinds",
        "unrecorded_variance_present",
        "reproducibility_eligible",
        "full_contract_satisfied",
        "degradation_allowance_used",
        "promotion_eligible",
        "claim_blocked",
        "reasons",
        "contradictions",
        "label_contradicts_shape",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
        "contract_shape",
        "observed_shape",
        "declaration",
        "variance_sources",
        "receipt_seal",
        "contract_seal",
        "wired_surfaces",
        "de_scoped_surfaces",
        "unwired_surfaces_status",
        "limitations",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)


class DegradationModeFailure(ValueError):
    """Fail-closed error for invalid schema, policy floor, seal, type, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise DegradationModeFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
    if isinstance(data, Mapping):
        for k, v in data.items():
            _assert_finite(v, f"{path}.{k}")
    elif isinstance(data, (list, tuple)):
        for idx, item in enumerate(data):
            _assert_finite(item, f"{path}[{idx}]")


def canonical_json(data: Any) -> str:
    _assert_finite(data)
    try:
        return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except ValueError as exc:
        raise DegradationModeFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise DegradationModeFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise DegradationModeFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise DegradationModeFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise DegradationModeFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except DegradationModeFailure:
        raise
    except Exception as exc:
        raise DegradationModeFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int) -> int:
    if not _is_strict_int(val):
        raise DegradationModeFailure("type_error", f"{field} must be a strict int (got {type(val).__name__})")
    if val < lo or val > hi:
        raise DegradationModeFailure("out_of_bounds", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise DegradationModeFailure("type_error", f"{field} must be a strict bool (got {type(val).__name__})")
    return val


def _require_finite_number(val: Any, field: str, *, lo: float, hi: float) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise DegradationModeFailure("type_error", f"{field} must be a finite int or float (got {type(val).__name__})")
    if isinstance(val, int):
        if val < lo or val > hi:
            raise DegradationModeFailure("out_of_bounds", f"{field}={val} outside [{lo}, {hi}]")
        return float(val)
    if not math.isfinite(val):
        raise DegradationModeFailure("non_finite_value", f"{field} must be finite (got {val!r})")
    if val < lo or val > hi:
        raise DegradationModeFailure("out_of_bounds", f"{field}={val} outside [{lo}, {hi}]")
    return float(val)


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise DegradationModeFailure(
            "invalid_identifier",
            f"{field} must match strict ASCII identifier pattern (no homoglyphs/whitespace/control chars)",
        )
    return val


def _check_text_opt(val: Any, field: str, *, max_len: int = 256) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise DegradationModeFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars) or null")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise DegradationModeFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _check_digest(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _DIGEST_RX.match(val):
        raise DegradationModeFailure("invalid_hash", f"{field} must match 'sha256:<64 lowercase hex>'")
    return val


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise DegradationModeFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise DegradationModeFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def compute_declaration_seal(decl: Mapping[str, Any]) -> str:
    body = {k: v for k, v in decl.items() if k != "declaration_seal"}
    return f"{DECL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_variance_seal(var: Mapping[str, Any]) -> str:
    body = {k: v for k, v in var.items() if k != "variance_seal"}
    return f"{VAR_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_contract_seal(contract: Mapping[str, Any]) -> str:
    body = {k: v for k, v in contract.items() if k != "contract_seal"}
    return f"{CONTRACT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_receipt_seal(receipt: Mapping[str, Any]) -> str:
    body = {k: v for k, v in receipt.items() if k != "receipt_seal"}
    return f"{RECEIPT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy uses bounded defaults; unknown keys and weakened floors block."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise DegradationModeFailure("type_error", "policy must be an object or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise DegradationModeFailure("unknown_policy_key", f"Unknown policy key(s) blocked: {unknown}")
    for k, v in policy.items():
        if v is None:
            raise DegradationModeFailure("null_policy_field", f"policy.{k} cannot be null (cannot weaken bounded defaults)")
    schema = policy.get("schema", POLICY_SCHEMA)
    if schema != POLICY_SCHEMA:
        raise DegradationModeFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    for bkey, required in (
        ("require_declaration_for_degradation", True),
        ("allow_silent_degrade", False),
        ("hide_degradation", False),
        ("trust_mode_label", False),
        ("allow_degraded_in_full_contract", False),
        ("require_variance_disclosure", True),
        ("require_nonzero_quality_cost_or_unknown", True),
    ):
        bval = _require_strict_bool(policy.get(bkey, required), f"policy.{bkey}")
        if bval is not required:
            raise DegradationModeFailure(
                "policy_floor_violation",
                f"policy.{bkey} cannot be weakened to {bval!r} (required {required!r})",
            )

    max_age = _require_strict_int(
        policy.get("max_record_age_seconds", DEFAULT_POLICY["max_record_age_seconds"]),
        "policy.max_record_age_seconds",
        lo=MAX_RECORD_AGE_FLOOR,
        hi=MAX_RECORD_AGE_CEILING,
    )
    min_loop = _require_strict_int(
        policy.get("min_contract_loop_count", DEFAULT_POLICY["min_contract_loop_count"]),
        "policy.min_contract_loop_count",
        lo=1,
        hi=MAX_LOOP_COUNT,
    )
    min_ctx = _require_strict_int(
        policy.get("min_contract_context_tokens", DEFAULT_POLICY["min_contract_context_tokens"]),
        "policy.min_contract_context_tokens",
        lo=1,
        hi=MAX_CONTEXT_TOKENS,
    )
    return {
        "schema": POLICY_SCHEMA,
        "require_declaration_for_degradation": True,
        "allow_silent_degrade": False,
        "hide_degradation": False,
        "trust_mode_label": False,
        "allow_degraded_in_full_contract": False,
        "require_variance_disclosure": True,
        "require_nonzero_quality_cost_or_unknown": True,
        "max_record_age_seconds": max_age,
        "min_contract_loop_count": min_loop,
        "min_contract_context_tokens": min_ctx,
    }


def _validate_quality_cost(raw: Any, field: str) -> dict[str, Any]:
    """Validate expected quality cost as interval or explicit unknown (rejects malformed/non-finite/bool)."""
    if raw is None:
        return {"status": "unknown", "lower": None, "upper": None, "metric": None, "unit": None}
    if isinstance(raw, str):
        if raw.lower() == "unknown":
            return {"status": "unknown", "lower": None, "upper": None, "metric": None, "unit": None}
        if raw.lower() == "none":
            return {"status": "none_claimed", "lower": 0.0, "upper": 0.0, "metric": None, "unit": None}
        raise DegradationModeFailure("type_error", f"{field} string must be 'unknown' or 'none'")
    if not isinstance(raw, Mapping):
        raise DegradationModeFailure("type_error", f"{field} must be an object, 'unknown', 'none', or null")
    unknown = sorted(set(raw.keys()) - ALLOWED_QUALITY_COST_KEYS)
    if unknown:
        raise DegradationModeFailure("unknown_key", f"Unknown key(s) in {field}: {unknown}")
    status = raw.get("status")
    if status is None:
        return {"status": "unknown", "lower": None, "upper": None, "metric": None, "unit": None}
    if not isinstance(status, str) or status not in ("interval", "unknown", "none", "none_claimed"):
        raise DegradationModeFailure("invalid_quality_cost", f"{field}.status invalid: {status!r}")
    metric = _check_text_opt(raw.get("metric"), f"{field}.metric", max_len=64)
    unit = _check_text_opt(raw.get("unit"), f"{field}.unit", max_len=32)
    if status == "unknown":
        if raw.get("lower") is not None or raw.get("upper") is not None:
            raise DegradationModeFailure("invalid_quality_cost", f"{field} status='unknown' cannot carry numeric bounds")
        return {"status": "unknown", "lower": None, "upper": None, "metric": metric, "unit": unit}
    if status in ("none", "none_claimed"):
        return {"status": "none_claimed", "lower": 0.0, "upper": 0.0, "metric": metric, "unit": unit}
    lo_raw = raw.get("lower")
    hi_raw = raw.get("upper")
    if lo_raw is None or hi_raw is None:
        return {"status": "unknown", "lower": None, "upper": None, "metric": metric, "unit": unit}
    upper_cap = 1.0 if unit == "fraction" else MAX_QUALITY_COST_VALUE
    lo = _require_finite_number(lo_raw, f"{field}.lower", lo=0.0, hi=upper_cap)
    hi = _require_finite_number(hi_raw, f"{field}.upper", lo=0.0, hi=upper_cap)
    if lo > hi:
        raise DegradationModeFailure("out_of_bounds", f"{field}.lower={lo} exceeds upper={hi}")
    if hi == 0.0:
        return {"status": "none_claimed", "lower": 0.0, "upper": 0.0, "metric": metric, "unit": unit}
    return {"status": "interval", "lower": lo, "upper": hi, "metric": metric, "unit": unit}


def _validate_shape(raw: Any, field: str, *, allow_none_fields: bool) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise DegradationModeFailure("type_error", f"{field} must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_SHAPE_KEYS)
    if unknown:
        raise DegradationModeFailure("unknown_key", f"Unknown key(s) in {field}: {unknown}")
    out: dict[str, Any] = {}
    int_caps = {
        "loop_count": (0 if allow_none_fields else 1, MAX_LOOP_COUNT),
        "context_tokens": (0 if allow_none_fields else 1, MAX_CONTEXT_TOKENS),
        "routed_experts": (0, MAX_ROUTED_EXPERTS),
        "draft_budget": (0, MAX_DRAFT_BUDGET),
        "tool_surface": (0, MAX_TOOL_SURFACE),
    }
    for dim in ALL_REDUCTION_DIMENSIONS:
        val = raw.get(dim)
        if val is None:
            out[dim] = None
        elif dim == "verification_tier":
            if not isinstance(val, str) or val not in VERIFICATION_TIERS:
                raise DegradationModeFailure("invalid_verification_tier", f"{field}.verification_tier must be one of {VERIFICATION_TIERS}")
            out[dim] = val
        else:
            lo, hi = int_caps[dim]
            out[dim] = _require_strict_int(val, f"{field}.{dim}", lo=lo, hi=hi)
    return out


def build_contract_shape(
    *,
    contract_id: str,
    min_shape: Mapping[str, Any],
    capability_id: str | None = None,
    allow_degraded_modes: Mapping[str, Any] | None = None,
    allow_variance_for_reproducibility: bool = False,
) -> dict[str, Any]:
    """Construct and seal a canonical ``degradation_mode.contract_shape/1`` record."""
    cid = _check_clean_id(contract_id, "contract_id")
    cap = _check_clean_id(capability_id, "capability_id") if capability_id is not None else None
    ms = _validate_shape(min_shape, "min_shape", allow_none_fields=False)
    for dim in CORE_SHAPE_DIMENSIONS:
        if ms[dim] is None:
            raise DegradationModeFailure("missing_field", f"contract.min_shape.{dim} is required")
    allow_var = _require_strict_bool(allow_variance_for_reproducibility, "allow_variance_for_reproducibility")
    allowance: dict[str, Any] | None = None
    if allow_degraded_modes is not None:
        allowance = _validate_allowance(allow_degraded_modes, "allow_degraded_modes")
    rec: dict[str, Any] = {
        "schema": CONTRACT_SCHEMA,
        "contract_id": cid,
        "capability_id": cap,
        "min_shape": ms,
        "allow_degraded_modes": allowance,
        "allow_variance_for_reproducibility": allow_var,
    }
    rec["contract_seal"] = compute_contract_seal(rec)
    return rec


def _validate_allowance(raw: Any, field: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise DegradationModeFailure("type_error", f"{field} must be an object or null")
    unknown = sorted(set(raw.keys()) - ALLOWED_ALLOWANCE_KEYS)
    if unknown:
        raise DegradationModeFailure("unknown_key", f"Unknown key(s) in {field}: {unknown}")
    modes_raw = raw.get("allowed_modes")
    if not isinstance(modes_raw, list) or not modes_raw:
        raise DegradationModeFailure("type_error", f"{field}.allowed_modes must be a non-empty list")
    modes: list[str] = []
    for m in modes_raw:
        if not isinstance(m, str) or m not in DEGRADED_MODES:
            raise DegradationModeFailure("invalid_mode_name", f"{field}.allowed_modes entry invalid: {m!r}")
        if m not in modes:
            modes.append(m)
    red_raw = raw.get("allowed_reductions")
    if not isinstance(red_raw, list) or not red_raw:
        raise DegradationModeFailure("type_error", f"{field}.allowed_reductions must be a non-empty list")
    reds: list[str] = []
    for r in red_raw:
        if not isinstance(r, str) or r not in ALL_REDUCTION_DIMENSIONS:
            raise DegradationModeFailure("invalid_dimension", f"{field}.allowed_reductions entry invalid: {r!r}")
        if r not in reds:
            reds.append(r)
    req_decl = _require_strict_bool(raw.get("require_declaration", True), f"{field}.require_declaration")
    if req_decl is not True:
        raise DegradationModeFailure("policy_floor_violation", f"{field}.require_declaration cannot be weakened to false")
    return {
        "allowed_modes": sorted(modes),
        "allowed_reductions": sorted(reds),
        "require_declaration": True,
    }


def build_degradation_declaration(
    *,
    run_id: str,
    mode_name: str,
    what_reduced: Sequence[str],
    expected_quality_cost: Mapping[str, Any] | str | None,
    selector: str,
    selector_kind: str,
    declared_at_utc: str,
    notes: str | None = None,
) -> dict[str, Any]:
    """Construct and seal a canonical ``degradation_mode.declaration/1`` record."""
    rid = _check_clean_id(run_id, "run_id")
    mname = _check_clean_id(mode_name, "mode_name").lower()
    if mname not in DEGRADED_MODES:
        raise DegradationModeFailure("invalid_mode_name", f"declaration.mode_name must be one of {sorted(DEGRADED_MODES)} (got {mname!r})")
    if not isinstance(what_reduced, Sequence) or isinstance(what_reduced, (str, bytes)):
        raise DegradationModeFailure("type_error", "what_reduced must be a list")
    cleaned_red: list[str] = []
    for item in what_reduced:
        if not isinstance(item, str) or item not in ALL_REDUCTION_DIMENSIONS:
            raise DegradationModeFailure("invalid_dimension", f"Invalid what_reduced dimension: {item!r}")
        if item not in cleaned_red:
            cleaned_red.append(item)
    qc = _validate_quality_cost(expected_quality_cost, "expected_quality_cost")
    sel = _check_clean_id(selector, "selector")
    if not isinstance(selector_kind, str) or selector_kind not in SELECTOR_KINDS:
        raise DegradationModeFailure("invalid_selector_kind", f"selector_kind must be one of {SELECTOR_KINDS}")
    parse_iso_utc(declared_at_utc, "declared_at_utc")
    nt = _check_text_opt(notes, "notes", max_len=256)
    rec: dict[str, Any] = {
        "schema": DECLARATION_SCHEMA,
        "run_id": rid,
        "mode_name": mname,
        "what_reduced": sorted(cleaned_red),
        "expected_quality_cost": qc,
        "selector": sel,
        "selector_kind": selector_kind,
        "declared_at_utc": declared_at_utc,
        "notes": nt,
    }
    rec["declaration_seal"] = compute_declaration_seal(rec)
    return rec


def build_variance_source(
    *,
    source_id: str,
    kind: str,
    description: str,
    disclosed_at_utc: str,
    impact_bound: Mapping[str, Any] | str | None = "unknown",
) -> dict[str, Any]:
    """Construct and seal a canonical ``degradation_mode.variance_source/1`` record."""
    sid = _check_clean_id(source_id, "source_id")
    if not isinstance(kind, str) or kind not in VARIANCE_KINDS:
        raise DegradationModeFailure("invalid_variance_kind", f"variance kind must be one of {VARIANCE_KINDS}")
    desc = _check_text_opt(description, "description", max_len=256)
    if desc is None:
        raise DegradationModeFailure("missing_field", "variance description must be non-empty")
    parse_iso_utc(disclosed_at_utc, "disclosed_at_utc")
    impact = _validate_quality_cost(impact_bound, "impact_bound")
    rec: dict[str, Any] = {
        "schema": VARIANCE_SCHEMA,
        "source_id": sid,
        "kind": kind,
        "description": desc,
        "impact_bound": impact,
        "disclosed_at_utc": disclosed_at_utc,
    }
    rec["variance_seal"] = compute_variance_seal(rec)
    return rec


def build_run_receipt(
    *,
    run_id: str,
    surface: str,
    observed_shape: Mapping[str, Any],
    recorded_at_utc: str,
    mode_label: str = "full",
    fleet_id: str = "fleet-gov-1",
    capability_id: str | None = None,
    observed_variance_kinds: Sequence[str] | None = None,
    recorded_variance_sources: Sequence[Mapping[str, Any]] | None = None,
    degradation_declaration: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    artifact_digest: str | None = None,
) -> dict[str, Any]:
    """Construct and seal a canonical ``degradation_mode.run_receipt/1`` record."""
    rid = _check_clean_id(run_id, "run_id")
    surf = _check_clean_id(surface, "surface")
    if surf not in VALID_SURFACES:
        raise DegradationModeFailure("unsupported_surface", f"Unsupported surface {surf!r}")
    flt = _check_clean_id(fleet_id, "fleet_id")
    cap = _check_clean_id(capability_id, "capability_id") if capability_id is not None else None
    mlbl = _check_clean_id(mode_label, "mode_label").lower()
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    shape = _validate_shape(observed_shape, "observed_shape", allow_none_fields=True)
    obs_var: list[str] | None = None
    if observed_variance_kinds is not None:
        if not isinstance(observed_variance_kinds, Sequence) or isinstance(observed_variance_kinds, (str, bytes)):
            raise DegradationModeFailure("type_error", "observed_variance_kinds must be a list or null")
        obs_var = []
        for k in observed_variance_kinds:
            if not isinstance(k, str) or k not in VARIANCE_KINDS:
                raise DegradationModeFailure("invalid_variance_kind", f"Invalid observed variance kind: {k!r}")
            if k not in obs_var:
                obs_var.append(k)
        obs_var.sort()
    rec_vars: list[dict[str, Any]] = []
    if recorded_variance_sources is not None:
        if not isinstance(recorded_variance_sources, Sequence) or isinstance(recorded_variance_sources, (str, bytes)):
            raise DegradationModeFailure("type_error", "recorded_variance_sources must be a list or null")
        for idx, vs in enumerate(recorded_variance_sources):
            rec_vars.append(_normalize_variance_source_raw(vs, idx, require_valid_seal=True))
        rec_vars.sort(key=lambda x: (x["kind"], x["source_id"]))
    decl_norm = (
        _normalize_declaration_raw(degradation_declaration, require_valid_seal=True)
        if degradation_declaration is not None
        else None
    )
    dlbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    dscope = _check_text_opt(declared_scope, "declared_scope", max_len=128)
    dig = _check_digest(artifact_digest, "artifact_digest") if artifact_digest is not None else None

    rec: dict[str, Any] = {
        "schema": RECEIPT_SCHEMA,
        "run_id": rid,
        "surface": surf,
        "fleet_id": flt,
        "capability_id": cap,
        "mode_label": mlbl,
        "declared_label": dlbl,
        "declared_scope": dscope,
        "observed_shape": shape,
        "observed_variance_kinds": obs_var,
        "recorded_variance_sources": rec_vars,
        "degradation_declaration": decl_norm,
        "recorded_at_utc": recorded_at_utc,
        "artifact_digest": dig,
    }
    rec["receipt_seal"] = compute_receipt_seal(rec)
    return rec


def _normalize_contract_raw(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise DegradationModeFailure("type_error", "contract must be an object or null")
    unknown = sorted(set(raw.keys()) - ALLOWED_CONTRACT_KEYS)
    if unknown:
        raise DegradationModeFailure("unknown_key", f"Unknown key(s) in contract: {unknown}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != CONTRACT_SCHEMA:
        raise DegradationModeFailure("invalid_schema", f"contract.schema must be {CONTRACT_SCHEMA!r}")
    seal_ok = False
    seal = raw.get("contract_seal")
    if seal is not None:
        if not isinstance(seal, str) or not _CONTRACT_SEAL_RX.match(seal):
            raise DegradationModeFailure("invalid_contract_seal", "contract_seal malformed")
        if compute_contract_seal(raw) != seal:
            raise DegradationModeFailure("forged_contract_seal", "contract_seal mismatch against canonical body")
        seal_ok = True
    cid = _check_clean_id(raw.get("contract_id"), "contract.contract_id") if raw.get("contract_id") is not None else None
    cap = _check_clean_id(raw.get("capability_id"), "contract.capability_id") if raw.get("capability_id") is not None else None
    ms = _validate_shape(raw["min_shape"], "contract.min_shape", allow_none_fields=True) if raw.get("min_shape") is not None else {d: None for d in ALL_REDUCTION_DIMENSIONS}
    allowance = _validate_allowance(raw["allow_degraded_modes"], "contract.allow_degraded_modes") if raw.get("allow_degraded_modes") is not None else None
    allow_var = _require_strict_bool(raw.get("allow_variance_for_reproducibility", False), "contract.allow_variance_for_reproducibility")
    out = {
        "schema": CONTRACT_SCHEMA,
        "contract_id": cid,
        "capability_id": cap,
        "min_shape": ms,
        "allow_degraded_modes": allowance,
        "allow_variance_for_reproducibility": allow_var,
        "contract_seal": seal,
    }
    return out, seal_ok


def _normalize_declaration_raw(raw: Mapping[str, Any], *, require_valid_seal: bool = False) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise DegradationModeFailure("type_error", "degradation_declaration must be an object or null")
    unknown = sorted(set(raw.keys()) - ALLOWED_DECLARATION_KEYS)
    if unknown:
        raise DegradationModeFailure("unknown_key", f"Unknown key(s) in degradation_declaration: {unknown}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != DECLARATION_SCHEMA:
        raise DegradationModeFailure("invalid_schema", f"degradation_declaration.schema must be {DECLARATION_SCHEMA!r}")
    seal = raw.get("declaration_seal")
    if seal is not None:
        if not isinstance(seal, str) or not _DECL_SEAL_RX.match(seal):
            raise DegradationModeFailure("invalid_declaration_seal", "declaration_seal malformed")
        if compute_declaration_seal(raw) != seal:
            raise DegradationModeFailure("forged_declaration_seal", "declaration_seal mismatch against canonical body")
    elif require_valid_seal:
        raise DegradationModeFailure("missing_declaration_seal", "declaration_seal required")
    rid = _check_clean_id(raw["run_id"], "degradation_declaration.run_id") if raw.get("run_id") is not None else None
    mname = _check_clean_id(raw["mode_name"], "degradation_declaration.mode_name").lower() if raw.get("mode_name") is not None else None
    wr_raw = raw.get("what_reduced")
    wr: list[str] = []
    if wr_raw is not None:
        if not isinstance(wr_raw, Sequence) or isinstance(wr_raw, (str, bytes)):
            raise DegradationModeFailure("type_error", "degradation_declaration.what_reduced must be a list or null")
        for item in wr_raw:
            if not isinstance(item, str) or item not in ALL_REDUCTION_DIMENSIONS:
                raise DegradationModeFailure("invalid_dimension", f"Invalid what_reduced dimension: {item!r}")
            if item not in wr:
                wr.append(item)
        wr.sort()
    qc = _validate_quality_cost(raw.get("expected_quality_cost"), "degradation_declaration.expected_quality_cost")
    sel = _check_clean_id(raw["selector"], "degradation_declaration.selector") if raw.get("selector") is not None else None
    sk = raw.get("selector_kind")
    if sk is not None and (not isinstance(sk, str) or sk not in SELECTOR_KINDS):
        raise DegradationModeFailure("invalid_selector_kind", f"selector_kind must be one of {SELECTOR_KINDS}")
    decl_dt = raw.get("declared_at_utc")
    if decl_dt is not None:
        parse_iso_utc(decl_dt, "degradation_declaration.declared_at_utc")
    nt = _check_text_opt(raw.get("notes"), "degradation_declaration.notes", max_len=256)
    return {
        "schema": DECLARATION_SCHEMA,
        "run_id": rid,
        "mode_name": mname,
        "what_reduced": wr,
        "expected_quality_cost": qc,
        "selector": sel,
        "selector_kind": sk,
        "declared_at_utc": decl_dt,
        "notes": nt,
        "declaration_seal": seal,
    }


def _normalize_variance_source_raw(raw: Mapping[str, Any], idx: int, *, require_valid_seal: bool = False) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise DegradationModeFailure("type_error", f"recorded_variance_sources[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_VARIANCE_KEYS)
    if unknown:
        raise DegradationModeFailure("unknown_key", f"Unknown key(s) in recorded_variance_sources[{idx}]: {unknown}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != VARIANCE_SCHEMA:
        raise DegradationModeFailure("invalid_schema", f"recorded_variance_sources[{idx}].schema invalid")
    seal = raw.get("variance_seal")
    if seal is not None:
        if not isinstance(seal, str) or not _VAR_SEAL_RX.match(seal):
            raise DegradationModeFailure("invalid_variance_seal", f"recorded_variance_sources[{idx}].variance_seal malformed")
        if compute_variance_seal(raw) != seal:
            raise DegradationModeFailure("forged_variance_seal", f"recorded_variance_sources[{idx}].variance_seal mismatch")
    elif require_valid_seal:
        raise DegradationModeFailure("missing_variance_seal", f"recorded_variance_sources[{idx}].variance_seal required")
    sid = _check_clean_id(raw.get("source_id"), f"recorded_variance_sources[{idx}].source_id")
    kind = raw.get("kind")
    if not isinstance(kind, str) or kind not in VARIANCE_KINDS:
        raise DegradationModeFailure("invalid_variance_kind", f"recorded_variance_sources[{idx}].kind invalid: {kind!r}")
    desc = _check_text_opt(raw.get("description"), f"recorded_variance_sources[{idx}].description", max_len=256)
    dt = raw.get("disclosed_at_utc")
    if dt is not None:
        parse_iso_utc(dt, f"recorded_variance_sources[{idx}].disclosed_at_utc")
    impact = _validate_quality_cost(raw.get("impact_bound"), f"recorded_variance_sources[{idx}].impact_bound")
    return {
        "schema": VARIANCE_SCHEMA,
        "source_id": sid,
        "kind": kind,
        "description": desc,
        "impact_bound": impact,
        "disclosed_at_utc": dt,
        "variance_seal": seal,
    }


def _normalize_receipt_raw(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise DegradationModeFailure("type_error", "receipt must be an object or null")
    unknown = sorted(set(raw.keys()) - ALLOWED_RECEIPT_KEYS)
    if unknown:
        raise DegradationModeFailure("unknown_key", f"Unknown key(s) in receipt: {unknown}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != RECEIPT_SCHEMA:
        raise DegradationModeFailure("invalid_schema", f"receipt.schema must be {RECEIPT_SCHEMA!r}")
    seal_ok = False
    seal = raw.get("receipt_seal")
    if seal is not None:
        if not isinstance(seal, str) or not _RECEIPT_SEAL_RX.match(seal):
            raise DegradationModeFailure("invalid_receipt_seal", "receipt_seal malformed")
        if compute_receipt_seal(raw) != seal:
            raise DegradationModeFailure("forged_receipt_seal", "receipt_seal mismatch against canonical body")
        seal_ok = True
    rid = _check_clean_id(raw["run_id"], "receipt.run_id") if raw.get("run_id") is not None else None
    surf = _check_clean_id(raw["surface"], "receipt.surface") if raw.get("surface") is not None else None
    if surf is not None and surf not in VALID_SURFACES:
        raise DegradationModeFailure("unsupported_surface", f"Unsupported surface {surf!r}")
    flt = _check_clean_id(raw["fleet_id"], "receipt.fleet_id") if raw.get("fleet_id") is not None else None
    cap = _check_clean_id(raw["capability_id"], "receipt.capability_id") if raw.get("capability_id") is not None else None
    mlbl = _check_clean_id(raw["mode_label"], "receipt.mode_label").lower() if raw.get("mode_label") is not None else None
    dlbl = _check_text_opt(raw.get("declared_label"), "receipt.declared_label", max_len=128)
    dscope = _check_text_opt(raw.get("declared_scope"), "receipt.declared_scope", max_len=128)
    obs_shape = (
        _validate_shape(raw["observed_shape"], "receipt.observed_shape", allow_none_fields=True)
        if raw.get("observed_shape") is not None
        else {d: None for d in ALL_REDUCTION_DIMENSIONS}
    )
    obs_var: list[str] | None = None
    if raw.get("observed_variance_kinds") is not None:
        ov_raw = raw["observed_variance_kinds"]
        if not isinstance(ov_raw, Sequence) or isinstance(ov_raw, (str, bytes)):
            raise DegradationModeFailure("type_error", "receipt.observed_variance_kinds must be a list or null")
        obs_var = []
        for k in ov_raw:
            if not isinstance(k, str) or k not in VARIANCE_KINDS:
                raise DegradationModeFailure("invalid_variance_kind", f"Invalid observed_variance_kinds entry: {k!r}")
            if k not in obs_var:
                obs_var.append(k)
        obs_var.sort()
    rec_vars: list[dict[str, Any]] = []
    if raw.get("recorded_variance_sources") is not None:
        rv_raw = raw["recorded_variance_sources"]
        if not isinstance(rv_raw, Sequence) or isinstance(rv_raw, (str, bytes)):
            raise DegradationModeFailure("type_error", "receipt.recorded_variance_sources must be a list or null")
        seen_vs_id: set[str] = set()
        for idx, vs in enumerate(rv_raw):
            nvs = _normalize_variance_source_raw(vs, idx, require_valid_seal=False)
            nk = _norm_key(nvs["source_id"])
            if nk in seen_vs_id:
                raise DegradationModeFailure("duplicate_variance_source", f"Duplicate variance source_id: {nvs['source_id']!r}")
            seen_vs_id.add(nk)
            rec_vars.append(nvs)
        rec_vars.sort(key=lambda x: (x["kind"], x["source_id"]))
    decl = _normalize_declaration_raw(raw["degradation_declaration"], require_valid_seal=False) if raw.get("degradation_declaration") is not None else None
    rec_at = raw.get("recorded_at_utc")
    if rec_at is not None:
        parse_iso_utc(rec_at, "receipt.recorded_at_utc")
    dig = _check_digest(raw["artifact_digest"], "receipt.artifact_digest") if raw.get("artifact_digest") is not None else None
    out = {
        "schema": RECEIPT_SCHEMA,
        "run_id": rid,
        "surface": surf,
        "fleet_id": flt,
        "capability_id": cap,
        "mode_label": mlbl,
        "declared_label": dlbl,
        "declared_scope": dscope,
        "observed_shape": obs_shape,
        "observed_variance_kinds": obs_var,
        "recorded_variance_sources": rec_vars,
        "degradation_declaration": decl,
        "recorded_at_utc": rec_at,
        "artifact_digest": dig,
        "receipt_seal": seal,
    }
    return out, seal_ok


def _compute_reduced_dimensions(
    contract_min: Mapping[str, Any],
    observed: Mapping[str, Any],
) -> tuple[list[str], list[str]]:
    """Return ``(reduced_dimensions, missing_observed_dimensions)`` by strict shape comparison."""
    reduced: list[str] = []
    missing_obs: list[str] = []
    for dim in ALL_REDUCTION_DIMENSIONS:
        cval = contract_min.get(dim)
        if cval is None:
            continue
        oval = observed.get(dim)
        if oval is None:
            missing_obs.append(dim)
            continue
        if dim == "verification_tier":
            if VERIFICATION_TIER_RANK[oval] < VERIFICATION_TIER_RANK[cval]:
                reduced.append(dim)
        elif oval < cval:
            reduced.append(dim)
    return sorted(reduced), sorted(missing_obs)


def _derive_declaration_status(
    *,
    run_id: str | None,
    recorded_at_utc: str | None,
    decl: Mapping[str, Any] | None,
    reduced_dims: Sequence[str],
    mode_label: str | None,
) -> tuple[str, list[str], list[str], bool]:
    """Derive ``(status, reasons, uncovered_reductions, is_declared_valid)``."""
    reasons: list[str] = []
    mode_claims_degraded = mode_label in DEGRADED_MODES
    needs_decl = bool(reduced_dims) or mode_claims_degraded

    if decl is None:
        if needs_decl:
            reasons.append("missing_degradation_declaration")
            return "missing", reasons, list(reduced_dims), False
        return "not_applicable", [], [], False

    if decl.get("declaration_seal") is None:
        reasons.append("declaration_unsealed")
    if decl.get("run_id") is not None and run_id is not None and decl["run_id"] != run_id:
        raise DegradationModeFailure("cross_run_replay", f"declaration.run_id {decl['run_id']!r} != receipt.run_id {run_id!r}")
    if not decl.get("mode_name"):
        reasons.append("declaration_missing_mode_name")
    elif decl["mode_name"] not in DEGRADED_MODES:
        reasons.append("declaration_invalid_mode_name")
    if not decl.get("what_reduced"):
        reasons.append("declaration_missing_what_reduced")
    if not decl.get("selector") or not decl.get("selector_kind"):
        reasons.append("declaration_missing_selector_claim")
    qc = decl.get("expected_quality_cost") or {}
    if qc.get("status") == "none_claimed":
        reasons.append("declaration_claims_zero_quality_cost")
    elif qc.get("status") == "interval" and qc.get("unit") == "fraction" and isinstance(qc.get("upper"), (int, float)) and qc["upper"] < 1e-4:
        reasons.append("declaration_claims_zero_quality_cost")
    decl_ts = decl.get("declared_at_utc")
    if decl_ts is None:
        reasons.append("declaration_missing_timestamp")
    elif recorded_at_utc is not None:
        ddt = parse_iso_utc(decl_ts, "degradation_declaration.declared_at_utc")
        rdt = parse_iso_utc(recorded_at_utc, "receipt.recorded_at_utc")
        if ddt > rdt:
            reasons.append("declaration_post_hoc")

    declared_red = set(decl.get("what_reduced") or [])
    uncovered = sorted(set(reduced_dims) - declared_red)
    if uncovered:
        reasons.append("declaration_does_not_cover_reduced_dimensions")

    if reasons:
        if "declaration_post_hoc" in reasons:
            return "invalid_post_hoc", sorted(set(reasons)), uncovered, False
        if "declaration_claims_zero_quality_cost" in reasons:
            return "invalid_zero_quality_cost", sorted(set(reasons)), uncovered, False
        if "declaration_invalid_mode_name" in reasons:
            return "invalid_mode_name", sorted(set(reasons)), uncovered, False
        if "declaration_missing_what_reduced" in reasons:
            return "invalid_missing_what_reduced", sorted(set(reasons)), uncovered, False
        if uncovered:
            return "invalid_incomplete_coverage", sorted(set(reasons)), uncovered, False
        return "invalid_incomplete", sorted(set(reasons)), uncovered, False

    return "valid_declared", [], [], True


def _derive_variance_state(
    *,
    obs_var: Sequence[str] | None,
    rec_vars: Sequence[Mapping[str, Any]],
    recorded_at_utc: str | None = None,
    as_of_utc: str | None = None,
) -> tuple[str, list[str], list[str], bool, bool, list[str]]:
    """Return ``(variance_status, recorded_kinds, unrecorded_kinds, disclosed, unrecorded_present, var_issues)``."""
    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    rec_dt = parse_iso_utc(recorded_at_utc, "receipt.recorded_at_utc") if recorded_at_utc is not None else None

    valid_rec_kinds_set: set[str] = set()
    invalid_rec_kinds_set: set[str] = set()
    var_issues: list[str] = []

    for v in rec_vars:
        kind = v["kind"]
        if v.get("variance_seal") is None:
            invalid_rec_kinds_set.add(kind)
            var_issues.append(f"variance_unsealed_{kind}")
            continue
        dts = v.get("disclosed_at_utc")
        if dts is None:
            invalid_rec_kinds_set.add(kind)
            var_issues.append(f"variance_missing_timestamp_{kind}")
            continue
        ddt = parse_iso_utc(dts, f"variance_source.{v.get('source_id')}.disclosed_at_utc")
        if as_of_dt is not None and (ddt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
            raise DegradationModeFailure(
                "future_timestamp",
                f"variance_source {v.get('source_id')!r} disclosed_at_utc {dts!r} exceeds as_of_utc {as_of_utc!r}",
            )
        if rec_dt is not None and ddt > rec_dt:
            invalid_rec_kinds_set.add(kind)
            var_issues.append("variance_disclosed_after_receipt")
            continue
        valid_rec_kinds_set.add(kind)

    valid_rec_kinds = sorted(valid_rec_kinds_set)
    invalid_rec_kinds = sorted(invalid_rec_kinds_set)
    var_issues = sorted(set(var_issues))

    if obs_var is None:
        if invalid_rec_kinds:
            return "unsealed_or_post_hoc_variance_record", valid_rec_kinds, invalid_rec_kinds, bool(valid_rec_kinds), True, var_issues
        return "unknown", valid_rec_kinds, [], bool(valid_rec_kinds), False, var_issues

    obs_set = set(obs_var)
    unrecorded = sorted((obs_set - valid_rec_kinds_set) | invalid_rec_kinds_set)
    if unrecorded:
        return "unrecorded_variance_present", valid_rec_kinds, unrecorded, bool(valid_rec_kinds), True, var_issues
    if valid_rec_kinds:
        return "disclosed_nondeterministic", valid_rec_kinds, [], True, False, var_issues
    return "none_observed_declared", [], [], False, False, var_issues


def _contract_floor_and_missing_issues(
    contract_min: Mapping[str, Any],
    eff_policy: Mapping[str, Any],
) -> tuple[list[str], list[str], list[str]]:
    """Check policy minimums and missing optional dimensions on ``contract.min_shape``."""
    floor_issues: list[str] = []
    missing_core: list[str] = []
    missing_optional: list[str] = []
    for dim in CORE_SHAPE_DIMENSIONS:
        if contract_min.get(dim) is None:
            missing_core.append(dim)
    for dim in OPTIONAL_SHAPE_DIMENSIONS:
        if contract_min.get(dim) is None:
            missing_optional.append(dim)
    lc = contract_min.get("loop_count")
    if lc is not None and lc < eff_policy["min_contract_loop_count"]:
        floor_issues.append("contract_below_policy_floor_loop_count")
    ct = contract_min.get("context_tokens")
    if ct is not None and ct < eff_policy["min_contract_context_tokens"]:
        floor_issues.append("contract_below_policy_floor_context_tokens")
    vt = contract_min.get("verification_tier")
    if vt == "none":
        floor_issues.append("contract_verification_tier_none")
    return sorted(set(floor_issues)), sorted(missing_core), sorted(missing_optional)


def _derive_extra_reasons_and_contradictions(
    *,
    receipt_present: bool,
    rec_seal_ok: bool,
    contract_present: bool,
    ct_seal_ok: bool,
    missing_contract_core: Sequence[str],
    missing_contract_optional: Sequence[str],
    contract_floor_issues: Sequence[str],
    missing_receipt_cap: bool,
    as_of_present: bool,
    run_id_present: bool,
    surface_present: bool,
    recorded_at_present: bool,
    mode_label: str | None,
    declared_label: str | None,
    declared_scope: str | None,
    derived_is_degraded: bool,
    derived_verdict: str,
    derived_repro_eligible: bool,
    decl_reasons: Sequence[str],
    var_issues: Sequence[str],
    unrec_var_present: bool,
) -> tuple[list[str], list[str]]:
    extra_reasons: list[str] = []
    if not receipt_present:
        extra_reasons.append("missing_receipt")
    elif not rec_seal_ok:
        extra_reasons.append("unsealed_receipt")
    if not contract_present:
        extra_reasons.append("missing_contract")
    elif not ct_seal_ok:
        extra_reasons.append("unsealed_contract")
    if missing_contract_core:
        extra_reasons.extend(f"missing_contract_shape_{d}" for d in missing_contract_core)
    if missing_contract_optional:
        extra_reasons.extend(f"missing_contract_optional_{d}" for d in missing_contract_optional)
    if contract_floor_issues:
        extra_reasons.extend(contract_floor_issues)
    if missing_receipt_cap:
        extra_reasons.append("missing_receipt_capability_id")
    if not as_of_present:
        extra_reasons.append("missing_as_of_utc")
    if not run_id_present and receipt_present:
        extra_reasons.append("missing_run_id")
    if not surface_present and receipt_present:
        extra_reasons.append("missing_surface")
    if not recorded_at_present and receipt_present:
        extra_reasons.append("missing_recorded_at_utc")
    if var_issues:
        extra_reasons.extend(var_issues)

    contradictions: list[str] = []
    if mode_label is not None and mode_label in NON_DEGRADED_MODES and derived_is_degraded:
        contradictions.append(f"mode_label_{mode_label}_contradicts_reduced_shape")
    if declared_label is not None and declared_label.lower() in FAVOURABLE_LABELS:
        if derived_verdict != "full_clean":
            contradictions.append(f"favourable_label_{declared_label.lower()}_contradicts_{derived_verdict}")
        elif not derived_repro_eligible and declared_label.lower() in ("deterministic", "reproducible"):
            contradictions.append(f"favourable_label_{declared_label.lower()}_contradicts_disclosed_variance")
    if "declaration_claims_zero_quality_cost" in decl_reasons:
        contradictions.append("declaration_claims_zero_quality_cost_for_degradation")
    if "declaration_post_hoc" in decl_reasons:
        contradictions.append("post_hoc_declaration_added_after_receipt")
    if "variance_disclosed_after_receipt" in var_issues:
        contradictions.append("post_hoc_variance_disclosure_after_receipt")
    if contract_floor_issues:
        contradictions.append("weak_contract_below_policy_floor")
    if unrec_var_present:
        contradictions.append("unrecorded_variance_contradicts_reproducibility")
    if is_fleet_whole_scope(declared_scope):
        contradictions.append("subset_presented_as_fleet_whole")
    return sorted(set(extra_reasons)), sorted(set(contradictions))


def _derive_core_decision(
    *,
    complete_inputs: bool,
    is_stale: bool,
    reduced_dims: Sequence[str],
    missing_obs_dims: Sequence[str],
    mode_label: str | None,
    decl_present: bool,
    decl_status: str,
    decl_valid: bool,
    decl_mode: str | None,
    decl_reasons: Sequence[str],
    contract_allowance: Mapping[str, Any] | None,
    var_status: str,
    unrecorded_var_present: bool,
    unrecorded_var_kinds: Sequence[str],
    allow_var_for_repro: bool,
) -> dict[str, Any]:
    """Pure deterministic verdict derivation used by both evaluator and verifier."""
    reasons: list[str] = []
    if not complete_inputs:
        return {
            "verdict": "incomplete",
            "is_degraded": bool(reduced_dims) or mode_label in DEGRADED_MODES,
            "degradation_declared": decl_valid,
            "degradation_undeclared": False,
            "effective_mode": decl_mode if decl_valid else (mode_label or "unknown"),
            "full_contract_satisfied": False,
            "degradation_allowance_used": False,
            "promotion_eligible": False,
            "reproducibility_eligible": False,
            "claim_blocked": True,
            "reasons": ["incomplete_inputs"],
        }

    is_degraded = bool(reduced_dims) or mode_label in DEGRADED_MODES or (decl_present and decl_mode in DEGRADED_MODES)
    if missing_obs_dims:
        reasons.extend(f"missing_observed_shape_{d}" for d in missing_obs_dims)
    if is_stale:
        reasons.append("stale_record")
    if unrecorded_var_present:
        reasons.extend(f"unrecorded_variance_{k}" for k in unrecorded_var_kinds)
    if var_status == "unknown":
        reasons.append("variance_status_unknown")

    decl_undeclared = False
    if is_degraded:
        if not decl_valid:
            decl_undeclared = True
            reasons.extend(decl_reasons)
    elif decl_present and not decl_valid:
        # Invalid/post-hoc/zero-cost declaration attached to an ostensibly full run still blocks.
        decl_undeclared = True
        reasons.extend(decl_reasons)

    # Contract allowance check for degraded runs.
    allowance_used = False
    if is_degraded and decl_valid and not missing_obs_dims and not is_stale:
        if contract_allowance is not None:
            allowed_modes = set(contract_allowance.get("allowed_modes") or [])
            allowed_reds = set(contract_allowance.get("allowed_reductions") or [])
            if decl_mode in allowed_modes and set(reduced_dims).issubset(allowed_reds):
                allowance_used = True

    if decl_valid and decl_mode:
        effective_mode = decl_mode
    elif is_degraded:
        effective_mode = "degraded_undeclared" if decl_undeclared else (mode_label or "degraded")
    else:
        effective_mode = mode_label or "unknown"

    if var_status == "none_observed_declared" and not is_stale and not missing_obs_dims and not decl_undeclared:
        repro_eligible = True
    elif var_status == "disclosed_nondeterministic" and allow_var_for_repro and not is_stale and not missing_obs_dims and not decl_undeclared:
        repro_eligible = True
    else:
        repro_eligible = False

    if is_stale:
        verdict = "stale_record"
        full_ok = False
        promo_ok = False
        claim_blocked = True
    elif missing_obs_dims:
        verdict = "incomplete"
        full_ok = False
        promo_ok = False
        claim_blocked = True
    elif decl_undeclared:
        verdict = "degraded_undeclared"
        full_ok = False
        promo_ok = False
        claim_blocked = True
    elif unrecorded_var_present:
        verdict = "reproducibility_blocked"
        full_ok = False
        promo_ok = False
        claim_blocked = True
    elif is_degraded:
        verdict = "degraded_declared"
        full_ok = False
        # Even with a contract allowance, a degraded run is NEVER promoted as full without explicit caller mode check.
        promo_ok = False
        claim_blocked = False
    elif var_status == "unknown":
        verdict = "unknown"
        full_ok = False
        promo_ok = False
        claim_blocked = True
    else:
        verdict = "full_clean"
        full_ok = True
        promo_ok = True
        claim_blocked = False

    _orig_verdict = verdict
    verdict, _rbg_fav_fs, _, _ = _rbg_guard_favourable(
        surface="degradation_mode",
        candidate_verdict=verdict,
        records={"mode_label": mode_label, "effective_mode": effective_mode, "complete_inputs": complete_inputs},
        unknown_verdict="unknown",
        polarity_unknown_verdict="unknown",
    )
    if verdict != _orig_verdict:
        full_ok = False
        promo_ok = False
        claim_blocked = True
    return {
        "verdict": verdict,
        "is_degraded": is_degraded,
        "degradation_declared": is_degraded and decl_valid,
        "degradation_undeclared": decl_undeclared,
        "effective_mode": effective_mode,
        "full_contract_satisfied": full_ok,
        "degradation_allowance_used": allowance_used,
        "promotion_eligible": promo_ok,
        "reproducibility_eligible": repro_eligible,
        "claim_blocked": claim_blocked,
        "reasons": sorted(set(reasons)),
    }


def evaluate_degradation_run(
    *,
    receipt: Mapping[str, Any] | None = None,
    contract: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    capability_id: str | None = None,
) -> dict[str, Any]:
    """Evaluate one run receipt against its contract shape for declared/undeclared degradation and variance."""
    eff_policy = validate_policy(policy)
    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    norm_receipt: dict[str, Any] | None = None
    rec_seal_ok = False
    if receipt is not None:
        norm_receipt, rec_seal_ok = _normalize_receipt_raw(receipt)

    norm_contract: dict[str, Any] | None = None
    ct_seal_ok = False
    if contract is not None:
        norm_contract, ct_seal_ok = _normalize_contract_raw(contract)

    # Anti-replay cross-binding checks.
    eff_fleet = fleet_id if fleet_id is not None else (norm_receipt["fleet_id"] if norm_receipt else None)
    if eff_fleet is not None:
        eff_fleet = _check_clean_id(eff_fleet, "fleet_id")
    eff_cap = capability_id if capability_id is not None else (norm_receipt["capability_id"] if norm_receipt else None)
    if eff_cap is not None:
        eff_cap = _check_clean_id(eff_cap, "capability_id")

    if surface is not None:
        exp_surface = _check_clean_id(surface, "surface")
        if norm_receipt is not None and norm_receipt["surface"] is not None and norm_receipt["surface"] != exp_surface:
            raise DegradationModeFailure("cross_surface_replay", f"receipt.surface {norm_receipt['surface']!r} != {exp_surface!r}")
    if norm_receipt is not None and norm_receipt["fleet_id"] is not None and fleet_id is not None and norm_receipt["fleet_id"] != fleet_id:
        raise DegradationModeFailure("cross_fleet_replay", f"receipt.fleet_id {norm_receipt['fleet_id']!r} != {fleet_id!r}")
    if norm_receipt is not None and norm_receipt["capability_id"] is not None and capability_id is not None and norm_receipt["capability_id"] != capability_id:
        raise DegradationModeFailure("cross_capability_replay", f"receipt.capability_id {norm_receipt['capability_id']!r} != {capability_id!r}")
    if norm_contract is not None and norm_contract["capability_id"] is not None and eff_cap is not None and norm_contract["capability_id"] != eff_cap:
        raise DegradationModeFailure("cross_capability_replay", f"contract.capability_id {norm_contract['capability_id']!r} != {eff_cap!r}")

    run_id = norm_receipt["run_id"] if norm_receipt else None
    surface = norm_receipt["surface"] if norm_receipt else None
    recorded_at_utc = norm_receipt["recorded_at_utc"] if norm_receipt else None
    mode_label = norm_receipt["mode_label"] if norm_receipt else None
    declared_label = norm_receipt["declared_label"] if norm_receipt else None
    declared_scope = norm_receipt["declared_scope"] if norm_receipt else None
    obs_shape = norm_receipt["observed_shape"] if norm_receipt else {d: None for d in ALL_REDUCTION_DIMENSIONS}
    contract_min = norm_contract["min_shape"] if norm_contract else {d: None for d in ALL_REDUCTION_DIMENSIONS}
    decl = norm_receipt["degradation_declaration"] if norm_receipt else None
    obs_var = norm_receipt["observed_variance_kinds"] if norm_receipt else None
    rec_vars = norm_receipt["recorded_variance_sources"] if norm_receipt else []

    age_seconds: int | None = None
    is_stale = False
    if as_of_dt is not None and recorded_at_utc is not None:
        rdt = parse_iso_utc(recorded_at_utc, "receipt.recorded_at_utc")
        age_f = (as_of_dt - rdt).total_seconds()
        if age_f < -MAX_FUTURE_SKEW_SECONDS:
            raise DegradationModeFailure(
                "future_timestamp",
                f"receipt.recorded_at_utc {recorded_at_utc!r} exceeds as_of_utc {as_of_utc!r}",
            )
        age_seconds = int(age_f)
        is_stale = age_f > eff_policy["max_record_age_seconds"]

    reduced_dims, missing_obs_dims = _compute_reduced_dimensions(contract_min, obs_shape)
    contract_floor_issues, missing_contract_core, missing_contract_optional = _contract_floor_and_missing_issues(contract_min, eff_policy)
    missing_receipt_cap = (
        norm_contract is not None
        and norm_contract.get("capability_id") is not None
        and (norm_receipt is None or norm_receipt.get("capability_id") is None)
    )

    decl_status, decl_reasons, uncovered_reds, decl_valid = _derive_declaration_status(
        run_id=run_id,
        recorded_at_utc=recorded_at_utc,
        decl=decl,
        reduced_dims=reduced_dims,
        mode_label=mode_label,
    )
    var_status, rec_var_kinds, unrec_var_kinds, var_disclosed, unrec_var_present, var_issues = _derive_variance_state(
        obs_var=obs_var,
        rec_vars=rec_vars,
        recorded_at_utc=recorded_at_utc,
        as_of_utc=as_of_utc,
    )

    complete_inputs = (
        norm_receipt is not None
        and norm_contract is not None
        and rec_seal_ok
        and ct_seal_ok
        and run_id is not None
        and surface is not None
        and recorded_at_utc is not None
        and as_of_dt is not None
        and not missing_contract_core
        and not missing_contract_optional
        and not contract_floor_issues
        and not missing_receipt_cap
    )

    derived = _derive_core_decision(
        complete_inputs=complete_inputs,
        is_stale=is_stale,
        reduced_dims=reduced_dims,
        missing_obs_dims=missing_obs_dims,
        mode_label=mode_label,
        decl_present=decl is not None,
        decl_status=decl_status,
        decl_valid=decl_valid,
        decl_mode=decl.get("mode_name") if decl else None,
        decl_reasons=decl_reasons,
        contract_allowance=norm_contract["allow_degraded_modes"] if norm_contract else None,
        var_status=var_status,
        unrecorded_var_present=unrec_var_present,
        unrecorded_var_kinds=unrec_var_kinds,
        allow_var_for_repro=norm_contract["allow_variance_for_reproducibility"] if norm_contract else False,
    )

    extra_reasons, contradictions = _derive_extra_reasons_and_contradictions(
        receipt_present=norm_receipt is not None,
        rec_seal_ok=rec_seal_ok,
        contract_present=norm_contract is not None,
        ct_seal_ok=ct_seal_ok,
        missing_contract_core=missing_contract_core,
        missing_contract_optional=missing_contract_optional,
        contract_floor_issues=contract_floor_issues,
        missing_receipt_cap=missing_receipt_cap,
        as_of_present=as_of_dt is not None,
        run_id_present=run_id is not None,
        surface_present=surface is not None,
        recorded_at_present=recorded_at_utc is not None,
        mode_label=mode_label,
        declared_label=declared_label,
        declared_scope=declared_scope,
        derived_is_degraded=derived["is_degraded"],
        derived_verdict=derived["verdict"],
        derived_repro_eligible=derived["reproducibility_eligible"],
        decl_reasons=decl_reasons,
        var_issues=var_issues,
        unrec_var_present=unrec_var_present,
    )

    quality_cost = (
        dict(decl["expected_quality_cost"])
        if decl is not None
        else {"status": "unknown", "lower": None, "upper": None, "metric": None, "unit": None}
    )
    selector_claim = (
        {
            "selector": decl.get("selector"),
            "selector_kind": decl.get("selector_kind"),
            "is_claim_not_attestation": True,
        }
        if decl is not None
        else None
    )

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": run_id or "unnamed-run",
        "surface": surface or "unknown",
        "fleet_id": eff_fleet or "unknown",
        "capability_id": eff_cap,
        "as_of_utc": as_of_utc,
        "recorded_at_utc": recorded_at_utc,
        "age_seconds": age_seconds,
        "policy": eff_policy,
        "verdict": derived["verdict"],
        "is_degraded": derived["is_degraded"],
        "degradation_declared": derived["degradation_declared"],
        "degradation_undeclared": derived["degradation_undeclared"],
        "declaration_status": decl_status,
        "mode_label": mode_label or "unknown",
        "effective_mode": derived["effective_mode"],
        "reduced_dimensions": reduced_dims,
        "uncovered_reductions": uncovered_reds,
        "quality_cost": quality_cost,
        "selector_claim": selector_claim,
        "selector_is_claim_not_attestation": True,
        "variance_status": var_status,
        "variance_disclosed": var_disclosed,
        "observed_variance_kinds": list(obs_var) if obs_var is not None else None,
        "recorded_variance_kinds": rec_var_kinds,
        "unrecorded_variance_kinds": unrec_var_kinds,
        "unrecorded_variance_present": unrec_var_present,
        "reproducibility_eligible": derived["reproducibility_eligible"],
        "full_contract_satisfied": derived["full_contract_satisfied"],
        "degradation_allowance_used": derived["degradation_allowance_used"],
        "promotion_eligible": derived["promotion_eligible"],
        "claim_blocked": derived["claim_blocked"],
        "reasons": sorted(set(derived["reasons"] + extra_reasons)),
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": bool(contradictions),
        "declared_label": declared_label,
        "declared_scope": declared_scope,
        "fleet_wide_verified": False,
        "contract_shape": norm_contract,
        "observed_shape": obs_shape,
        "declaration": decl,
        "variance_sources": rec_vars,
        "receipt_seal": norm_receipt["receipt_seal"] if norm_receipt else None,
        "contract_seal": norm_contract["contract_seal"] if norm_contract else None,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(DEGRADATION_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def evaluate_degradation_batch(
    *,
    entries: Sequence[Mapping[str, Any]],
    as_of_utc: str,
    policy: Mapping[str, Any] | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate a batch of ``(receipt, contract)`` entries with duplicate-receipt conflict detection."""
    if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
        raise DegradationModeFailure("type_error", "entries must be a list")
    if len(entries) > MAX_BATCH_RECEIPTS:
        raise DegradationModeFailure("out_of_bounds", f"entries exceeds MAX_BATCH_RECEIPTS={MAX_BATCH_RECEIPTS}")
    eff_policy = validate_policy(policy)
    parse_iso_utc(as_of_utc, "as_of_utc")

    evals: list[dict[str, Any]] = []
    by_norm_run_id: dict[str, list[int]] = {}
    for idx, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            raise DegradationModeFailure("type_error", f"entries[{idx}] must be an object")
        uk = sorted(set(entry.keys()) - {"receipt", "contract", "fleet_id", "capability_id"})
        if uk:
            raise DegradationModeFailure("unknown_key", f"Unknown key(s) in entries[{idx}]: {uk}")
        ev = evaluate_degradation_run(
            receipt=entry.get("receipt"),
            contract=entry.get("contract"),
            as_of_utc=as_of_utc,
            policy=eff_policy,
            fleet_id=entry.get("fleet_id"),
            capability_id=entry.get("capability_id"),
        )
        evals.append(ev)
        nk = _norm_key(ev["run_id"])
        by_norm_run_id.setdefault(nk, []).append(idx)

    conflicts: list[str] = []
    for nk, idxs in sorted(by_norm_run_id.items()):
        if len(idxs) > 1:
            sigs = {
                (
                    evals[i]["is_degraded"],
                    evals[i]["verdict"],
                    canonical_json(evals[i]["observed_shape"]),
                    evals[i]["receipt_seal"],
                )
                for i in idxs
            }
            if len(sigs) > 1:
                conflicts.append(f"conflict_duplicate_receipt:{nk}")
                for i in idxs:
                    ev = evals[i]
                    ev["verdict"] = "conflict_duplicate_receipt"
                    ev["full_contract_satisfied"] = False
                    ev["promotion_eligible"] = False
                    ev["reproducibility_eligible"] = False
                    ev["claim_blocked"] = True
                    ev["reasons"] = sorted(set(ev["reasons"] + ["duplicate_receipt_conflict"]))
                    ev["contradictions"] = sorted(set(ev["contradictions"] + ["duplicate_receipts_conflicting_degradation_state"]))
                    ev["label_contradicts_shape"] = True
                    ev["evaluation_seal"] = compute_evaluation_seal(ev)
            else:
                conflicts.append(f"duplicate_identical_receipt:{nk}")

    # Count verdicts strictly per distinct run_id (never double-counting identical duplicates).
    distinct_evals = [evals[idxs[0]] for _, idxs in sorted(by_norm_run_id.items())]
    counts = {v: sum(1 for e in distinct_evals if e["verdict"] == v) for v in VERDICTS}
    raw_counts = {v: sum(1 for e in evals if e["verdict"] == v) for v in VERDICTS}
    dup_count = len(evals) - len(distinct_evals)
    contradictions: list[str] = list(conflicts)
    dscope = _check_text_opt(declared_scope, "declared_scope", max_len=128)
    if is_fleet_whole_scope(dscope):
        contradictions.append("subset_presented_as_fleet_whole")

    out: dict[str, Any] = {
        "schema": BATCH_EVALUATION_SCHEMA,
        "as_of_utc": as_of_utc,
        "total_receipts": len(evals),
        "distinct_run_count": len(by_norm_run_id),
        "duplicate_receipt_count": dup_count,
        "verdict_counts": counts,
        "raw_verdict_counts": raw_counts,
        "conflicts": sorted(set(conflicts)),
        "contradictions": sorted(set(contradictions)),
        "declared_scope": dscope,
        "fleet_wide_verified": False,
        "evaluations": evals,
        "absence_claimable": False,
    }
    return out


def _verify_evaluation_internal_consistency(report: Mapping[str, Any]) -> None:
    """Verify seal, strict types, and re-derive degradation/variance/verdict from embedded records."""
    if not isinstance(report, Mapping):
        raise DegradationModeFailure("type_error", "report must be a mapping")
    unknown_keys = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown_keys:
        raise DegradationModeFailure("unknown_key", f"Unknown key(s) in evaluation report: {unknown_keys}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise DegradationModeFailure("missing_report_fields", f"Evaluation report missing required field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise DegradationModeFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")
    if report["absence_claimable"] is not False:
        raise DegradationModeFailure("absence_claim_violation", "report.absence_claimable must be strictly false")
    if report["seals_are_unkeyed_tamper_evidence"] is not True:
        raise DegradationModeFailure("seal_declaration_violation", "seals_are_unkeyed_tamper_evidence must be strictly true")
    if report["records_are_claims_not_attestation"] is not True:
        raise DegradationModeFailure("claim_declaration_violation", "records_are_claims_not_attestation must be strictly true")
    if report["selector_is_claim_not_attestation"] is not True:
        raise DegradationModeFailure("claim_declaration_violation", "selector_is_claim_not_attestation must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise DegradationModeFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise DegradationModeFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    eff_policy = validate_policy(report["policy"])
    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise DegradationModeFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")

    for bfield in (
        "is_degraded",
        "degradation_declared",
        "degradation_undeclared",
        "variance_disclosed",
        "unrecorded_variance_present",
        "reproducibility_eligible",
        "full_contract_satisfied",
        "degradation_allowance_used",
        "promotion_eligible",
        "claim_blocked",
        "label_contradicts_shape",
        "fleet_wide_verified",
    ):
        if not isinstance(report[bfield], bool):
            raise DegradationModeFailure("type_error", f"report.{bfield} must be a strict bool")

    if report["fleet_wide_verified"] is not False:
        raise DegradationModeFailure("rederivation_mismatch", "fleet_wide_verified must be false")

    as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc") if report["as_of_utc"] is not None else None
    rec_at = report["recorded_at_utc"]
    is_stale = False
    if as_of_dt is not None and rec_at is not None:
        rdt = parse_iso_utc(rec_at, "report.recorded_at_utc")
        age_f = (as_of_dt - rdt).total_seconds()
        if age_f < -MAX_FUTURE_SKEW_SECONDS:
            raise DegradationModeFailure("future_timestamp", "report.recorded_at_utc exceeds as_of_utc")
        if not _is_strict_int(report["age_seconds"]) or report["age_seconds"] != int(age_f):
            raise DegradationModeFailure("rederivation_mismatch", "report.age_seconds mismatch")
        is_stale = age_f > eff_policy["max_record_age_seconds"]

    obs_shape = _validate_shape(report["observed_shape"], "report.observed_shape", allow_none_fields=True)
    contract_raw = report["contract_shape"]
    norm_contract: dict[str, Any] | None = None
    ct_seal_ok = False
    if contract_raw is not None:
        norm_contract, ct_seal_ok = _normalize_contract_raw(contract_raw)
    contract_min = norm_contract["min_shape"] if norm_contract else {d: None for d in ALL_REDUCTION_DIMENSIONS}

    decl_raw = report["declaration"]
    norm_decl = _normalize_declaration_raw(decl_raw, require_valid_seal=False) if decl_raw is not None else None
    vs_raw = report["variance_sources"]
    if not isinstance(vs_raw, list):
        raise DegradationModeFailure("type_error", "report.variance_sources must be a list")
    norm_vars = [_normalize_variance_source_raw(v, i, require_valid_seal=False) for i, v in enumerate(vs_raw)]

    obs_var = report["observed_variance_kinds"]
    if obs_var is not None:
        if not isinstance(obs_var, list) or not all(isinstance(k, str) and k in VARIANCE_KINDS for k in obs_var):
            raise DegradationModeFailure("type_error", "report.observed_variance_kinds invalid")

    reduced_dims, missing_obs_dims = _compute_reduced_dimensions(contract_min, obs_shape)
    if list(report["reduced_dimensions"]) != reduced_dims:
        raise DegradationModeFailure("rederivation_mismatch", "reduced_dimensions disagrees with contract/observed shapes")

    mlbl = report["mode_label"]
    decl_status, decl_reasons, uncovered_reds, decl_valid = _derive_declaration_status(
        run_id=report["run_id"] if report["run_id"] != "unnamed-run" else None,
        recorded_at_utc=rec_at,
        decl=norm_decl,
        reduced_dims=reduced_dims,
        mode_label=mlbl if mlbl != "unknown" else None,
    )
    if report["declaration_status"] != decl_status or list(report["uncovered_reductions"]) != uncovered_reds:
        raise DegradationModeFailure("rederivation_mismatch", "declaration_status or uncovered_reductions mismatch")

    var_status, rec_var_kinds, unrec_var_kinds, var_disclosed, unrec_var_present, var_issues = _derive_variance_state(
        obs_var=obs_var,
        rec_vars=norm_vars,
        recorded_at_utc=rec_at,
        as_of_utc=report["as_of_utc"],
    )
    if (
        report["variance_status"] != var_status
        or list(report["recorded_variance_kinds"]) != rec_var_kinds
        or list(report["unrecorded_variance_kinds"]) != unrec_var_kinds
        or report["variance_disclosed"] is not var_disclosed
        or report["unrecorded_variance_present"] is not unrec_var_present
    ):
        raise DegradationModeFailure("rederivation_mismatch", "variance state disagrees with recorded/observed variance sources")

    exp_qc = (
        dict(norm_decl["expected_quality_cost"])
        if norm_decl is not None
        else {"status": "unknown", "lower": None, "upper": None, "metric": None, "unit": None}
    )
    if dict(report["quality_cost"]) != exp_qc:
        raise DegradationModeFailure("rederivation_mismatch", "quality_cost disagrees with declaration")

    exp_sel_claim = (
        {
            "selector": norm_decl.get("selector"),
            "selector_kind": norm_decl.get("selector_kind"),
            "is_claim_not_attestation": True,
        }
        if norm_decl is not None
        else None
    )
    if report["selector_claim"] != exp_sel_claim:
        raise DegradationModeFailure("rederivation_mismatch", "selector_claim disagrees with embedded declaration")

    contract_floor_issues, missing_contract_core, missing_contract_optional = _contract_floor_and_missing_issues(contract_min, eff_policy)
    missing_receipt_cap = (
        norm_contract is not None
        and norm_contract.get("capability_id") is not None
        and report["capability_id"] is None
    )
    rec_seal_ok = isinstance(report["receipt_seal"], str) and bool(_RECEIPT_SEAL_RX.match(report["receipt_seal"]))
    if verdict != "conflict_duplicate_receipt":
        complete_inputs = (
            rec_seal_ok
            and norm_contract is not None
            and ct_seal_ok
            and report["run_id"] != "unnamed-run"
            and report["surface"] != "unknown"
            and rec_at is not None
            and as_of_dt is not None
            and not missing_contract_core
            and not missing_contract_optional
            and not contract_floor_issues
            and not missing_receipt_cap
        )
        derived = _derive_core_decision(
            complete_inputs=complete_inputs,
            is_stale=is_stale,
            reduced_dims=reduced_dims,
            missing_obs_dims=missing_obs_dims,
            mode_label=mlbl if mlbl != "unknown" else None,
            decl_present=norm_decl is not None,
            decl_status=decl_status,
            decl_valid=decl_valid,
            decl_mode=norm_decl.get("mode_name") if norm_decl else None,
            decl_reasons=decl_reasons,
            contract_allowance=norm_contract["allow_degraded_modes"] if norm_contract else None,
            var_status=var_status,
            unrecorded_var_present=unrec_var_present,
            unrecorded_var_kinds=unrec_var_kinds,
            allow_var_for_repro=norm_contract["allow_variance_for_reproducibility"] if norm_contract else False,
        )
        for k in (
            "verdict",
            "is_degraded",
            "degradation_declared",
            "degradation_undeclared",
            "effective_mode",
            "full_contract_satisfied",
            "degradation_allowance_used",
            "promotion_eligible",
            "reproducibility_eligible",
            "claim_blocked",
        ):
            if report[k] != derived[k]:
                raise DegradationModeFailure("rederivation_mismatch", f"{k}: supplied {report[k]!r} != derived {derived[k]!r}")
        exp_extra_reasons, exp_contradictions = _derive_extra_reasons_and_contradictions(
            receipt_present=rec_seal_ok,
            rec_seal_ok=rec_seal_ok,
            contract_present=norm_contract is not None,
            ct_seal_ok=ct_seal_ok,
            missing_contract_core=missing_contract_core,
            missing_contract_optional=missing_contract_optional,
            contract_floor_issues=contract_floor_issues,
            missing_receipt_cap=missing_receipt_cap,
            as_of_present=as_of_dt is not None,
            run_id_present=report["run_id"] != "unnamed-run",
            surface_present=report["surface"] != "unknown",
            recorded_at_present=rec_at is not None,
            mode_label=mlbl if mlbl != "unknown" else None,
            declared_label=report["declared_label"],
            declared_scope=report["declared_scope"],
            derived_is_degraded=derived["is_degraded"],
            derived_verdict=derived["verdict"],
            derived_repro_eligible=derived["reproducibility_eligible"],
            decl_reasons=decl_reasons,
            var_issues=var_issues,
            unrec_var_present=unrec_var_present,
        )
        exp_reasons = sorted(set(derived["reasons"] + exp_extra_reasons))
        if sorted(set(report["reasons"])) != exp_reasons:
            raise DegradationModeFailure("rederivation_mismatch", "reasons disagree with re-derived issues")
        if sorted(set(report["contradictions"])) != exp_contradictions:
            raise DegradationModeFailure("rederivation_mismatch", "contradictions disagree with re-derived contradictions")
        if report["label_contradicts_shape"] is not bool(exp_contradictions):
            raise DegradationModeFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")
    elif report["full_contract_satisfied"] or report["promotion_eligible"] or not report["claim_blocked"]:
        raise DegradationModeFailure("rederivation_mismatch", "conflict_duplicate_receipt cannot satisfy contract or promotion")


def verify_degradation_evaluation(
    report: Mapping[str, Any],
    *,
    receipt: Mapping[str, Any] | None = None,
    contract: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    capability_id: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source internal cross-checks, replay bindings, and full source re-derivation."""
    _verify_evaluation_internal_consistency(report)
    source_supplied = receipt is not None or contract is not None

    if not source_supplied:
        for field, expected in (
            ("surface", surface),
            ("fleet_id", fleet_id),
            ("capability_id", capability_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise DegradationModeFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": "unknown",
            "reported_verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "source_records_not_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    rederived = evaluate_degradation_run(
        receipt=receipt,
        contract=contract,
        as_of_utc=as_of_utc,
        policy=policy,
        surface=surface,
        fleet_id=fleet_id,
        capability_id=capability_id,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise DegradationModeFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed evaluation disagrees with re-derived degradation/variance verdicts from source records",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def gate_promotion(
    report: Mapping[str, Any] | None,
    *,
    require_full_contract: bool = True,
) -> dict[str, Any]:
    """Fail-closed promotion gate ensuring degraded or blocked runs cannot pass as full."""
    if report is None:
        raise DegradationModeFailure("missing_evaluation", "Promotion refused: degradation evaluation report is required")
    _verify_evaluation_internal_consistency(report)
    req_full = _require_strict_bool(require_full_contract, "require_full_contract")
    if req_full is True:
        allowed = (
            report["verdict"] == "full_clean"
            and report["full_contract_satisfied"] is True
            and report["promotion_eligible"] is True
            and report["is_degraded"] is False
            and report["claim_blocked"] is False
        )
        reason = "full_clean_verified" if allowed else f"blocked_by_{report['verdict']}"
    else:
        allowed = (
            report["verdict"] in ("full_clean", "degraded_declared")
            and report["claim_blocked"] is False
            and (report["verdict"] == "full_clean" or report["degradation_allowance_used"] is True)
        )
        reason = "allowed_with_declared_allowance" if (allowed and report["is_degraded"]) else ("full_clean_verified" if allowed else f"blocked_by_{report['verdict']}")
    return {
        "promotion_allowed": allowed,
        "require_full_contract": req_full,
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "is_degraded": report["is_degraded"],
        "degradation_allowance_used": report["degradation_allowance_used"],
        "reproducibility_eligible": report["reproducibility_eligible"],
        "reason": reason,
        "evaluation_seal": report["evaluation_seal"],
        "absence_claimable": False,
    }


def export_degradation_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + internal cross-checks (and source re-derivation when supplied) before KG export."""
    _verify_evaluation_internal_consistency(report)
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise DegradationModeFailure("type_error", "verify_source must be a mapping or null")
        verify_degradation_evaluation(report, **verify_source)
        export_verification = "source_rederived"
    else:
        export_verification = "seal_and_shape_only_not_source_rederived"

    subj = str(report["evaluation_seal"])
    prov = f"degradation_mode:{report['run_id']}"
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

    _add(subj, "degradation_run_id", str(report["run_id"]))
    _add(subj, "degradation_surface", str(report["surface"]))
    _add(subj, "degradation_verdict", str(report["verdict"]))
    _add(subj, "degradation_is_degraded", str(bool(report["is_degraded"])).lower())
    _add(subj, "degradation_declared", str(bool(report["degradation_declared"])).lower())
    _add(subj, "degradation_undeclared", str(bool(report["degradation_undeclared"])).lower())
    _add(subj, "degradation_mode_label", str(report["mode_label"]))
    _add(subj, "degradation_effective_mode", str(report["effective_mode"]))
    _add(subj, "degradation_declaration_status", str(report["declaration_status"]))
    _add(subj, "degradation_quality_cost_status", str(report["quality_cost"]["status"]))
    if report["quality_cost"]["status"] == "interval":
        _add(subj, "degradation_quality_cost_lower", str(report["quality_cost"]["lower"]))
        _add(subj, "degradation_quality_cost_upper", str(report["quality_cost"]["upper"]))
    if report["selector_claim"] is not None:
        _add(subj, "degradation_selector_kind", str(report["selector_claim"]["selector_kind"]))
        _add(subj, "degradation_selector", str(report["selector_claim"]["selector"]))
        _add(subj, "degradation_selector_is_claim", "true")
    for rd in report["reduced_dimensions"]:
        _add(subj, "degradation_reduced_dimension", str(rd))
    _add(subj, "degradation_variance_status", str(report["variance_status"]))
    for vk in report["recorded_variance_kinds"]:
        _add(subj, "degradation_variance_disclosed_kind", str(vk))
    for vk in report["unrecorded_variance_kinds"]:
        _add(subj, "degradation_variance_unrecorded_kind", str(vk))
    _add(subj, "degradation_reproducibility_eligible", str(bool(report["reproducibility_eligible"])).lower())
    _add(subj, "degradation_full_contract_satisfied", str(bool(report["full_contract_satisfied"])).lower())
    _add(subj, "degradation_promotion_eligible", str(bool(report["promotion_eligible"])).lower())
    _add(subj, "degradation_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "degradation_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    for c in report["contradictions"]:
        _add(subj, "degradation_contradiction", str(c))
    _add(subj, "degradation_export_verification", export_verification)
    _add(subj, "degradation_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": subj,
        "triple_count": len(triples),
        "absence_claimable": False,
        "triples": triples,
    }


def project_to_gateway_decision(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified degradation evaluation to ``gateway_decision`` routing metadata."""
    _verify_evaluation_internal_consistency(report)
    return {
        "schema": "degradation_mode.gateway_decision_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "effective_mode": report["effective_mode"],
        "is_degraded": report["is_degraded"],
        "degradation_declared": report["degradation_declared"],
        "reduced_dimensions": list(report["reduced_dimensions"]),
        "quality_cost": dict(report["quality_cost"]),
        "selector_claim": dict(report["selector_claim"]) if report["selector_claim"] is not None else None,
        "variance_status": report["variance_status"],
        "recorded_variance_kinds": list(report["recorded_variance_kinds"]),
        "allow_non_degraded_route": bool(report["verdict"] == "full_clean" and not report["is_degraded"]),
        "claim_blocked": report["claim_blocked"],
        "absence_claimable": False,
    }


def project_to_capability_scorecard(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified degradation evaluation to ``capability_scorecard`` promotion gate."""
    _verify_evaluation_internal_consistency(report)
    return {
        "schema": "degradation_mode.capability_scorecard_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "is_degraded": report["is_degraded"],
        "degradation_declared": report["degradation_declared"],
        "full_contract_satisfied": report["full_contract_satisfied"],
        "degradation_allowance_used": report["degradation_allowance_used"],
        "promotion_eligible": report["promotion_eligible"],
        "reproducibility_eligible": report["reproducibility_eligible"],
        "variance_disclosed": report["variance_disclosed"],
        "quality_cost": dict(report["quality_cost"]),
        "absence_claimable": False,
    }


def project_to_evidence_packet(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified degradation evaluation to ``evidence_packet`` claim admissibility."""
    _verify_evaluation_internal_consistency(report)
    return {
        "schema": "degradation_mode.evidence_packet_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "claim_blocked": report["claim_blocked"],
        "can_satisfy_full_claim": bool(
            report["verdict"] == "full_clean"
            and report["full_contract_satisfied"] is True
            and report["claim_blocked"] is False
        ),
        "reproducibility_eligible": report["reproducibility_eligible"],
        "declaration_status": report["declaration_status"],
        "reduced_dimensions": list(report["reduced_dimensions"]),
        "variance_status": report["variance_status"],
        "recorded_variance_kinds": list(report["recorded_variance_kinds"]),
        "unrecorded_variance_kinds": list(report["unrecorded_variance_kinds"]),
        "contradictions": list(report["contradictions"]),
        "label_contradicts_shape": report["label_contradicts_shape"],
        "absence_claimable": False,
    }
