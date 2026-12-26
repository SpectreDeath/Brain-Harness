"""Regime-conditional defaults registry with regression attachment (Strata #4).

Concept mined from ``Niko1221/Strata`` (``strata-mining-2026-12-26.md`` #4):
- Independent pure-stdlib implementation; no code copied, no new dependencies,
  no engine adopted. All registry entries, measured cells, evidence records,
  flip requests, target regimes, and policies are parsed strictly as inert JSON
  data and are NEVER executed.
- Every adaptive/policy default carries the exact ``regime``
  (``hardware_class``, ``model_class``, ``coverage_class``) it was measured in,
  its ``measured_delta`` with confidence interval (``delta_interval``),
  explicit ``sample_size`` / ``denominator``, and all ``losing_cells`` retained
  verbatim (never dropped).
- Resolution: exact case-sensitive regime match uses the measured default only
  when shape-valid, current, and above policy floors; unknown or partial
  regimes ALWAYS fall back to the declared ``conservative_value`` with
  ``regime_status="unknown"`` (never silently matching a nearest regime).
- Regression attachment: a default measured harmful in a regime
  (``measured_delta < 0`` or ``delta_interval.upper < 0``) is forced OFF /
  conservative in that regime with its numbers and losing cells preserved.
- Flip gating: flipping a default requires a fresh, regime-matched evidence
  record meeting policy floors (``min_cases``, ``min_delta_lower_bound``,
  positive delta, intact denominator and losing cells). Folklore or manual
  flips without qualifying evidence are refused by default (or, when explicitly
  requested as an override record, tagged ``recorded_unmeasured_override`` and
  never labelled measured/verified).
- Shape over label: an entry labelled ``measured``/``verified``/``clean``/
  ``safe``/``latest``/``full`` without valid denominator/interval or with
  contradictory shape is classified by shape with named contradictions.
- Policy floors: unknown keys at every level block (including
  ``force_default``, ``ignore_regime``, ``trust_folklore``); ``policy=None``
  applies bounded defaults (never weaker); null policy fields, bool-as-int,
  string-bools, non-finite floats, and huge integers block fail-closed.
- Unkeyed SHA-256 seals (``rgde:``, ``rgdv:``, ``rgdr:``) provide
  tamper-evidence against accidental edits and inconsistent re-seals, not
  keyed cryptographic signatures. ``verify_evaluation_receipt`` and
  ``export_regime_defaults_kg_triples`` verify seals and internal invariants
  (and re-derive from source records when supplied) before accepting or
  projecting.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  resolution, flip decision, cell, and KG triple.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Any

POLICY_SCHEMA = "regime_defaults.policy/1"
ENTRY_SCHEMA = "regime_defaults.entry/1"
EVIDENCE_SCHEMA = "regime_defaults.evidence/1"
FLIP_REQUEST_SCHEMA = "regime_defaults.flip_request/1"
EVALUATION_SCHEMA = "regime_defaults.evaluation/1"
KG_TRIPLES_SCHEMA = "regime_defaults.kg_triples/1"

ENTRY_SEAL_PREFIX = "rgde:"
EVIDENCE_SEAL_PREFIX = "rgdv:"
EVALUATION_SEAL_PREFIX = "rgdr:"

REGIME_KEYS: tuple[str, ...] = ("hardware_class", "model_class", "coverage_class")
ALLOWED_REGIME_KEYS: frozenset[str] = frozenset(REGIME_KEYS)

CELL_OUTCOMES: tuple[str, ...] = ("win", "neutral", "loss", "failed", "missed", "rejected")
LOSING_OUTCOMES: frozenset[str] = frozenset({"loss", "failed", "missed", "rejected"})

VERDICTS: tuple[str, ...] = (
    "measured_applied",
    "harmful_disabled",
    "conservative_unmeasured",
    "unknown",
    "partial",
    "stale",
    "incomplete",
    "refused",
    "blocked",
)

FLIP_VERDICTS: tuple[str, ...] = (
    "flipped_with_evidence",
    "refused_no_evidence",
    "refused_below_floor",
    "refused_harmful_evidence",
    "refused_stale_evidence",
    "recorded_unmeasured_override",
)

WIRED_SURFACES: tuple[str, ...] = (
    "residency_adaptation",
    "injection_shield_ttl",
)
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_model_gateway_loop_count",
    "live_cuda_hip_runtime_probe",
    "live_kv_cache_defaults",
)
VALID_SURFACES: tuple[str, ...] = WIRED_SURFACES + ("generic_fixture",)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "measured",
        "optimal",
        "fresh",
        "current",
        "trusted",
        "authoritative",
        "proven",
    }
)
FLEET_WHOLE_SCOPES: frozenset[str] = frozenset(
    {
        "fleet",
        "whole",
        "whole_fleet",
        "all_regimes",
        "all_surfaces",
        "full",
        "fleet_wide",
    }
)

REGIME_DEFAULTS_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (rgde:/rgdv:/rgdr:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures.",
    "Recorded regime measurements, deltas, and cells are provenance claims, not live hardware/runtime attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, resolution, flip decision, cell, and KG triple; unknown or unmeasured regimes never imply safe/absent/unrestricted.",
    "Offline/fixture scope only; live_model_gateway_loop_count, live_cuda_hip_runtime_probe, and live_kv_cache_defaults are de-scoped pending a live-probing bounds decision.",
)

# Strict ASCII-safe identifier discipline blocks homoglyphs, BiDi, and zero-width chars.
_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_ENTRY_SEAL_RX = re.compile(r"^rgde:[0-9a-f]{64}$")
_EVIDENCE_SEAL_RX = re.compile(r"^rgdv:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^rgdr:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_SAFE_INT = 1_000_000_000
MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_ENTRIES = 1_000
MAX_CELLS = 5_000
MAX_FLIPS = 500
MAX_DELTA_ABS = 1_000_000.0

MIN_CASES_FLOOR = 5
MIN_CASES_CEILING = 1_000_000
MIN_DELTA_LOWER_BOUND_FLOOR = 0.001
MIN_DELTA_LOWER_BOUND_CEILING = 1_000.0
MAX_EVIDENCE_AGE_FLOOR = 60
MAX_EVIDENCE_AGE_CEILING = 31_536_000

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "min_cases": 10,
    "min_delta_lower_bound": 0.01,
    "max_evidence_age_seconds": 86400 * 30,
    "require_exact_regime": True,
    "require_evidence_for_flip": True,
    "allow_harmful_default": False,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

ALLOWED_CELL_KEYS: frozenset[str] = frozenset(
    {
        "cell_id",
        "delta",
        "sample_size",
        "outcome",
        "note",
    }
)
ALLOWED_INTERVAL_KEYS: frozenset[str] = frozenset(
    {
        "lower",
        "upper",
        "confidence_level",
    }
)
ALLOWED_ENTRY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "entry_id",
        "default_name",
        "value",
        "conservative_value",
        "regime",
        "measured_delta",
        "delta_interval",
        "sample_size",
        "denominator",
        "cells",
        "losing_cells",
        "recorded_at_utc",
        "declared_label",
        "source_surface",
        "fleet_id",
        "capability_id",
        "entry_seal",
    }
)
ALLOWED_EVIDENCE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "evidence_id",
        "default_name",
        "proposed_value",
        "regime",
        "measured_delta",
        "delta_interval",
        "sample_size",
        "denominator",
        "cells",
        "losing_cells",
        "recorded_at_utc",
        "declared_label",
        "source_surface",
        "fleet_id",
        "capability_id",
        "evidence_seal",
    }
)
ALLOWED_FLIP_REQUEST_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "flip_id",
        "default_name",
        "proposed_value",
        "regime",
        "evidence_record",
        "override_reason",
        "record_as_unmeasured_override",
        "declared_label",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "case_id",
        "surface",
        "fleet_id",
        "capability_id",
        "as_of_utc",
        "policy",
        "verdict",
        "reasons",
        "contradictions",
        "label_contradicts_shape",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
        "entry_count",
        "measured_entry_count",
        "unmeasured_entry_count",
        "harmful_entry_count",
        "stale_entry_count",
        "total_losing_cells",
        "entry_audits",
        "resolution",
        "flip_results",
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


class RegimeDefaultsFailure(ValueError):
    """Fail-closed error for invalid schema, policy floor, seal, or replay violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise RegimeDefaultsFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise RegimeDefaultsFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise RegimeDefaultsFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise RegimeDefaultsFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except RegimeDefaultsFailure:
        raise
    except Exception as exc:
        raise RegimeDefaultsFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int) -> int:
    if not _is_strict_int(val):
        raise RegimeDefaultsFailure("type_error", f"{field} must be a strict int (got {type(val).__name__})")
    if val < lo or val > hi:
        raise RegimeDefaultsFailure("out_of_bounds", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise RegimeDefaultsFailure("type_error", f"{field} must be a strict bool (got {type(val).__name__})")
    return val


def _require_strict_float(val: Any, field: str, *, lo: float, hi: float) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise RegimeDefaultsFailure("type_error", f"{field} must be a strict finite number (got {type(val).__name__})")
    f = float(val)
    if not math.isfinite(f):
        raise RegimeDefaultsFailure("non_finite_number", f"{field} must be finite")
    if f < lo or f > hi:
        raise RegimeDefaultsFailure("out_of_bounds", f"{field}={f} outside [{lo}, {hi}]")
    return round(f, 9)


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise RegimeDefaultsFailure(
            "invalid_identifier",
            f"{field} must match strict ASCII identifier pattern (no homoglyphs/whitespace/control chars)",
        )
    return val


def _check_default_value(val: Any, field: str) -> bool | int | float | str:
    if isinstance(val, bool):
        return val
    if isinstance(val, int):
        if abs(val) > MAX_SAFE_INT:
            raise RegimeDefaultsFailure("out_of_bounds", f"{field}={val} exceeds MAX_SAFE_INT={MAX_SAFE_INT}")
        return val
    if isinstance(val, float):
        if not math.isfinite(val) or abs(val) > MAX_DELTA_ABS:
            raise RegimeDefaultsFailure("out_of_bounds", f"{field} float must be finite and bounded")
        return round(val, 9)
    if isinstance(val, str):
        if not _SAFE_ID_RX.match(val):
            raise RegimeDefaultsFailure("invalid_value", f"{field} string value must be a clean ASCII token")
        return val
    raise RegimeDefaultsFailure("type_error", f"{field} must be bool, int, finite float, or clean ASCII str")


def _check_label_opt(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str) or not val.strip() or len(val) > 128:
        raise RegimeDefaultsFailure("type_error", f"{field} must be a non-empty str (<=128 chars) or null")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise RegimeDefaultsFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise RegimeDefaultsFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        dt = datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise RegimeDefaultsFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc
    return dt


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy uses bounded defaults; unknown keys and weakened floors block."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise RegimeDefaultsFailure("type_error", "policy must be an object or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise RegimeDefaultsFailure("unknown_policy_key", f"Unknown policy key(s) blocked: {unknown}")
    for k, v in policy.items():
        if v is None:
            raise RegimeDefaultsFailure("null_policy_field", f"policy.{k} cannot be null (cannot weaken bounded defaults)")
    schema = policy.get("schema", POLICY_SCHEMA)
    if schema != POLICY_SCHEMA:
        raise RegimeDefaultsFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    min_cases = _require_strict_int(
        policy.get("min_cases", DEFAULT_POLICY["min_cases"]),
        "policy.min_cases",
        lo=MIN_CASES_FLOOR,
        hi=MIN_CASES_CEILING,
    )
    min_delta_lb = _require_strict_float(
        policy.get("min_delta_lower_bound", DEFAULT_POLICY["min_delta_lower_bound"]),
        "policy.min_delta_lower_bound",
        lo=MIN_DELTA_LOWER_BOUND_FLOOR,
        hi=MIN_DELTA_LOWER_BOUND_CEILING,
    )
    max_age = _require_strict_int(
        policy.get("max_evidence_age_seconds", DEFAULT_POLICY["max_evidence_age_seconds"]),
        "policy.max_evidence_age_seconds",
        lo=MAX_EVIDENCE_AGE_FLOOR,
        hi=MAX_EVIDENCE_AGE_CEILING,
    )
    req_exact = _require_strict_bool(
        policy.get("require_exact_regime", DEFAULT_POLICY["require_exact_regime"]),
        "policy.require_exact_regime",
    )
    if req_exact is not True:
        raise RegimeDefaultsFailure("policy_floor_violation", "policy.require_exact_regime cannot be weakened to False")
    req_ev = _require_strict_bool(
        policy.get("require_evidence_for_flip", DEFAULT_POLICY["require_evidence_for_flip"]),
        "policy.require_evidence_for_flip",
    )
    if req_ev is not True:
        raise RegimeDefaultsFailure(
            "policy_floor_violation", "policy.require_evidence_for_flip cannot be weakened to False"
        )
    allow_harmful = _require_strict_bool(
        policy.get("allow_harmful_default", DEFAULT_POLICY["allow_harmful_default"]),
        "policy.allow_harmful_default",
    )
    if allow_harmful is not False:
        raise RegimeDefaultsFailure(
            "policy_floor_violation", "policy.allow_harmful_default cannot be weakened to True"
        )

    return {
        "schema": POLICY_SCHEMA,
        "min_cases": min_cases,
        "min_delta_lower_bound": min_delta_lb,
        "max_evidence_age_seconds": max_age,
        "require_exact_regime": True,
        "require_evidence_for_flip": True,
        "allow_harmful_default": False,
    }


def compute_entry_seal(record: Mapping[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "entry_seal"}
    return f"{ENTRY_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evidence_seal(record: Mapping[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "evidence_seal"}
    return f"{EVIDENCE_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVALUATION_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def _validate_regime(raw: Any, field: str, *, allow_partial: bool = False) -> tuple[dict[str, str | None], bool]:
    """Validate declared regime object; returns (normalized_regime, is_complete_exact)."""
    if raw is None:
        if allow_partial:
            return {k: None for k in REGIME_KEYS}, False
        raise RegimeDefaultsFailure("missing_regime", f"{field} cannot be null")
    if not isinstance(raw, Mapping):
        raise RegimeDefaultsFailure("type_error", f"{field} must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_REGIME_KEYS)
    if unknown:
        raise RegimeDefaultsFailure("unknown_key", f"Unknown key(s) in {field}: {unknown}")
    out: dict[str, str | None] = {}
    complete = True
    for k in REGIME_KEYS:
        if k not in raw or raw[k] is None:
            if allow_partial:
                out[k] = None
                complete = False
            else:
                raise RegimeDefaultsFailure("incomplete_regime", f"{field}.{k} is required and cannot be null")
        else:
            out[k] = _check_clean_id(raw[k], f"{field}.{k}")
    return out, complete


def _regime_tuple(regime: Mapping[str, str | None]) -> tuple[str | None, str | None, str | None]:
    return (regime.get("hardware_class"), regime.get("model_class"), regime.get("coverage_class"))


def _validate_cells(raw_cells: Any, field: str) -> list[dict[str, Any]]:
    if raw_cells is None:
        return []
    if not isinstance(raw_cells, Sequence) or isinstance(raw_cells, (str, bytes)):
        raise RegimeDefaultsFailure("type_error", f"{field} must be a list or null")
    if len(raw_cells) > MAX_CELLS:
        raise RegimeDefaultsFailure("out_of_bounds", f"{field} exceeds MAX_CELLS={MAX_CELLS}")
    seen_ids: set[str] = set()
    seen_lower_ids: set[str] = set()
    out: list[dict[str, Any]] = []
    for idx, c in enumerate(raw_cells):
        if not isinstance(c, Mapping):
            raise RegimeDefaultsFailure("type_error", f"{field}[{idx}] must be an object")
        unknown = sorted(set(c.keys()) - ALLOWED_CELL_KEYS)
        if unknown:
            raise RegimeDefaultsFailure("unknown_key", f"Unknown key(s) in {field}[{idx}]: {unknown}")
        cid = _check_clean_id(c.get("cell_id"), f"{field}[{idx}].cell_id")
        if cid in seen_ids or cid.lower() in seen_lower_ids:
            raise RegimeDefaultsFailure("duplicate_cell_id", f"Duplicate or case-colliding cell_id in {field}: {cid!r}")
        seen_ids.add(cid)
        seen_lower_ids.add(cid.lower())
        delta = _require_strict_float(c.get("delta"), f"{field}[{idx}].delta", lo=-MAX_DELTA_ABS, hi=MAX_DELTA_ABS)
        ssize = _require_strict_int(c.get("sample_size"), f"{field}[{idx}].sample_size", lo=1, hi=MAX_SAFE_INT)
        outcome = c.get("outcome")
        if not isinstance(outcome, str) or outcome not in CELL_OUTCOMES:
            raise RegimeDefaultsFailure("invalid_cell_outcome", f"{field}[{idx}].outcome must be in {CELL_OUTCOMES!r}")
        if delta < 0.0 and outcome == "win":
            raise RegimeDefaultsFailure(
                "contradictory_cell_outcome",
                f"{field}[{idx}] ({cid}) has negative delta={delta} but outcome='win'",
            )
        note = _check_label_opt(c.get("note"), f"{field}[{idx}].note") if "note" in c else None
        out.append(
            {
                "cell_id": cid,
                "delta": delta,
                "sample_size": ssize,
                "outcome": outcome,
                "note": note,
                "absence_claimable": False,
            }
        )
    out.sort(key=lambda x: x["cell_id"])
    return out


def _validate_interval(raw: Any, field: str) -> dict[str, float] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise RegimeDefaultsFailure("type_error", f"{field} must be an object or null")
    unknown = sorted(set(raw.keys()) - ALLOWED_INTERVAL_KEYS)
    if unknown:
        raise RegimeDefaultsFailure("unknown_key", f"Unknown key(s) in {field}: {unknown}")
    for req_k in ("lower", "upper", "confidence_level"):
        if req_k not in raw or raw[req_k] is None:
            return None
    lo = _require_strict_float(raw["lower"], f"{field}.lower", lo=-MAX_DELTA_ABS, hi=MAX_DELTA_ABS)
    hi = _require_strict_float(raw["upper"], f"{field}.upper", lo=-MAX_DELTA_ABS, hi=MAX_DELTA_ABS)
    conf = _require_strict_float(raw["confidence_level"], f"{field}.confidence_level", lo=0.5, hi=0.9999)
    if lo > hi:
        raise RegimeDefaultsFailure("contradictory_bounds", f"{field}.lower ({lo}) > {field}.upper ({hi})")
    return {"lower": lo, "upper": hi, "confidence_level": conf}


def _check_losing_cells_retained(
    cells: list[dict[str, Any]],
    raw_losing: Any,
    field: str,
) -> list[dict[str, Any]]:
    """Derive losing cells from cells and reject any attempt to drop losing cells."""
    derived_losing = [c for c in cells if c["delta"] < 0.0 or c["outcome"] in LOSING_OUTCOMES]
    derived_by_id = {c["cell_id"]: c for c in derived_losing}

    if raw_losing is None:
        if derived_losing:
            raise RegimeDefaultsFailure(
                "dropped_losing_cells",
                f"{field}.losing_cells is null while cells contain {len(derived_losing)} losing cell(s)",
            )
        return []
    if not isinstance(raw_losing, Sequence) or isinstance(raw_losing, (str, bytes)):
        raise RegimeDefaultsFailure("type_error", f"{field}.losing_cells must be a list")

    supplied_ids: set[str] = set()
    supplied_list: list[dict[str, Any]] = []
    for idx, lc in enumerate(raw_losing):
        if isinstance(lc, str):
            cid = _check_clean_id(lc, f"{field}.losing_cells[{idx}]")
            if cid in supplied_ids:
                raise RegimeDefaultsFailure("duplicate_losing_cell", f"Duplicate losing cell_id {cid!r}")
            supplied_ids.add(cid)
            if cid in derived_by_id:
                supplied_list.append(dict(derived_by_id[cid]))
            else:
                supplied_list.append(
                    {"cell_id": cid, "delta": None, "sample_size": None, "outcome": "loss", "note": None, "absence_claimable": False}
                )
        elif isinstance(lc, Mapping):
            unknown = sorted(set(lc.keys()) - (ALLOWED_CELL_KEYS | {"absence_claimable"}))
            if unknown:
                raise RegimeDefaultsFailure("unknown_key", f"Unknown key(s) in {field}.losing_cells[{idx}]: {unknown}")
            cid = _check_clean_id(lc.get("cell_id"), f"{field}.losing_cells[{idx}].cell_id")
            if cid in supplied_ids:
                raise RegimeDefaultsFailure("duplicate_losing_cell", f"Duplicate losing cell_id {cid!r}")
            supplied_ids.add(cid)
            delta = _require_strict_float(
                lc.get("delta"), f"{field}.losing_cells[{idx}].delta", lo=-MAX_DELTA_ABS, hi=MAX_DELTA_ABS
            )
            ssize = _require_strict_int(
                lc.get("sample_size"), f"{field}.losing_cells[{idx}].sample_size", lo=1, hi=MAX_SAFE_INT
            )
            outcome = lc.get("outcome", "loss")
            if not isinstance(outcome, str) or outcome not in LOSING_OUTCOMES:
                raise RegimeDefaultsFailure(
                    "invalid_cell_outcome", f"{field}.losing_cells[{idx}].outcome must be in {sorted(LOSING_OUTCOMES)!r}"
                )
            note = _check_label_opt(lc.get("note"), f"{field}.losing_cells[{idx}].note") if "note" in lc else None
            supplied_list.append(
                {
                    "cell_id": cid,
                    "delta": delta,
                    "sample_size": ssize,
                    "outcome": outcome,
                    "note": note,
                    "absence_claimable": False,
                }
            )
        else:
            raise RegimeDefaultsFailure("type_error", f"{field}.losing_cells[{idx}] must be an object or cell_id str")

    missing_losing = sorted(set(derived_by_id.keys()) - supplied_ids)
    if missing_losing:
        raise RegimeDefaultsFailure(
            "dropped_losing_cells",
            f"{field}.losing_cells dropped losing cell(s) present in cells: {missing_losing}",
        )
    if derived_by_id:
        for item in supplied_list:
            cid = item["cell_id"]
            if cid in derived_by_id:
                dc = derived_by_id[cid]
                if item["delta"] is not None and item["delta"] != dc["delta"]:
                    raise RegimeDefaultsFailure(
                        "losing_cell_mismatch",
                        f"{field}.losing_cells[{cid!r}] delta disagrees with cells",
                    )
                if item["sample_size"] is not None and item["sample_size"] != dc["sample_size"]:
                    raise RegimeDefaultsFailure(
                        "losing_cell_mismatch",
                        f"{field}.losing_cells[{cid!r}] sample_size disagrees with cells",
                    )
    supplied_list.sort(key=lambda x: x["cell_id"])
    return supplied_list


def build_registry_entry(
    *,
    entry_id: str,
    default_name: str,
    value: bool | int | float | str,
    conservative_value: bool | int | float | str,
    regime: Mapping[str, str],
    measured_delta: float | None = None,
    delta_interval: Mapping[str, float] | None = None,
    sample_size: int | None = None,
    denominator: int | None = None,
    cells: Sequence[Mapping[str, Any]] | None = None,
    losing_cells: Sequence[Any] | None = None,
    recorded_at_utc: str,
    declared_label: str | None = None,
    source_surface: str | None = None,
    fleet_id: str | None = None,
    capability_id: str | None = None,
) -> dict[str, Any]:
    """Construct and seal a canonical ``regime_defaults.entry/1`` record."""
    eid = _check_clean_id(entry_id, "entry_id")
    dname = _check_clean_id(default_name, "default_name")
    val = _check_default_value(value, "value")
    cval = _check_default_value(conservative_value, "conservative_value")
    reg, _ = _validate_regime(regime, "regime", allow_partial=False)
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    cell_list = _validate_cells(cells, "cells") if cells is not None else []
    if losing_cells is None:
        losing_out = [c for c in cell_list if c["delta"] < 0.0 or c["outcome"] in LOSING_OUTCOMES]
    else:
        losing_out = _check_losing_cells_retained(cell_list, losing_cells, "entry")
    md = (
        _require_strict_float(measured_delta, "measured_delta", lo=-MAX_DELTA_ABS, hi=MAX_DELTA_ABS)
        if measured_delta is not None
        else None
    )
    di = _validate_interval(delta_interval, "delta_interval")
    ss = _require_strict_int(sample_size, "sample_size", lo=1, hi=MAX_SAFE_INT) if sample_size is not None else None
    den = _require_strict_int(denominator, "denominator", lo=1, hi=MAX_SAFE_INT) if denominator is not None else None
    lbl = _check_label_opt(declared_label, "declared_label")
    surf = _check_clean_id(source_surface, "source_surface") if source_surface is not None else None
    flt = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    cap = _check_clean_id(capability_id, "capability_id") if capability_id is not None else None

    rec: dict[str, Any] = {
        "schema": ENTRY_SCHEMA,
        "entry_id": eid,
        "default_name": dname,
        "value": val,
        "conservative_value": cval,
        "regime": reg,
        "measured_delta": md,
        "delta_interval": di,
        "sample_size": ss,
        "denominator": den,
        "cells": [{k: v for k, v in c.items() if k != "absence_claimable"} for c in cell_list],
        "losing_cells": [{k: v for k, v in c.items() if k != "absence_claimable"} for c in losing_out],
        "recorded_at_utc": recorded_at_utc,
        "declared_label": lbl,
        "source_surface": surf,
        "fleet_id": flt,
        "capability_id": cap,
    }
    rec["entry_seal"] = compute_entry_seal(rec)
    return rec


def build_evidence_record(
    *,
    evidence_id: str,
    default_name: str,
    proposed_value: bool | int | float | str,
    regime: Mapping[str, str],
    measured_delta: float,
    delta_interval: Mapping[str, float],
    sample_size: int,
    denominator: int,
    cells: Sequence[Mapping[str, Any]],
    losing_cells: Sequence[Any] | None = None,
    recorded_at_utc: str,
    declared_label: str | None = None,
    source_surface: str | None = None,
    fleet_id: str | None = None,
    capability_id: str | None = None,
) -> dict[str, Any]:
    """Construct and seal a canonical ``regime_defaults.evidence/1`` record for default flips."""
    evid = _check_clean_id(evidence_id, "evidence_id")
    dname = _check_clean_id(default_name, "default_name")
    pval = _check_default_value(proposed_value, "proposed_value")
    reg, _ = _validate_regime(regime, "regime", allow_partial=False)
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    cell_list = _validate_cells(cells, "cells")
    if losing_cells is None:
        losing_out = [c for c in cell_list if c["delta"] < 0.0 or c["outcome"] in LOSING_OUTCOMES]
    else:
        losing_out = _check_losing_cells_retained(cell_list, losing_cells, "evidence")
    md = _require_strict_float(measured_delta, "measured_delta", lo=-MAX_DELTA_ABS, hi=MAX_DELTA_ABS)
    di = _validate_interval(delta_interval, "delta_interval")
    if di is None:
        raise RegimeDefaultsFailure("missing_interval", "evidence_record requires complete delta_interval")
    ss = _require_strict_int(sample_size, "sample_size", lo=1, hi=MAX_SAFE_INT)
    den = _require_strict_int(denominator, "denominator", lo=1, hi=MAX_SAFE_INT)
    lbl = _check_label_opt(declared_label, "declared_label")
    surf = _check_clean_id(source_surface, "source_surface") if source_surface is not None else None
    flt = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    cap = _check_clean_id(capability_id, "capability_id") if capability_id is not None else None

    rec: dict[str, Any] = {
        "schema": EVIDENCE_SCHEMA,
        "evidence_id": evid,
        "default_name": dname,
        "proposed_value": pval,
        "regime": reg,
        "measured_delta": md,
        "delta_interval": di,
        "sample_size": ss,
        "denominator": den,
        "cells": [{k: v for k, v in c.items() if k != "absence_claimable"} for c in cell_list],
        "losing_cells": [{k: v for k, v in c.items() if k != "absence_claimable"} for c in losing_out],
        "recorded_at_utc": recorded_at_utc,
        "declared_label": lbl,
        "source_surface": surf,
        "fleet_id": flt,
        "capability_id": cap,
    }
    rec["evidence_seal"] = compute_evidence_seal(rec)
    return rec


def _validate_entry_raw(raw: Any, idx: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise RegimeDefaultsFailure("type_error", f"entries[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_ENTRY_KEYS)
    if unknown:
        raise RegimeDefaultsFailure("unknown_key", f"Unknown key(s) in entries[{idx}]: {unknown}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != ENTRY_SCHEMA:
        raise RegimeDefaultsFailure("invalid_schema", f"entries[{idx}].schema must be {ENTRY_SCHEMA!r}")
    for req_k in ("entry_id", "default_name", "value", "conservative_value", "regime", "recorded_at_utc"):
        if req_k not in raw or raw[req_k] is None:
            raise RegimeDefaultsFailure("missing_field", f"entries[{idx}] missing required non-null field {req_k!r}")

    entry_seal_present = False
    if "entry_seal" in raw and raw["entry_seal"] is not None:
        seal = raw["entry_seal"]
        if not isinstance(seal, str) or not _ENTRY_SEAL_RX.match(seal):
            raise RegimeDefaultsFailure("invalid_entry_seal", f"entries[{idx}].entry_seal malformed")
        if compute_entry_seal(raw) != seal:
            raise RegimeDefaultsFailure("forged_entry_seal", f"entries[{idx}].entry_seal mismatch against canonical body")
        entry_seal_present = True

    eid = _check_clean_id(raw["entry_id"], f"entries[{idx}].entry_id")
    dname = _check_clean_id(raw["default_name"], f"entries[{idx}].default_name")
    val = _check_default_value(raw["value"], f"entries[{idx}].value")
    cval = _check_default_value(raw["conservative_value"], f"entries[{idx}].conservative_value")
    reg, reg_complete = _validate_regime(raw["regime"], f"entries[{idx}].regime", allow_partial=True)
    rec_dt = parse_iso_utc(raw["recorded_at_utc"], f"entries[{idx}].recorded_at_utc")

    md = (
        _require_strict_float(raw["measured_delta"], f"entries[{idx}].measured_delta", lo=-MAX_DELTA_ABS, hi=MAX_DELTA_ABS)
        if raw.get("measured_delta") is not None
        else None
    )
    di = _validate_interval(raw.get("delta_interval"), f"entries[{idx}].delta_interval")
    ss = (
        _require_strict_int(raw["sample_size"], f"entries[{idx}].sample_size", lo=1, hi=MAX_SAFE_INT)
        if raw.get("sample_size") is not None
        else None
    )
    den = (
        _require_strict_int(raw["denominator"], f"entries[{idx}].denominator", lo=1, hi=MAX_SAFE_INT)
        if raw.get("denominator") is not None
        else None
    )
    if ss is not None and den is not None and ss > den:
        raise RegimeDefaultsFailure("contradictory_denominator", f"entries[{idx}] sample_size ({ss}) > denominator ({den})")

    cells = _validate_cells(raw.get("cells"), f"entries[{idx}].cells")
    losing_cells = _check_losing_cells_retained(cells, raw.get("losing_cells"), f"entries[{idx}]")

    # Denominator consistency against cells: cannot inflate denominator above cells or drop non-win cells.
    if cells:
        cells_sum = sum(c["sample_size"] for c in cells)
        if den is not None and den != cells_sum:
            raise RegimeDefaultsFailure(
                "denominator_mismatch",
                f"entries[{idx}] denominator ({den}) disagrees with sum of cell sample_size ({cells_sum})",
            )
        if ss is not None and ss > cells_sum:
            raise RegimeDefaultsFailure(
                "denominator_mismatch",
                f"entries[{idx}] sample_size ({ss}) exceeds sum of cell sample_size ({cells_sum})",
            )
        if md is not None and di is not None:
            if not (di["lower"] <= md <= di["upper"]):
                raise RegimeDefaultsFailure(
                    "contradictory_interval",
                    f"entries[{idx}] measured_delta ({md}) outside delta_interval [{di['lower']}, {di['upper']}]",
                )
    elif md is not None and di is not None:
        if not (di["lower"] <= md <= di["upper"]):
            raise RegimeDefaultsFailure(
                "contradictory_interval",
                f"entries[{idx}] measured_delta ({md}) outside delta_interval [{di['lower']}, {di['upper']}]",
            )

    lbl = _check_label_opt(raw.get("declared_label"), f"entries[{idx}].declared_label")
    surf = _check_clean_id(raw["source_surface"], f"entries[{idx}].source_surface") if raw.get("source_surface") is not None else None
    flt = _check_clean_id(raw["fleet_id"], f"entries[{idx}].fleet_id") if raw.get("fleet_id") is not None else None
    cap = _check_clean_id(raw["capability_id"], f"entries[{idx}].capability_id") if raw.get("capability_id") is not None else None

    return {
        "entry_id": eid,
        "default_name": dname,
        "value": val,
        "conservative_value": cval,
        "regime": reg,
        "regime_complete": reg_complete,
        "measured_delta": md,
        "delta_interval": di,
        "sample_size": ss,
        "denominator": den,
        "cells": cells,
        "losing_cells": losing_cells,
        "recorded_at_utc": raw["recorded_at_utc"],
        "_recorded_dt": rec_dt,
        "declared_label": lbl,
        "source_surface": surf,
        "fleet_id": flt,
        "capability_id": cap,
        "entry_seal_present": entry_seal_present,
    }


def _validate_evidence_raw(raw: Any, field: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise RegimeDefaultsFailure("type_error", f"{field} must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_EVIDENCE_KEYS)
    if unknown:
        raise RegimeDefaultsFailure("unknown_key", f"Unknown key(s) in {field}: {unknown}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != EVIDENCE_SCHEMA:
        raise RegimeDefaultsFailure("invalid_schema", f"{field}.schema must be {EVIDENCE_SCHEMA!r}")
    for req_k in ("evidence_id", "default_name", "proposed_value", "regime", "recorded_at_utc"):
        if req_k not in raw or raw[req_k] is None:
            raise RegimeDefaultsFailure("missing_field", f"{field} missing required non-null field {req_k!r}")

    evidence_seal_present = False
    if "evidence_seal" in raw and raw["evidence_seal"] is not None:
        seal = raw["evidence_seal"]
        if not isinstance(seal, str) or not _EVIDENCE_SEAL_RX.match(seal):
            raise RegimeDefaultsFailure("invalid_evidence_seal", f"{field}.evidence_seal malformed")
        if compute_evidence_seal(raw) != seal:
            raise RegimeDefaultsFailure("forged_evidence_seal", f"{field}.evidence_seal mismatch against canonical body")
        evidence_seal_present = True

    evid = _check_clean_id(raw["evidence_id"], f"{field}.evidence_id")
    dname = _check_clean_id(raw["default_name"], f"{field}.default_name")
    pval = _check_default_value(raw["proposed_value"], f"{field}.proposed_value")
    reg, _ = _validate_regime(raw["regime"], f"{field}.regime", allow_partial=False)
    rec_dt = parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")

    md = (
        _require_strict_float(raw["measured_delta"], f"{field}.measured_delta", lo=-MAX_DELTA_ABS, hi=MAX_DELTA_ABS)
        if raw.get("measured_delta") is not None
        else None
    )
    di = _validate_interval(raw.get("delta_interval"), f"{field}.delta_interval")
    ss = (
        _require_strict_int(raw["sample_size"], f"{field}.sample_size", lo=1, hi=MAX_SAFE_INT)
        if raw.get("sample_size") is not None
        else None
    )
    den = (
        _require_strict_int(raw["denominator"], f"{field}.denominator", lo=1, hi=MAX_SAFE_INT)
        if raw.get("denominator") is not None
        else None
    )
    if ss is not None and den is not None and ss > den:
        raise RegimeDefaultsFailure("contradictory_denominator", f"{field} sample_size ({ss}) > denominator ({den})")

    cells = _validate_cells(raw.get("cells"), f"{field}.cells")
    losing_cells = _check_losing_cells_retained(cells, raw.get("losing_cells"), field)

    if cells:
        cells_sum = sum(c["sample_size"] for c in cells)
        if den is not None and den != cells_sum:
            raise RegimeDefaultsFailure(
                "denominator_mismatch",
                f"{field} denominator ({den}) disagrees with sum of cell sample_size ({cells_sum})",
            )
        if ss is not None and ss > cells_sum:
            raise RegimeDefaultsFailure(
                "denominator_mismatch",
                f"{field} sample_size ({ss}) exceeds sum of cell sample_size ({cells_sum})",
            )
    if md is not None and di is not None and not (di["lower"] <= md <= di["upper"]):
        raise RegimeDefaultsFailure(
            "contradictory_interval",
            f"{field} measured_delta ({md}) outside delta_interval [{di['lower']}, {di['upper']}]",
        )

    lbl = _check_label_opt(raw.get("declared_label"), f"{field}.declared_label")
    surf = _check_clean_id(raw["source_surface"], f"{field}.source_surface") if raw.get("source_surface") is not None else None
    flt = _check_clean_id(raw["fleet_id"], f"{field}.fleet_id") if raw.get("fleet_id") is not None else None
    cap = _check_clean_id(raw["capability_id"], f"{field}.capability_id") if raw.get("capability_id") is not None else None

    return {
        "evidence_id": evid,
        "default_name": dname,
        "proposed_value": pval,
        "regime": reg,
        "measured_delta": md,
        "delta_interval": di,
        "sample_size": ss,
        "denominator": den,
        "cells": cells,
        "losing_cells": losing_cells,
        "recorded_at_utc": raw["recorded_at_utc"],
        "_recorded_dt": rec_dt,
        "declared_label": lbl,
        "source_surface": surf,
        "fleet_id": flt,
        "capability_id": cap,
        "evidence_seal_present": evidence_seal_present,
    }


def _validate_flip_request(raw: Any, idx: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise RegimeDefaultsFailure("type_error", f"flip_requests[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_FLIP_REQUEST_KEYS)
    if unknown:
        raise RegimeDefaultsFailure("unknown_key", f"Unknown key(s) in flip_requests[{idx}]: {unknown}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != FLIP_REQUEST_SCHEMA:
        raise RegimeDefaultsFailure("invalid_schema", f"flip_requests[{idx}].schema must be {FLIP_REQUEST_SCHEMA!r}")
    for req_k in ("flip_id", "default_name", "proposed_value", "regime"):
        if req_k not in raw or raw[req_k] is None:
            raise RegimeDefaultsFailure("missing_field", f"flip_requests[{idx}] missing required non-null field {req_k!r}")

    fid = _check_clean_id(raw["flip_id"], f"flip_requests[{idx}].flip_id")
    dname = _check_clean_id(raw["default_name"], f"flip_requests[{idx}].default_name")
    pval = _check_default_value(raw["proposed_value"], f"flip_requests[{idx}].proposed_value")
    reg, _ = _validate_regime(raw["regime"], f"flip_requests[{idx}].regime", allow_partial=False)
    ev_raw = raw.get("evidence_record")
    ev = _validate_evidence_raw(ev_raw, f"flip_requests[{idx}].evidence_record") if ev_raw is not None else None
    override_reason = _check_label_opt(raw.get("override_reason"), f"flip_requests[{idx}].override_reason")
    record_override = (
        _require_strict_bool(raw["record_as_unmeasured_override"], f"flip_requests[{idx}].record_as_unmeasured_override")
        if "record_as_unmeasured_override" in raw and raw["record_as_unmeasured_override"] is not None
        else False
    )
    if "record_as_unmeasured_override" in raw and raw["record_as_unmeasured_override"] is None:
        raise RegimeDefaultsFailure("type_error", f"flip_requests[{idx}].record_as_unmeasured_override cannot be null")
    lbl = _check_label_opt(raw.get("declared_label"), f"flip_requests[{idx}].declared_label")

    return {
        "flip_id": fid,
        "default_name": dname,
        "proposed_value": pval,
        "regime": reg,
        "evidence_record": ev,
        "override_reason": override_reason,
        "record_as_unmeasured_override": record_override,
        "declared_label": lbl,
    }


def _classify_entry_by_shape(
    entry: Mapping[str, Any],
    *,
    as_of_dt: datetime,
    policy: Mapping[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """Derive entry measurement status, staleness, harmfulness, and contradictions strictly from shape."""
    contras: list[str] = []
    eid = entry["entry_id"]

    age_s = (as_of_dt - entry["_recorded_dt"]).total_seconds()
    if age_s < -MAX_FUTURE_SKEW_SECONDS:
        raise RegimeDefaultsFailure(
            "future_timestamp",
            f"entry {eid!r} recorded_at_utc {entry['recorded_at_utc']!r} exceeds as_of_utc",
        )
    stale = age_s > policy["max_evidence_age_seconds"]

    has_seal = bool(entry.get("entry_seal_present"))
    has_measurements = (
        has_seal
        and entry["regime_complete"]
        and entry["measured_delta"] is not None
        and entry["delta_interval"] is not None
        and entry["sample_size"] is not None
        and entry["denominator"] is not None
    )

    harmful = False
    if has_measurements:
        md = entry["measured_delta"]
        di = entry["delta_interval"]
        if md < 0.0 or di["upper"] < 0.0:
            harmful = True

    meets_floors = False
    if has_measurements and not stale:
        den = entry["denominator"]
        di = entry["delta_interval"]
        if den >= policy["min_cases"] and di["lower"] >= policy["min_delta_lower_bound"] and not harmful:
            meets_floors = True

    if stale:
        shape_status = "stale"
        effective_value = entry["conservative_value"]
    elif not has_measurements:
        shape_status = "unmeasured"
        effective_value = entry["conservative_value"]
    elif harmful:
        shape_status = "harmful_off"
        effective_value = entry["conservative_value"]
    elif not meets_floors:
        shape_status = "below_floor_unmeasured"
        effective_value = entry["conservative_value"]
    else:
        shape_status = "measured"
        effective_value = entry["value"]

    lbl = entry["declared_label"]
    if lbl is not None and lbl.lower() in FAVOURABLE_LABELS:
        if shape_status != "measured":
            contras.append(f"entry:{eid}:favourable_label_{lbl}_contradicts_{shape_status}")
        elif entry["losing_cells"] and lbl.lower() in {"clean", "safe", "optimal"}:
            contras.append(f"entry:{eid}:favourable_label_{lbl}_contradicts_losing_cells")

    audit = {
        "entry_id": eid,
        "default_name": entry["default_name"],
        "regime": dict(entry["regime"]),
        "regime_complete": entry["regime_complete"],
        "declared_value": entry["value"],
        "conservative_value": entry["conservative_value"],
        "effective_value": effective_value,
        "shape_status": shape_status,
        "entry_seal_present": has_seal,
        "measured_by_shape": shape_status == "measured",
        "harmful_in_regime": harmful,
        "regression_attached": harmful,
        "stale": stale,
        "measured_delta": entry["measured_delta"],
        "delta_interval": dict(entry["delta_interval"]) if entry["delta_interval"] is not None else None,
        "sample_size": entry["sample_size"],
        "denominator": entry["denominator"],
        "cell_count": len(entry["cells"]),
        "losing_cell_count": len(entry["losing_cells"]),
        "losing_cells": list(entry["losing_cells"]),
        "recorded_at_utc": entry["recorded_at_utc"],
        "declared_label": lbl,
        "absence_claimable": False,
    }
    return audit, contras


def evaluate_regime_defaults(
    *,
    case_id: str | None = None,
    surface: str | None = "generic_fixture",
    fleet_id: str | None = "fleet-default",
    capability_id: str | None = None,
    as_of_utc: str | None = None,
    entries: Sequence[Mapping[str, Any]] | None = None,
    target_default: str | None = None,
    target_regime: Mapping[str, Any] | None = None,
    conservative_fallback: bool | int | float | str | None = None,
    flip_requests: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate a regime-conditional defaults registry, resolve a target regime, and gate flips fail-closed."""
    eff_policy = validate_policy(policy)

    reasons: list[str] = []
    contradictions: list[str] = []

    if case_id is None:
        eff_case = "unnamed-case"
        reasons.append("missing_case_id")
    else:
        eff_case = _check_clean_id(case_id, "case_id")

    if surface is None:
        eff_surface = "unknown"
        reasons.append("missing_surface")
    else:
        eff_surface = _check_clean_id(surface, "surface")
        if eff_surface not in VALID_SURFACES:
            raise RegimeDefaultsFailure("unsupported_surface", f"Unsupported surface {eff_surface!r}")

    if fleet_id is None:
        eff_fleet = "unknown"
        reasons.append("missing_fleet_id")
    else:
        eff_fleet = _check_clean_id(fleet_id, "fleet_id")

    eff_cap = _check_clean_id(capability_id, "capability_id") if capability_id is not None else None
    eff_label = _check_label_opt(declared_label, "declared_label")
    eff_scope = _check_label_opt(declared_scope, "declared_scope")

    as_of_dt: datetime | None = None
    if as_of_utc is None:
        reasons.append("missing_as_of_utc")
    else:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")

    eff_target_default = _check_clean_id(target_default, "target_default") if target_default is not None else None
    eff_conservative = (
        _check_default_value(conservative_fallback, "conservative_fallback")
        if conservative_fallback is not None
        else None
    )
    norm_target_regime, target_regime_complete = _validate_regime(target_regime, "target_regime", allow_partial=True)

    # Validate entries strictly before any early return.
    if entries is None:
        entry_list: list[dict[str, Any]] = []
        reasons.append("missing_entries")
    elif not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
        raise RegimeDefaultsFailure("type_error", "entries must be a list or null")
    else:
        if len(entries) > MAX_ENTRIES:
            raise RegimeDefaultsFailure("out_of_bounds", f"entries exceeds MAX_ENTRIES={MAX_ENTRIES}")
        entry_list = [_validate_entry_raw(e, idx) for idx, e in enumerate(entries)]
        if not entry_list:
            reasons.append("empty_entries")

    # Reject duplicate entry_id, duplicate (default_name, regime) with exact or case-colliding keys, and cross-surface/fleet/cap replays.
    seen_eids: set[str] = set()
    seen_reg_keys: set[tuple[str, tuple[str | None, str | None, str | None]]] = set()
    seen_lower_reg_keys: set[tuple[str, tuple[str | None, str | None, str | None]]] = set()
    for ent in entry_list:
        eid = ent["entry_id"]
        if eid in seen_eids:
            raise RegimeDefaultsFailure("duplicate_entry_id", f"Duplicate entry_id: {eid!r}")
        seen_eids.add(eid)
        if eff_surface != "unknown" and ent["source_surface"] is not None and ent["source_surface"] != eff_surface:
            raise RegimeDefaultsFailure(
                "cross_surface_replay",
                f"entry {eid!r} bound to surface {ent['source_surface']!r}, cannot replay on {eff_surface!r}",
            )
        if eff_fleet != "unknown" and ent["fleet_id"] is not None and ent["fleet_id"] != eff_fleet:
            raise RegimeDefaultsFailure(
                "cross_fleet_replay",
                f"entry {eid!r} bound to fleet {ent['fleet_id']!r}, cannot replay on {eff_fleet!r}",
            )
        if eff_cap is not None and ent["capability_id"] is not None and ent["capability_id"] != eff_cap:
            raise RegimeDefaultsFailure(
                "cross_capability_replay",
                f"entry {eid!r} bound to capability {ent['capability_id']!r}, cannot replay on {eff_cap!r}",
            )
        if ent["regime_complete"]:
            rkey = (ent["default_name"], _regime_tuple(ent["regime"]))
            lkey = (
                ent["default_name"].lower(),
                tuple(x.lower() if isinstance(x, str) else None for x in _regime_tuple(ent["regime"])),
            )
            if rkey in seen_reg_keys:
                raise RegimeDefaultsFailure(
                    "duplicate_regime_entry",
                    f"Duplicate entry for default {ent['default_name']!r} and regime {ent['regime']!r}",
                )
            if lkey in seen_lower_reg_keys:
                raise RegimeDefaultsFailure(
                    "case_variant_regime_collision",
                    f"Case-variant regime collision for default {ent['default_name']!r}: {ent['regime']!r}",
                )
            seen_reg_keys.add(rkey)
            seen_lower_reg_keys.add(lkey)

    # Validate flip_requests strictly before any early return.
    if flip_requests is None:
        flip_list: list[dict[str, Any]] = []
    elif not isinstance(flip_requests, Sequence) or isinstance(flip_requests, (str, bytes)):
        raise RegimeDefaultsFailure("type_error", "flip_requests must be a list or null")
    else:
        if len(flip_requests) > MAX_FLIPS:
            raise RegimeDefaultsFailure("out_of_bounds", f"flip_requests exceeds MAX_FLIPS={MAX_FLIPS}")
        flip_list = [_validate_flip_request(fr, idx) for idx, fr in enumerate(flip_requests)]
        seen_fids: set[str] = set()
        for fr in flip_list:
            if fr["flip_id"] in seen_fids:
                raise RegimeDefaultsFailure("duplicate_flip_id", f"Duplicate flip_id: {fr['flip_id']!r}")
            seen_fids.add(fr["flip_id"])

    # Early exit when as_of_utc, surface, or fleet_id is missing (honest incomplete).
    if as_of_dt is None or eff_surface == "unknown" or eff_fleet == "unknown":
        if eff_scope is not None and eff_scope.lower() in FLEET_WHOLE_SCOPES:
            contradictions.append("subset_presented_as_fleet_whole")
        if eff_label is not None and eff_label.lower() in FAVOURABLE_LABELS:
            contradictions.append(f"case:{eff_case}:favourable_label_{eff_label}_contradicts_incomplete")
        res_obj = {
            "default_name": eff_target_default,
            "target_regime": norm_target_regime,
            "regime_status": "unknown",
            "matched_entry_id": None,
            "resolved_value": eff_conservative,
            "conservative_fallback_used": True,
            "nearest_regime_used": False,
            "regression_attached": False,
            "measured_delta": None,
            "delta_interval": None,
            "sample_size": None,
            "denominator": None,
            "losing_cells": [],
            "absence_claimable": False,
        }
        rep: dict[str, Any] = {
            "schema": EVALUATION_SCHEMA,
            "case_id": eff_case,
            "surface": eff_surface,
            "fleet_id": eff_fleet,
            "capability_id": eff_cap,
            "as_of_utc": as_of_utc,
            "policy": eff_policy,
            "verdict": "incomplete",
            "reasons": sorted(set(reasons)),
            "contradictions": sorted(set(contradictions)),
            "label_contradicts_shape": bool(contradictions),
            "declared_label": eff_label,
            "declared_scope": eff_scope,
            "fleet_wide_verified": False,
            "entry_count": 0,
            "measured_entry_count": 0,
            "unmeasured_entry_count": 0,
            "harmful_entry_count": 0,
            "stale_entry_count": 0,
            "total_losing_cells": 0,
            "entry_audits": [],
            "resolution": res_obj,
            "flip_results": [],
            "wired_surfaces": list(WIRED_SURFACES),
            "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
            "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
            "limitations": list(REGIME_DEFAULTS_LIMITATIONS),
            "seals_are_unkeyed_tamper_evidence": True,
            "records_are_claims_not_attestation": True,
            "absence_claimable": False,
        }
        rep["evaluation_seal"] = compute_evaluation_seal(rep)
        return rep

    # Deterministic canonical order (order-independent under input shuffling).
    entries_sorted = sorted(entry_list, key=lambda e: (e["default_name"], e["entry_id"]))
    flips_sorted = sorted(flip_list, key=lambda f: f["flip_id"])

    entry_audits: list[dict[str, Any]] = []
    entry_by_key: dict[tuple[str, tuple[str | None, str | None, str | None]], tuple[dict[str, Any], dict[str, Any]]] = {}
    for ent in entries_sorted:
        audit, e_contras = _classify_entry_by_shape(ent, as_of_dt=as_of_dt, policy=eff_policy)
        entry_audits.append(audit)
        contradictions.extend(e_contras)
        if ent["regime_complete"]:
            entry_by_key[(ent["default_name"], _regime_tuple(ent["regime"]))] = (ent, audit)

    measured_count = sum(1 for a in entry_audits if a["shape_status"] == "measured")
    unmeasured_count = sum(1 for a in entry_audits if a["shape_status"] in ("unmeasured", "below_floor_unmeasured"))
    harmful_count = sum(1 for a in entry_audits if a["shape_status"] == "harmful_off")
    stale_count = sum(1 for a in entry_audits if a["shape_status"] == "stale")
    total_losing = sum(a["losing_cell_count"] for a in entry_audits)

    # Resolve target_default @ target_regime strictly (never nearest-regime silently).
    resolution: dict[str, Any]
    res_verdict: str
    if eff_target_default is None:
        res_verdict = "unknown" if not entry_audits else (
            "stale" if stale_count > 0 else (
                "harmful_disabled" if harmful_count > 0 and measured_count == 0 else (
                    "measured_applied" if measured_count > 0 and unmeasured_count == 0 else "partial"
                )
            )
        )
        resolution = {
            "default_name": None,
            "target_regime": norm_target_regime,
            "regime_status": "unknown",
            "matched_entry_id": None,
            "resolved_value": eff_conservative,
            "conservative_fallback_used": True,
            "nearest_regime_used": False,
            "regression_attached": False,
            "measured_delta": None,
            "delta_interval": None,
            "sample_size": None,
            "denominator": None,
            "losing_cells": [],
            "absence_claimable": False,
        }
    else:
        # Derive conservative default from explicit fallback or matching default_name entries.
        inferred_cons = eff_conservative
        if inferred_cons is None:
            same_def = [e["conservative_value"] for e in entries_sorted if e["default_name"] == eff_target_default]
            if same_def:
                inferred_cons = same_def[0]

        if not target_regime_complete:
            reasons.append("partial_or_missing_target_regime")
            res_verdict = "unknown"
            resolution = {
                "default_name": eff_target_default,
                "target_regime": norm_target_regime,
                "regime_status": "unknown",
                "matched_entry_id": None,
                "resolved_value": inferred_cons,
                "conservative_fallback_used": True,
                "nearest_regime_used": False,
                "regression_attached": False,
                "measured_delta": None,
                "delta_interval": None,
                "sample_size": None,
                "denominator": None,
                "losing_cells": [],
                "absence_claimable": False,
            }
        else:
            match = entry_by_key.get((eff_target_default, _regime_tuple(norm_target_regime)))
            if match is None:
                # Check if a case-variant regime exists (do NOT silently match it; flag unknown!).
                t_lower = tuple(x.lower() if isinstance(x, str) else None for x in _regime_tuple(norm_target_regime))
                for (dn, rk), _ in entry_by_key.items():
                    if dn == eff_target_default and tuple(x.lower() if isinstance(x, str) else None for x in rk) == t_lower:
                        contradictions.append(f"resolution:{eff_target_default}:case_variant_regime_not_matched")
                        break
                reasons.append("unknown_regime_conservative_default")
                res_verdict = "unknown"
                resolution = {
                    "default_name": eff_target_default,
                    "target_regime": norm_target_regime,
                    "regime_status": "unknown",
                    "matched_entry_id": None,
                    "resolved_value": inferred_cons,
                    "conservative_fallback_used": True,
                    "nearest_regime_used": False,
                    "regression_attached": False,
                    "measured_delta": None,
                    "delta_interval": None,
                    "sample_size": None,
                    "denominator": None,
                    "losing_cells": [],
                    "absence_claimable": False,
                }
            else:
                ent, aud = match
                st = aud["shape_status"]
                if st == "measured":
                    res_verdict = "measured_applied"
                    reasons.append("exact_regime_measured_default_applied")
                    reg_status = "exact_match"
                    cons_used = False
                elif st == "harmful_off":
                    res_verdict = "harmful_disabled"
                    reasons.append("harmful_default_disabled_in_regime")
                    reg_status = "exact_match_harmful"
                    cons_used = True
                elif st == "stale":
                    res_verdict = "stale"
                    reasons.append("stale_regime_measurement")
                    reg_status = "exact_match_stale"
                    cons_used = True
                else:
                    res_verdict = "conservative_unmeasured"
                    reasons.append("unmeasured_or_below_floor_conservative_default")
                    reg_status = "exact_match_unmeasured"
                    cons_used = True

                resolution = {
                    "default_name": eff_target_default,
                    "target_regime": norm_target_regime,
                    "regime_status": reg_status,
                    "matched_entry_id": ent["entry_id"],
                    "resolved_value": aud["effective_value"],
                    "conservative_fallback_used": cons_used,
                    "nearest_regime_used": False,
                    "regression_attached": aud["regression_attached"],
                    "measured_delta": aud["measured_delta"],
                    "delta_interval": aud["delta_interval"],
                    "sample_size": aud["sample_size"],
                    "denominator": aud["denominator"],
                    "losing_cells": aud["losing_cells"],
                    "absence_claimable": False,
                }

    # Evaluate flip requests strictly against evidence and policy floors.
    flip_results: list[dict[str, Any]] = []
    any_flip_refused = False
    for fr in flips_sorted:
        fid = fr["flip_id"]
        ev = fr["evidence_record"]
        prior_match = entry_by_key.get((fr["default_name"], _regime_tuple(fr["regime"])))
        prior_dt = prior_match[0]["_recorded_dt"] if prior_match is not None else None

        if ev is None:
            if fr["record_as_unmeasured_override"]:
                f_verdict = "recorded_unmeasured_override"
                f_reason = "manual_override_recorded_unmeasured"
                flipped = False
                unmeasured_override = True
                reasons.append("unmeasured_override_recorded")
            else:
                f_verdict = "refused_no_evidence"
                f_reason = "flip_requires_measured_evidence_record"
                flipped = False
                unmeasured_override = False
                any_flip_refused = True
                reasons.append("evidence_free_flip_refused")
            if fr["declared_label"] is not None and fr["declared_label"].lower() in FAVOURABLE_LABELS:
                contradictions.append(f"flip:{fid}:favourable_label_{fr['declared_label']}_contradicts_{f_verdict}")
            flip_results.append(
                {
                    "flip_id": fid,
                    "default_name": fr["default_name"],
                    "regime": dict(fr["regime"]),
                    "proposed_value": fr["proposed_value"],
                    "flip_verdict": f_verdict,
                    "flipped": flipped,
                    "measured": False,
                    "unmeasured_override": unmeasured_override,
                    "override_reason": fr["override_reason"],
                    "reason": f_reason,
                    "evidence_id": None,
                    "measured_delta": None,
                    "delta_interval": None,
                    "denominator": None,
                    "losing_cell_count": 0,
                    "absence_claimable": False,
                }
            )
            continue

        # Anti-replay checks on evidence_record.
        if ev["default_name"] != fr["default_name"]:
            raise RegimeDefaultsFailure(
                "cross_default_replay",
                f"flip {fid!r} evidence default_name {ev['default_name']!r} != {fr['default_name']!r}",
            )
        if _regime_tuple(ev["regime"]) != _regime_tuple(fr["regime"]):
            raise RegimeDefaultsFailure(
                "cross_regime_replay",
                f"flip {fid!r} evidence regime {ev['regime']!r} != target regime {fr['regime']!r}",
            )
        if ev["proposed_value"] != fr["proposed_value"]:
            raise RegimeDefaultsFailure(
                "value_mismatch",
                f"flip {fid!r} evidence proposed_value {ev['proposed_value']!r} != {fr['proposed_value']!r}",
            )
        if eff_surface != "unknown" and ev["source_surface"] is not None and ev["source_surface"] != eff_surface:
            raise RegimeDefaultsFailure(
                "cross_surface_replay",
                f"flip {fid!r} evidence bound to surface {ev['source_surface']!r}, cannot replay on {eff_surface!r}",
            )
        if eff_fleet != "unknown" and ev["fleet_id"] is not None and ev["fleet_id"] != eff_fleet:
            raise RegimeDefaultsFailure(
                "cross_fleet_replay",
                f"flip {fid!r} evidence bound to fleet {ev['fleet_id']!r}, cannot replay on {eff_fleet!r}",
            )
        if eff_cap is not None and ev["capability_id"] is not None and ev["capability_id"] != eff_cap:
            raise RegimeDefaultsFailure(
                "cross_capability_replay",
                f"flip {fid!r} evidence bound to capability {ev['capability_id']!r}, cannot replay on {eff_cap!r}",
            )

        ev_age = (as_of_dt - ev["_recorded_dt"]).total_seconds()
        if ev_age < -MAX_FUTURE_SKEW_SECONDS:
            raise RegimeDefaultsFailure(
                "future_timestamp",
                f"flip {fid!r} evidence recorded_at_utc {ev['recorded_at_utc']!r} exceeds as_of_utc",
            )
        ev_stale = ev_age > eff_policy["max_evidence_age_seconds"] or (
            prior_dt is not None and ev["_recorded_dt"] <= prior_dt
        )
        ev_has_shape = (
            bool(ev.get("evidence_seal_present"))
            and ev["measured_delta"] is not None
            and ev["delta_interval"] is not None
            and ev["sample_size"] is not None
            and ev["denominator"] is not None
        )

        if ev_stale:
            f_verdict = "refused_stale_evidence"
            f_reason = "evidence_stale_or_not_newer_than_prior_entry"
            flipped = False
            any_flip_refused = True
            reasons.append("stale_flip_evidence_refused")
        elif not ev_has_shape:
            f_verdict = "refused_no_evidence"
            f_reason = "evidence_missing_denominator_or_interval"
            flipped = False
            any_flip_refused = True
            reasons.append("incomplete_flip_evidence_refused")
        elif ev["measured_delta"] < 0.0 or ev["delta_interval"]["upper"] < 0.0:
            f_verdict = "refused_harmful_evidence"
            f_reason = "evidence_measures_negative_delta_harmful"
            flipped = False
            any_flip_refused = True
            reasons.append("harmful_flip_evidence_refused")
        elif (
            ev["denominator"] < eff_policy["min_cases"]
            or ev["delta_interval"]["lower"] < eff_policy["min_delta_lower_bound"]
        ):
            f_verdict = "refused_below_floor"
            f_reason = "evidence_below_min_cases_or_interval_lower_bound"
            flipped = False
            any_flip_refused = True
            reasons.append("below_floor_flip_evidence_refused")
        else:
            f_verdict = "flipped_with_evidence"
            f_reason = "evidence_meets_floors_exact_regime"
            flipped = True
            reasons.append("flip_approved_with_evidence")

        for lbl_cand in (fr["declared_label"], ev["declared_label"]):
            if lbl_cand is not None and lbl_cand.lower() in FAVOURABLE_LABELS and not flipped:
                contradictions.append(f"flip:{fid}:favourable_label_{lbl_cand}_contradicts_{f_verdict}")

        flip_results.append(
            {
                "flip_id": fid,
                "default_name": fr["default_name"],
                "regime": dict(fr["regime"]),
                "proposed_value": fr["proposed_value"],
                "flip_verdict": f_verdict,
                "flipped": flipped,
                "measured": ev_has_shape,
                "unmeasured_override": False,
                "override_reason": fr["override_reason"],
                "reason": f_reason,
                "evidence_id": ev["evidence_id"],
                "measured_delta": ev["measured_delta"],
                "delta_interval": dict(ev["delta_interval"]) if ev["delta_interval"] is not None else None,
                "denominator": ev["denominator"],
                "losing_cell_count": len(ev["losing_cells"]),
                "absence_claimable": False,
            }
        )

    # Derive overall verdict strictly from shape (never fabricated measured_applied).
    if eff_target_default is None and flip_results:
        if any_flip_refused:
            verdict = "refused"
        elif any(f["flip_verdict"] == "recorded_unmeasured_override" for f in flip_results):
            verdict = "partial"
        else:
            verdict = "measured_applied"
    elif any_flip_refused and res_verdict == "measured_applied":
        verdict = "partial"
    else:
        verdict = res_verdict

    if eff_scope is not None and eff_scope.lower() in FLEET_WHOLE_SCOPES:
        contradictions.append("subset_presented_as_fleet_whole")
    if eff_label is not None and eff_label.lower() in FAVOURABLE_LABELS:
        if verdict != "measured_applied" or any_flip_refused or stale_count > 0 or unmeasured_count > 0:
            contradictions.append(f"case:{eff_case}:favourable_label_{eff_label}_contradicts_{verdict}")

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "case_id": eff_case,
        "surface": eff_surface,
        "fleet_id": eff_fleet,
        "capability_id": eff_cap,
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "verdict": verdict,
        "reasons": sorted(set(reasons)),
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": bool(contradictions),
        "declared_label": eff_label,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "entry_count": len(entry_audits),
        "measured_entry_count": measured_count,
        "unmeasured_entry_count": unmeasured_count,
        "harmful_entry_count": harmful_count,
        "stale_entry_count": stale_count,
        "total_losing_cells": total_losing,
        "entry_audits": entry_audits,
        "resolution": resolution,
        "flip_results": flip_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(REGIME_DEFAULTS_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    """Verify seal, schema, strict types, counts, harmful-off, unknown-conservative, and verdict invariants."""
    if not isinstance(report, Mapping):
        raise RegimeDefaultsFailure("type_error", "report must be a mapping")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise RegimeDefaultsFailure("missing_report_fields", f"Evaluation report missing required field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise RegimeDefaultsFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")
    if report["absence_claimable"] is not False:
        raise RegimeDefaultsFailure("absence_claim_violation", "report.absence_claimable must be strictly false")
    if report["seals_are_unkeyed_tamper_evidence"] is not True:
        raise RegimeDefaultsFailure("seal_declaration_violation", "seals_are_unkeyed_tamper_evidence must be strictly true")
    if report["records_are_claims_not_attestation"] is not True:
        raise RegimeDefaultsFailure("claim_declaration_violation", "records_are_claims_not_attestation must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise RegimeDefaultsFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise RegimeDefaultsFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise RegimeDefaultsFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")

    eff_policy = validate_policy(report["policy"])

    audits = report["entry_audits"]
    if not isinstance(audits, list) or len(audits) != report["entry_count"]:
        raise RegimeDefaultsFailure("rederivation_mismatch", "entry_count != len(entry_audits)")

    m_cnt = u_cnt = h_cnt = s_cnt = lc_sum = 0
    audit_by_id: dict[str, Mapping[str, Any]] = {}
    for a in audits:
        if not isinstance(a, Mapping):
            raise RegimeDefaultsFailure("type_error", "entry_audits item must be an object")
        if a.get("absence_claimable") is not False:
            raise RegimeDefaultsFailure("absence_claim_violation", "entry_audit.absence_claimable must be false")
        aid = a.get("entry_id")
        if not isinstance(aid, str) or not aid:
            raise RegimeDefaultsFailure("rederivation_mismatch", "entry_audit missing valid entry_id")
        if aid in audit_by_id:
            raise RegimeDefaultsFailure("rederivation_mismatch", f"Duplicate entry_id in entry_audits: {aid!r}")
        audit_by_id[aid] = a

        a_md = a.get("measured_delta")
        a_di = a.get("delta_interval")
        a_ss = a.get("sample_size")
        a_den = a.get("denominator")
        if a_ss is not None and not _is_strict_int(a_ss):
            raise RegimeDefaultsFailure("rederivation_mismatch", "entry_audit.sample_size must be strict int or null")
        if a_den is not None and not _is_strict_int(a_den):
            raise RegimeDefaultsFailure("rederivation_mismatch", "entry_audit.denominator must be strict int or null")
        if a_ss is not None and a_den is not None and a_ss > a_den:
            raise RegimeDefaultsFailure("rederivation_mismatch", "entry_audit sample_size > denominator")
        if a_md is not None and (isinstance(a_md, bool) or not isinstance(a_md, (int, float)) or not math.isfinite(a_md)):
            raise RegimeDefaultsFailure("rederivation_mismatch", "entry_audit.measured_delta must be finite number or null")
        if a_di is not None:
            v_di = _validate_interval(a_di, f"entry_audits[{aid}].delta_interval")
            if v_di is not None and a_md is not None and not (v_di["lower"] <= float(a_md) <= v_di["upper"]):
                raise RegimeDefaultsFailure("rederivation_mismatch", f"entry_audit {aid!r} measured_delta outside delta_interval")

        st = a.get("shape_status")
        if st == "measured":
            m_cnt += 1
            if a.get("entry_seal_present") is not True:
                raise RegimeDefaultsFailure("rederivation_mismatch", "measured entry requires entry_seal_present=True")
            if a.get("harmful_in_regime") is True:
                raise RegimeDefaultsFailure("rederivation_mismatch", "harmful entry cannot have shape_status='measured'")
            if a_den is None or a_di is None or a_md is None or a_ss is None:
                raise RegimeDefaultsFailure("rederivation_mismatch", "measured entry requires measured_delta, sample_size, denominator, and delta_interval")
            if a.get("stale") is True:
                raise RegimeDefaultsFailure("rederivation_mismatch", "stale entry cannot have shape_status='measured'")
            if float(a_md) < 0.0 or float(a_di["upper"]) < 0.0:
                raise RegimeDefaultsFailure("rederivation_mismatch", "measured entry cannot have negative delta/upper")
            if a_den < eff_policy["min_cases"] or float(a_di["lower"]) < eff_policy["min_delta_lower_bound"]:
                raise RegimeDefaultsFailure("rederivation_mismatch", "measured entry violates policy floors")
            if a.get("effective_value") != a.get("declared_value"):
                raise RegimeDefaultsFailure("rederivation_mismatch", "measured entry effective_value must match declared_value")
        elif st in ("unmeasured", "below_floor_unmeasured"):
            u_cnt += 1
            if a.get("effective_value") != a.get("conservative_value"):
                raise RegimeDefaultsFailure("rederivation_mismatch", "unmeasured entry must resolve to conservative_value")
        elif st == "harmful_off":
            h_cnt += 1
            if a.get("effective_value") != a.get("conservative_value"):
                raise RegimeDefaultsFailure("rederivation_mismatch", "harmful_off entry must resolve to conservative_value")
            if a.get("harmful_in_regime") is not True:
                raise RegimeDefaultsFailure("rederivation_mismatch", "harmful_off entry must set harmful_in_regime=True")
        elif st == "stale":
            s_cnt += 1
            if a.get("effective_value") != a.get("conservative_value"):
                raise RegimeDefaultsFailure("rederivation_mismatch", "stale entry must resolve to conservative_value")
        else:
            raise RegimeDefaultsFailure("rederivation_mismatch", f"Invalid entry shape_status: {st!r}")
        lcells = a.get("losing_cells")
        if not isinstance(lcells, list) or len(lcells) != a.get("losing_cell_count"):
            raise RegimeDefaultsFailure("rederivation_mismatch", "losing_cell_count != len(losing_cells)")
        c_cnt = a.get("cell_count")
        if not _is_strict_int(c_cnt) or len(lcells) > c_cnt:
            raise RegimeDefaultsFailure("rederivation_mismatch", "entry_audit losing_cell_count exceeds cell_count")
        lc_sum += len(lcells)

    if (
        m_cnt != report["measured_entry_count"]
        or u_cnt != report["unmeasured_entry_count"]
        or h_cnt != report["harmful_entry_count"]
        or s_cnt != report["stale_entry_count"]
        or lc_sum != report["total_losing_cells"]
    ):
        raise RegimeDefaultsFailure("rederivation_mismatch", "Top-level entry/losing-cell counts disagree with entry_audits")

    res = report["resolution"]
    if not isinstance(res, Mapping) or res.get("absence_claimable") is not False:
        raise RegimeDefaultsFailure("absence_claim_violation", "resolution invalid or absence_claimable != false")
    if res.get("nearest_regime_used") is not False:
        raise RegimeDefaultsFailure("nearest_regime_violation", "nearest_regime_used must be strictly false")

    matched_id = res.get("matched_entry_id")
    if matched_id is None:
        if res.get("regime_status") != "unknown":
            raise RegimeDefaultsFailure("rederivation_mismatch", "resolution without matched_entry_id must have regime_status='unknown'")
        if any(res.get(k) is not None for k in ("measured_delta", "delta_interval", "sample_size", "denominator")):
            raise RegimeDefaultsFailure("rederivation_mismatch", "unmatched resolution cannot carry measured_delta/delta_interval/sample_size/denominator")
        if res.get("losing_cells") != []:
            raise RegimeDefaultsFailure("rederivation_mismatch", "unmatched resolution cannot carry losing_cells")
        if res.get("conservative_fallback_used") is not True:
            raise RegimeDefaultsFailure("rederivation_mismatch", "unmatched resolution must set conservative_fallback_used=True")
        if res.get("regression_attached") is not False:
            raise RegimeDefaultsFailure("rederivation_mismatch", "unmatched resolution cannot set regression_attached=True")
    else:
        if not isinstance(matched_id, str) or matched_id not in audit_by_id:
            raise RegimeDefaultsFailure("rederivation_mismatch", f"resolution.matched_entry_id {matched_id!r} not found in entry_audits")
        aud = audit_by_id[matched_id]
        for rkey, akey in (
            ("default_name", "default_name"),
            ("target_regime", "regime"),
            ("resolved_value", "effective_value"),
            ("regression_attached", "regression_attached"),
            ("measured_delta", "measured_delta"),
            ("delta_interval", "delta_interval"),
            ("sample_size", "sample_size"),
            ("denominator", "denominator"),
            ("losing_cells", "losing_cells"),
        ):
            if res.get(rkey) != aud.get(akey):
                raise RegimeDefaultsFailure(
                    "rederivation_mismatch",
                    f"resolution.{rkey} disagrees with matched entry_audit[{matched_id!r}].{akey}",
                )
        expected_status_map = {
            "measured": ("exact_match", False),
            "harmful_off": ("exact_match_harmful", True),
            "stale": ("exact_match_stale", True),
            "unmeasured": ("exact_match_unmeasured", True),
            "below_floor_unmeasured": ("exact_match_unmeasured", True),
        }
        exp_reg_status, exp_cons = expected_status_map[aud["shape_status"]]
        if res.get("regime_status") != exp_reg_status:
            raise RegimeDefaultsFailure(
                "rederivation_mismatch",
                f"resolution.regime_status {res.get('regime_status')!r} != {exp_reg_status!r} for shape_status {aud['shape_status']!r}",
            )
        if res.get("conservative_fallback_used") is not exp_cons:
            raise RegimeDefaultsFailure(
                "rederivation_mismatch",
                f"resolution.conservative_fallback_used must be {exp_cons!r} for shape_status {aud['shape_status']!r}",
            )
        if aud["shape_status"] != "measured" and verdict == "measured_applied":
            raise RegimeDefaultsFailure(
                "rederivation_mismatch",
                f"resolution with shape_status={aud['shape_status']!r} cannot read verdict='measured_applied'",
            )

    if res.get("regime_status") == "unknown" and verdict == "measured_applied":
        if not report["flip_results"] or any(f.get("flipped") is not True for f in report["flip_results"]):
            raise RegimeDefaultsFailure("rederivation_mismatch", "unknown regime cannot read verdict='measured_applied'")
    if res.get("regression_attached") is True and verdict == "measured_applied":
        raise RegimeDefaultsFailure("rederivation_mismatch", "harmful regression-attached resolution cannot read 'measured_applied'")

    flips = report["flip_results"]
    if not isinstance(flips, list):
        raise RegimeDefaultsFailure("type_error", "flip_results must be a list")
    for f in flips:
        if not isinstance(f, Mapping) or f.get("absence_claimable") is not False:
            raise RegimeDefaultsFailure("absence_claim_violation", "flip_result invalid or absence_claimable != false")
        fv = f.get("flip_verdict")
        if fv not in FLIP_VERDICTS:
            raise RegimeDefaultsFailure("rederivation_mismatch", f"Invalid flip_verdict: {fv!r}")
        if fv == "flipped_with_evidence" and (f.get("flipped") is not True or f.get("measured") is not True):
            raise RegimeDefaultsFailure("rederivation_mismatch", "flipped_with_evidence requires flipped=True and measured=True")
        if fv != "flipped_with_evidence" and f.get("flipped") is True:
            raise RegimeDefaultsFailure("rederivation_mismatch", f"Non-approved flip_verdict {fv!r} cannot set flipped=True")


def verify_evaluation_receipt(
    report: Mapping[str, Any],
    *,
    case_id: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    capability_id: str | None = None,
    as_of_utc: str | None = None,
    entries: Sequence[Mapping[str, Any]] | None = None,
    target_default: str | None = None,
    target_regime: Mapping[str, Any] | None = None,
    conservative_fallback: bool | int | float | str | None = None,
    flip_requests: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, internal consistency, anti-replay bindings, and full source re-derivation.

    When no source records (``entries``, ``flip_requests``, ``target_regime``)
    are supplied, verifies seal + internal invariants + explicit replay bindings
    and returns ``verified=False, verdict="unknown"`` rather than raising on
    honest reports.
    """
    _verify_report_internal_consistency(report)
    source_supplied = any(x is not None for x in (entries, flip_requests, target_regime, target_default))

    if not source_supplied:
        if case_id is not None and report["case_id"] != case_id:
            raise RegimeDefaultsFailure("replay_mismatch", f"case_id mismatch: {report['case_id']!r} != {case_id!r}")
        if surface is not None and report["surface"] != surface:
            raise RegimeDefaultsFailure("replay_mismatch", f"surface mismatch: {report['surface']!r} != {surface!r}")
        if fleet_id is not None and report["fleet_id"] != fleet_id:
            raise RegimeDefaultsFailure("replay_mismatch", f"fleet_id mismatch: {report['fleet_id']!r} != {fleet_id!r}")
        if capability_id is not None and report["capability_id"] != capability_id:
            raise RegimeDefaultsFailure(
                "replay_mismatch", f"capability_id mismatch: {report['capability_id']!r} != {capability_id!r}"
            )
        if as_of_utc is not None and report["as_of_utc"] != as_of_utc:
            raise RegimeDefaultsFailure("replay_mismatch", f"as_of_utc mismatch: {report['as_of_utc']!r} != {as_of_utc!r}")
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

    eff_surface = surface if surface is not None else "generic_fixture"
    eff_fleet = fleet_id if fleet_id is not None else "fleet-default"
    exp_case = case_id if case_id is not None else "unnamed-case"

    if report["case_id"] != exp_case:
        raise RegimeDefaultsFailure("replay_mismatch", f"case_id mismatch: {report['case_id']!r} != {exp_case!r}")
    if report["surface"] != eff_surface:
        raise RegimeDefaultsFailure("replay_mismatch", f"surface mismatch: {report['surface']!r} != {eff_surface!r}")
    if report["fleet_id"] != eff_fleet:
        raise RegimeDefaultsFailure("replay_mismatch", f"fleet_id mismatch: {report['fleet_id']!r} != {eff_fleet!r}")
    if report["capability_id"] != capability_id:
        raise RegimeDefaultsFailure(
            "replay_mismatch", f"capability_id mismatch: {report['capability_id']!r} != {capability_id!r}"
        )
    if report["as_of_utc"] != as_of_utc:
        raise RegimeDefaultsFailure("replay_mismatch", f"as_of_utc mismatch: {report['as_of_utc']!r} != {as_of_utc!r}")

    rederived = evaluate_regime_defaults(
        case_id=case_id,
        surface=eff_surface,
        fleet_id=eff_fleet,
        capability_id=capability_id,
        as_of_utc=as_of_utc,
        entries=entries,
        target_default=target_default,
        target_regime=target_regime,
        conservative_fallback=conservative_fallback,
        flip_requests=flip_requests,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise RegimeDefaultsFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed evaluation report disagrees with re-derived verdicts/counts from source records",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def export_regime_defaults_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + internal invariants (and source re-derivation when supplied) before KG export.

    Never raises raw ``KeyError`` on missing seal or malformed report; raises
    ``RegimeDefaultsFailure`` on forged, missing-seal, or inconsistent records.
    """
    _verify_report_internal_consistency(report)
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise RegimeDefaultsFailure("type_error", "verify_source must be a mapping or null")
        verify_evaluation_receipt(report, **verify_source)
        export_verification = "source_rederived"
    else:
        export_verification = "seal_and_shape_only_not_source_rederived"

    subj = str(report["evaluation_seal"])
    prov = f"regime_defaults:{report['case_id']}"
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

    _add(subj, "regime_defaults_case_id", str(report["case_id"]))
    _add(subj, "regime_defaults_surface", str(report["surface"]))
    _add(subj, "regime_defaults_verdict", str(report["verdict"]))
    _add(subj, "regime_defaults_export_verification", export_verification)
    _add(subj, "regime_defaults_entry_count", str(report["entry_count"]))
    _add(subj, "regime_defaults_measured_entry_count", str(report["measured_entry_count"]))
    _add(subj, "regime_defaults_unmeasured_entry_count", str(report["unmeasured_entry_count"]))
    _add(subj, "regime_defaults_harmful_entry_count", str(report["harmful_entry_count"]))
    _add(subj, "regime_defaults_stale_entry_count", str(report["stale_entry_count"]))
    _add(subj, "regime_defaults_total_losing_cells", str(report["total_losing_cells"]))
    _add(subj, "regime_defaults_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "regime_defaults_contradiction_count", str(len(report["contradictions"])))
    for contra in report["contradictions"]:
        _add(subj, "regime_defaults_contradiction", str(contra))
    _add(subj, "regime_defaults_absence_claimable", "false")

    res = report["resolution"]
    rsubj = f"{subj}:resolution"
    _add(rsubj, "default_name", "none" if res["default_name"] is None else str(res["default_name"]))
    _add(rsubj, "regime_status", str(res["regime_status"]))
    _add(rsubj, "resolved_value", "null" if res["resolved_value"] is None else str(res["resolved_value"]))
    _add(rsubj, "conservative_fallback_used", str(bool(res["conservative_fallback_used"])).lower())
    _add(rsubj, "regression_attached", str(bool(res["regression_attached"])).lower())
    for rk in REGIME_KEYS:
        rv = res["target_regime"].get(rk)
        _add(rsubj, f"target_regime_{rk}", "unknown" if rv is None else str(rv))
    _add(rsubj, "measured_delta", "unknown" if res["measured_delta"] is None else str(res["measured_delta"]))
    _add(rsubj, "denominator", "unknown" if res["denominator"] is None else str(res["denominator"]))
    _add(rsubj, "losing_cell_count", str(len(res["losing_cells"])))
    _add(rsubj, "resolution_absence_claimable", "false")

    for a in report["entry_audits"]:
        esubj = f"{subj}:entry:{a['entry_id']}"
        _add(esubj, "entry_default_name", str(a["default_name"]))
        _add(esubj, "entry_shape_status", str(a["shape_status"]))
        _add(esubj, "entry_effective_value", str(a["effective_value"]))
        _add(esubj, "entry_harmful_in_regime", str(bool(a["harmful_in_regime"])).lower())
        for rk in REGIME_KEYS:
            rv = a["regime"].get(rk)
            _add(esubj, f"entry_regime_{rk}", "unknown" if rv is None else str(rv))
        _add(esubj, "entry_measured_delta", "unknown" if a["measured_delta"] is None else str(a["measured_delta"]))
        if a["delta_interval"] is not None:
            _add(esubj, "entry_delta_interval_lower", str(a["delta_interval"]["lower"]))
            _add(esubj, "entry_delta_interval_upper", str(a["delta_interval"]["upper"]))
        else:
            _add(esubj, "entry_delta_interval_lower", "unknown")
            _add(esubj, "entry_delta_interval_upper", "unknown")
        _add(esubj, "entry_sample_size", "unknown" if a["sample_size"] is None else str(a["sample_size"]))
        _add(esubj, "entry_denominator", "unknown" if a["denominator"] is None else str(a["denominator"]))
        _add(esubj, "entry_losing_cell_count", str(a["losing_cell_count"]))
        _add(esubj, "entry_absence_claimable", "false")

    for f in report["flip_results"]:
        fsubj = f"{subj}:flip:{f['flip_id']}"
        _add(fsubj, "flip_default_name", str(f["default_name"]))
        _add(fsubj, "flip_verdict", str(f["flip_verdict"]))
        _add(fsubj, "flip_applied", str(bool(f["flipped"])).lower())
        _add(fsubj, "flip_measured", str(bool(f["measured"])).lower())
        _add(fsubj, "flip_unmeasured_override", str(bool(f["unmeasured_override"])).lower())
        _add(fsubj, "flip_denominator", "unknown" if f["denominator"] is None else str(f["denominator"]))
        _add(fsubj, "flip_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": subj,
        "triple_count": len(triples),
        "absence_claimable": False,
        "triples": triples,
    }


def project_to_residency_adaptation_default(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified regime-defaults report to ``_compose.residency_planner`` adaptation_mode."""
    _verify_report_internal_consistency(report)
    res = report["resolution"]
    raw_val = res["resolved_value"]
    eff_mode = raw_val if raw_val in ("off", "on") else "off"
    return {
        "schema": "regime_defaults.residency_adaptation_projection/1",
        "case_id": report["case_id"],
        "verdict": report["verdict"],
        "regime_status": res["regime_status"],
        "effective_adaptation_mode": eff_mode,
        "conservative_fallback_used": res["conservative_fallback_used"] or eff_mode == "off",
        "regression_attached": res["regression_attached"],
        "measured_delta": res["measured_delta"],
        "denominator": res["denominator"],
        "losing_cell_count": len(res["losing_cells"]),
        "contradictions": list(report["contradictions"]),
        "absence_claimable": False,
    }


def project_to_injection_shield_ttl_default(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified regime-defaults report to ``_compose.injection_shield`` freshness_ttl_seconds."""
    _verify_report_internal_consistency(report)
    res = report["resolution"]
    raw_val = res["resolved_value"]
    eff_ttl = raw_val if (_is_strict_int(raw_val) and 60 <= raw_val <= 31_536_000) else 3600
    return {
        "schema": "regime_defaults.injection_shield_ttl_projection/1",
        "case_id": report["case_id"],
        "verdict": report["verdict"],
        "regime_status": res["regime_status"],
        "effective_freshness_ttl_seconds": eff_ttl,
        "conservative_fallback_used": res["conservative_fallback_used"] or eff_ttl == 3600,
        "regression_attached": res["regression_attached"],
        "measured_delta": res["measured_delta"],
        "denominator": res["denominator"],
        "losing_cell_count": len(res["losing_cells"]),
        "contradictions": list(report["contradictions"]),
        "absence_claimable": False,
    }
