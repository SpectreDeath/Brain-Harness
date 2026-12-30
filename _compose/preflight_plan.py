"""Preflight plan + per-surface connect check with pre-spend refusal (Strata #7).

Concept mined from ``Niko1221/Strata`` (``strata-mining-2026-12-26.md`` #7):
- Independent pure-stdlib implementation; no code copied, no new dependencies,
  no engine adopted. All recipe steps, resource bounds, connect check records,
  actuals, and policies are parsed strictly as inert JSON data and are NEVER
  executed.
- Dry-run plan totals all five bounded dimensions (``cap_pct``,
  ``context_tokens``, ``disk_bytes``, ``time_seconds``, ``steps``) strictly
  from declared per-step costs. Caller-supplied totals are rejected outright.
  Unknown/missing/null cost on any step reads ``unknown`` (never ``0``) and
  blocks sufficiency.
- Refusal before spend: whenever any bounded dimension is insufficient or
  unknown (where bound is required), or any referenced surface is unprobed,
  stale, or failed its connect check, ``proceed_allowed`` is ``False``,
  ``pre_spend_refused`` is ``True``, and a sealed ``refusal_record``
  (``pfref:``) is emitted with derived totals, bounds, and explicit denominator.
- Per-surface connect check records exact ``executor_version`` as a claim
  (``version_is_claim_not_attestation=True``), ``probe_mode``
  (``offline_fixture`` or ``declared_live_bounds``), one representative task
  probe, and one representative tool probe. Unprobed surfaces read ``unknown``
  and are never assumed working.
- Plan-vs-actual reconciliation derives variance (``actual - planned``) and
  overrun flags per step and per dimension after a run, surfacing structured
  scorecard signals without coercing unknown actuals to ``0``.
- Shape over label: favourable labels (``sufficient``, ``clean``, ``verified``,
  ``full``, ``latest``, ``safe``, ``ready``, ``working``) contradicted by shape
  are decided strictly by shape with contradictions named.
- Policy floors block unknown keys at every level (including
  ``skip_preflight``, ``assume_sufficient``, ``ignore_unknown_cost``,
  ``ignore_unprobed``, ``bypass_preflight``); ``policy=None`` uses bounded
  defaults; null policy fields and strict-type violations block.
- Unkeyed SHA-256 seals (``pfchk:``, ``pfref:``, ``pfrec:``, ``pfpln:``) are
  tamper-evident checksums against accidental edits and inconsistent re-seals,
  not keyed cryptographic signatures. Every no-source surface (``verify``,
  KG export, all projections, and ``authorize_post_preflight_execution``)
  cross-checks totals, dimension audits, denominator, connect checks,
  refusal record, reconciliation, and verdict against per-step/per-surface
  records.
- ``absence_claimable`` is strictly ``False`` on every verdict, audit, refusal
  record, reconciliation record, projection, and KG triple.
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

POLICY_SCHEMA = "preflight_plan.policy/1"
CONNECT_CHECK_SCHEMA = "preflight_plan.connect_check/1"
EVALUATION_SCHEMA = "preflight_plan.evaluation/1"
REFUSAL_SCHEMA = "preflight_plan.refusal/1"
RECONCILIATION_SCHEMA = "preflight_plan.reconciliation/1"
KG_TRIPLES_SCHEMA = "preflight_plan.kg_triples/1"

CHECK_SEAL_PREFIX = "pfchk:"
REFUSAL_SEAL_PREFIX = "pfref:"
RECONCILIATION_SEAL_PREFIX = "pfrec:"
EVALUATION_SEAL_PREFIX = "pfpln:"

RESOURCE_DIMENSIONS: tuple[str, ...] = (
    "cap_pct",
    "context_tokens",
    "disk_bytes",
    "time_seconds",
    "steps",
)

DIMENSION_CEILINGS: dict[str, int] = {
    "cap_pct": 100,
    "context_tokens": 100_000_000,
    "disk_bytes": 100_000_000_000,
    "time_seconds": 86_400,
    "steps": 100_000,
}

POLICY_CAP_FIELD_BY_DIM: dict[str, str] = {
    "cap_pct": "max_cap_pct_cap",
    "context_tokens": "max_tokens_cap",
    "disk_bytes": "max_disk_bytes_cap",
    "time_seconds": "max_time_seconds_cap",
    "steps": "max_steps_cap",
}

DIMENSION_STATUSES: tuple[str, ...] = (
    "sufficient",
    "insufficient",
    "unknown_cost",
    "missing_bound",
    "unknown_cost_and_bound",
)

PROBE_STATUSES: tuple[str, ...] = ("pass", "fail", "unknown", "unprobed")
PROBE_MODES: tuple[str, ...] = ("offline_fixture", "declared_live_bounds")

CONNECT_STATUSES: tuple[str, ...] = (
    "connected_verified_offline",
    "connected_declared_bounds",
    "failed_probe",
    "unknown_unprobed",
    "unknown_unsealed",
    "unknown_missing_field",
    "unknown_missing_checked_at",
    "unknown_stale_probe",
    "unknown_incomplete_probe",
)

VERDICTS: tuple[str, ...] = (
    "sufficient",
    "refused_insufficient",
    "refused_unknown_cost",
    "refused_surface_unprobed",
    "refused_surface_failed",
    "refused_multiple",
    "incomplete",
)

WIRED_SURFACES: tuple[str, ...] = (
    "budget_ledger",
    "capability_contracts",
    "probe_certify",
)
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_model_gateway_preflight",
    "live_mcp_connect_probe",
    "live_cloud_quota_api",
    "live_disk_statvfs_probe",
)
VALID_SURFACES: tuple[str, ...] = WIRED_SURFACES + ("generic_fixture",)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "sufficient",
        "ready",
        "working",
        "passing",
        "complete",
        "connected",
        "ok",
    }
)
FLEET_WHOLE_SCOPES: frozenset[str] = frozenset(
    {
        "fleet",
        "whole",
        "whole_fleet",
        "all_surfaces",
        "all_agents",
        "full",
        "fleet_wide",
    }
)

PREFLIGHT_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (pfchk:/pfref:/pfrec:/pfpln:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal / identity relabel remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Executor/surface versions, declared step costs, and offline probe records are provenance claims, not live runtime attestation (records_are_claims_not_attestation=true, version_is_claim_not_attestation=true).",
    "Unknown or missing cost on any required dimension reads unknown (never 0) and blocks sufficiency; unprobed or stale surfaces read unknown (never assumed working).",
    "absence_claimable is strictly false on every verdict, audit, refusal record, reconciliation record, projection, and KG triple; a sufficient plan never guarantees no unrecorded spend or runtime failure occurs.",
    "Offline/fixture scope only; live_model_gateway_preflight, live_mcp_connect_probe, live_cloud_quota_api, and live_disk_statvfs_probe are de-scoped pending a live-probing and quota-API bounds decision.",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_CHECK_SEAL_RX = re.compile(r"^pfchk:[0-9a-f]{64}$")
_REFUSAL_SEAL_RX = re.compile(r"^pfref:[0-9a-f]{64}$")
_RECON_SEAL_RX = re.compile(r"^pfrec:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^pfpln:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_STEPS = 1_000
MAX_CHECKS = 500
MAX_CHECK_AGE_FLOOR = 60
MAX_CHECK_AGE_CEILING = 31_536_000

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "require_preflight": True,
    "allow_unknown_cost": False,
    "allow_unprobed_surface": False,
    "require_task_and_tool_probe": True,
    "require_all_dimensions_bounded": True,
    "max_check_age_seconds": 86_400,
    "max_cap_pct_cap": 100,
    "max_tokens_cap": 2_000_000,
    "max_disk_bytes_cap": 10_737_418_240,
    "max_time_seconds_cap": 3_600,
    "max_steps_cap": 1_000,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_STEP_KEYS: frozenset[str] = frozenset({"step_id", "surface", "costs", "declared_label", "capability_id"})
ALLOWED_ACTUAL_KEYS: frozenset[str] = frozenset({"step_id", "costs", "status"})
ALLOWED_CONNECT_CHECK_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "surface_id",
        "executor_version",
        "probe_mode",
        "task_probe_status",
        "tool_probe_status",
        "checked_at_utc",
        "declared_label",
        "fleet_id",
        "capability_id",
        "check_seal",
    }
)
ALLOWED_DIMENSION_KEYS: frozenset[str] = frozenset(RESOURCE_DIMENSIONS)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "plan_id",
        "recipe_id",
        "recipe_digest",
        "surface",
        "fleet_id",
        "capability_id",
        "as_of_utc",
        "policy",
        "verdict",
        "proceed_allowed",
        "pre_spend_refused",
        "spend_incurred",
        "refusal_reasons",
        "contradictions",
        "label_contradicts_shape",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
        "bounds",
        "planned_totals",
        "dimension_audits",
        "denominator",
        "step_audits",
        "surface_audits",
        "refusal_record",
        "reconciliation",
        "wired_surfaces",
        "de_scoped_surfaces",
        "unwired_surfaces_status",
        "limitations",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "version_is_claim_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)


class PreflightPlanFailure(ValueError):
    """Fail-closed error for invalid schema, policy floor, seal, type, or bypass violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise PreflightPlanFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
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
        raise PreflightPlanFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise PreflightPlanFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise PreflightPlanFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise PreflightPlanFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise PreflightPlanFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except PreflightPlanFailure:
        raise
    except Exception as exc:
        raise PreflightPlanFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int) -> int:
    if not _is_strict_int(val):
        raise PreflightPlanFailure("type_error", f"{field} must be a strict int (got {type(val).__name__})")
    if val < lo or val > hi:
        raise PreflightPlanFailure("out_of_bounds", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise PreflightPlanFailure("type_error", f"{field} must be a strict bool (got {type(val).__name__})")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise PreflightPlanFailure(
            "invalid_identifier",
            f"{field} must match strict ASCII identifier pattern (no homoglyphs/whitespace/control chars)",
        )
    return val


def _check_label_opt(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str) or not val.strip() or len(val) > 128:
        raise PreflightPlanFailure("type_error", f"{field} must be a non-empty str (<=128 chars) or null")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise PreflightPlanFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _check_digest(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _DIGEST_RX.match(val):
        raise PreflightPlanFailure("invalid_hash", f"{field} must match 'sha256:<64 lowercase hex>'")
    return val


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise PreflightPlanFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise PreflightPlanFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy uses bounded defaults; unknown keys and weakened floors block."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise PreflightPlanFailure("type_error", "policy must be an object or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise PreflightPlanFailure("unknown_policy_key", f"Unknown policy key(s) blocked: {unknown}")
    for k, v in policy.items():
        if v is None:
            raise PreflightPlanFailure("null_policy_field", f"policy.{k} cannot be null (cannot weaken bounded defaults)")
    schema = policy.get("schema", POLICY_SCHEMA)
    if schema != POLICY_SCHEMA:
        raise PreflightPlanFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    for bkey, required in (
        ("require_preflight", True),
        ("allow_unknown_cost", False),
        ("allow_unprobed_surface", False),
        ("require_task_and_tool_probe", True),
        ("require_all_dimensions_bounded", True),
    ):
        bval = _require_strict_bool(policy.get(bkey, required), f"policy.{bkey}")
        if bval is not required:
            raise PreflightPlanFailure(
                "policy_floor_violation",
                f"policy.{bkey} cannot be weakened to {bval!r} (required {required!r})",
            )

    max_age = _require_strict_int(
        policy.get("max_check_age_seconds", DEFAULT_POLICY["max_check_age_seconds"]),
        "policy.max_check_age_seconds",
        lo=MAX_CHECK_AGE_FLOOR,
        hi=MAX_CHECK_AGE_CEILING,
    )
    out: dict[str, Any] = {
        "schema": POLICY_SCHEMA,
        "require_preflight": True,
        "allow_unknown_cost": False,
        "allow_unprobed_surface": False,
        "require_task_and_tool_probe": True,
        "require_all_dimensions_bounded": True,
        "max_check_age_seconds": max_age,
    }
    for dim in RESOURCE_DIMENSIONS:
        ckey = POLICY_CAP_FIELD_BY_DIM[dim]
        out[ckey] = _require_strict_int(
            policy.get(ckey, DEFAULT_POLICY[ckey]),
            f"policy.{ckey}",
            lo=1,
            hi=DIMENSION_CEILINGS[dim],
        )
    return out


def compute_check_seal(check: Mapping[str, Any]) -> str:
    body = {k: v for k, v in check.items() if k != "check_seal"}
    return f"{CHECK_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_refusal_seal(refusal: Mapping[str, Any]) -> str:
    body = {k: v for k, v in refusal.items() if k != "refusal_seal"}
    return f"{REFUSAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_reconciliation_seal(recon: Mapping[str, Any]) -> str:
    body = {k: v for k, v in recon.items() if k != "reconciliation_seal"}
    return f"{RECONCILIATION_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVALUATION_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_recipe_digest(steps: Sequence[Mapping[str, Any]] | None) -> str:
    """Compute canonical SHA-256 digest binding a recipe's declared steps."""
    canonical_steps = list(steps) if steps is not None else []
    return f"sha256:{sha256_hex(canonical_json(canonical_steps))}"


def build_connect_check(
    *,
    surface_id: str,
    executor_version: str | None,
    probe_mode: str = "offline_fixture",
    task_probe_status: str = "unprobed",
    tool_probe_status: str = "unprobed",
    checked_at_utc: str | None = None,
    declared_label: str | None = None,
    fleet_id: str | None = "fleet-gov-1",
    capability_id: str | None = None,
) -> dict[str, Any]:
    """Construct and seal a canonical ``preflight_plan.connect_check/1`` record."""
    sid = _check_clean_id(surface_id, "surface_id")
    ver = _check_clean_id(executor_version, "executor_version") if executor_version is not None else None
    if not isinstance(probe_mode, str) or probe_mode not in PROBE_MODES:
        raise PreflightPlanFailure("invalid_probe_mode", f"probe_mode must be one of {PROBE_MODES}")
    if not isinstance(task_probe_status, str) or task_probe_status not in PROBE_STATUSES:
        raise PreflightPlanFailure("invalid_probe_status", f"task_probe_status must be one of {PROBE_STATUSES}")
    if not isinstance(tool_probe_status, str) or tool_probe_status not in PROBE_STATUSES:
        raise PreflightPlanFailure("invalid_probe_status", f"tool_probe_status must be one of {PROBE_STATUSES}")
    if checked_at_utc is not None:
        parse_iso_utc(checked_at_utc, "checked_at_utc")
    lbl = _check_label_opt(declared_label, "declared_label")
    flt = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    cap = _check_clean_id(capability_id, "capability_id") if capability_id is not None else None

    rec: dict[str, Any] = {
        "schema": CONNECT_CHECK_SCHEMA,
        "surface_id": sid,
        "executor_version": ver,
        "probe_mode": probe_mode,
        "task_probe_status": task_probe_status,
        "tool_probe_status": tool_probe_status,
        "checked_at_utc": checked_at_utc,
        "declared_label": lbl,
        "fleet_id": flt,
        "capability_id": cap,
    }
    rec["check_seal"] = compute_check_seal(rec)
    return rec


def _validate_bounds(bounds: Mapping[str, Any] | None, eff_policy: Mapping[str, Any]) -> dict[str, int | None]:
    if bounds is None:
        return {dim: None for dim in RESOURCE_DIMENSIONS}
    if not isinstance(bounds, Mapping):
        raise PreflightPlanFailure("type_error", "bounds must be an object or null")
    unknown = sorted(set(bounds.keys()) - ALLOWED_DIMENSION_KEYS)
    if unknown:
        raise PreflightPlanFailure("unknown_key", f"Unknown key(s) in bounds: {unknown}")
    out: dict[str, int | None] = {}
    for dim in RESOURCE_DIMENSIONS:
        val = bounds.get(dim)
        if val is None:
            out[dim] = None
        else:
            cap = eff_policy[POLICY_CAP_FIELD_BY_DIM[dim]]
            out[dim] = _require_strict_int(val, f"bounds.{dim}", lo=1, hi=cap)
    return out


def _validate_step_costs(raw_costs: Any, field: str, *, min_steps: int) -> dict[str, int | None]:
    if raw_costs is None:
        return {dim: None for dim in RESOURCE_DIMENSIONS}
    if not isinstance(raw_costs, Mapping):
        raise PreflightPlanFailure("type_error", f"{field} must be an object or null")
    unknown = sorted(set(raw_costs.keys()) - ALLOWED_DIMENSION_KEYS)
    if unknown:
        raise PreflightPlanFailure("unknown_key", f"Unknown key(s) in {field}: {unknown}")
    out: dict[str, int | None] = {}
    for dim in RESOURCE_DIMENSIONS:
        val = raw_costs.get(dim)
        if val is None:
            out[dim] = None
        else:
            lo = min_steps if dim == "steps" else 0
            out[dim] = _require_strict_int(val, f"{field}.{dim}", lo=lo, hi=DIMENSION_CEILINGS[dim])
    return out


def _validate_connect_check_raw(raw: Any, idx: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise PreflightPlanFailure("type_error", f"connect_checks[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_CONNECT_CHECK_KEYS)
    if unknown:
        raise PreflightPlanFailure("unknown_key", f"Unknown key(s) in connect_checks[{idx}]: {unknown}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != CONNECT_CHECK_SCHEMA:
        raise PreflightPlanFailure("invalid_schema", f"connect_checks[{idx}].schema must be {CONNECT_CHECK_SCHEMA!r}")
    if "surface_id" not in raw or raw["surface_id"] is None:
        raise PreflightPlanFailure("missing_field", f"connect_checks[{idx}] missing surface_id")

    seal_present = False
    if "check_seal" in raw and raw["check_seal"] is not None:
        seal = raw["check_seal"]
        if not isinstance(seal, str) or not _CHECK_SEAL_RX.match(seal):
            raise PreflightPlanFailure("invalid_check_seal", f"connect_checks[{idx}].check_seal malformed")
        if compute_check_seal(raw) != seal:
            raise PreflightPlanFailure("forged_check_seal", f"connect_checks[{idx}].check_seal mismatch against canonical body")
        seal_present = True

    sid = _check_clean_id(raw["surface_id"], f"connect_checks[{idx}].surface_id")
    ver = _check_clean_id(raw["executor_version"], f"connect_checks[{idx}].executor_version") if raw.get("executor_version") is not None else None
    pmode = raw.get("probe_mode", "offline_fixture")
    if not isinstance(pmode, str) or pmode not in PROBE_MODES:
        raise PreflightPlanFailure("invalid_probe_mode", f"connect_checks[{idx}].probe_mode invalid")
    t_st = raw.get("task_probe_status", "unprobed")
    tl_st = raw.get("tool_probe_status", "unprobed")
    if not isinstance(t_st, str) or t_st not in PROBE_STATUSES:
        raise PreflightPlanFailure("invalid_probe_status", f"connect_checks[{idx}].task_probe_status invalid")
    if not isinstance(tl_st, str) or tl_st not in PROBE_STATUSES:
        raise PreflightPlanFailure("invalid_probe_status", f"connect_checks[{idx}].tool_probe_status invalid")
    chk_dt = parse_iso_utc(raw["checked_at_utc"], f"connect_checks[{idx}].checked_at_utc") if raw.get("checked_at_utc") is not None else None
    lbl = _check_label_opt(raw.get("declared_label"), f"connect_checks[{idx}].declared_label")
    flt = _check_clean_id(raw["fleet_id"], f"connect_checks[{idx}].fleet_id") if raw.get("fleet_id") is not None else None
    cap = _check_clean_id(raw["capability_id"], f"connect_checks[{idx}].capability_id") if raw.get("capability_id") is not None else None

    return {
        "surface_id": sid,
        "executor_version": ver,
        "probe_mode": pmode,
        "task_probe_status": t_st,
        "tool_probe_status": tl_st,
        "checked_at_utc": raw.get("checked_at_utc"),
        "_checked_dt": chk_dt,
        "declared_label": lbl,
        "fleet_id": flt,
        "capability_id": cap,
        "seal_present": seal_present,
    }


def _derive_dimension_audit(dim: str, planned: int | None, bound: int | None) -> dict[str, Any]:
    if planned is None and bound is None:
        status = "unknown_cost_and_bound"
        ok = False
    elif planned is None:
        status = "unknown_cost"
        ok = False
    elif bound is None:
        status = "missing_bound"
        ok = False
    elif planned > bound:
        status = "insufficient"
        ok = False
    else:
        status = "sufficient"
        ok = True
    return {
        "dimension": dim,
        "planned_total": planned,
        "bound": bound,
        "headroom": (bound - planned) if (planned is not None and bound is not None) else None,
        "status": status,
        "sufficient": ok,
        "absence_claimable": False,
    }


def _derive_verdict_from_audits(
    *,
    dim_audits: Sequence[Mapping[str, Any]],
    surface_audits: Sequence[Mapping[str, Any]],
    step_count: int,
) -> tuple[str, list[str]]:
    if step_count == 0 or not surface_audits:
        return "incomplete", ["empty_steps_or_surfaces"]

    reasons: list[str] = []
    has_insuff = any(d["status"] == "insufficient" for d in dim_audits)
    has_unk_cost = any(d["status"] in ("unknown_cost", "missing_bound", "unknown_cost_and_bound") for d in dim_audits)
    has_surf_fail = any(s["connect_status"] == "failed_probe" for s in surface_audits)
    has_surf_unprobed = any(
        s["connect_status"] not in ("connected_verified_offline", "connected_declared_bounds", "failed_probe")
        for s in surface_audits
    )

    for d in dim_audits:
        if d["status"] == "insufficient":
            reasons.append(f"insufficient_{d['dimension']}")
        elif d["status"] == "unknown_cost":
            reasons.append(f"unknown_cost_{d['dimension']}")
        elif d["status"] == "missing_bound":
            reasons.append(f"missing_bound_{d['dimension']}")
        elif d["status"] == "unknown_cost_and_bound":
            reasons.append(f"unknown_cost_and_bound_{d['dimension']}")
    for s in surface_audits:
        if s["connect_status"] not in ("connected_verified_offline", "connected_declared_bounds"):
            reasons.append(f"surface_{s['surface_id']}_{s['connect_status']}")

    classes = sum((has_insuff, has_unk_cost, has_surf_fail, has_surf_unprobed))
    if classes == 0:
        return "sufficient", []
    if classes > 1:
        return "refused_multiple", sorted(set(reasons))
    if has_insuff:
        return "refused_insufficient", sorted(set(reasons))
    if has_unk_cost:
        return "refused_unknown_cost", sorted(set(reasons))
    if has_surf_fail:
        return "refused_surface_failed", sorted(set(reasons))
    return "refused_surface_unprobed", sorted(set(reasons))


def _compute_denominator(
    *,
    step_audits: Sequence[Mapping[str, Any]],
    surface_audits: Sequence[Mapping[str, Any]],
) -> dict[str, int]:
    total_cells = len(step_audits) * len(RESOURCE_DIMENSIONS)
    known_cells = sum(
        1 for st in step_audits for dim in RESOURCE_DIMENSIONS if st["costs"].get(dim) is not None
    )
    unknown_cells = total_cells - known_cells
    passed_s = sum(
        1 for s in surface_audits if s["connect_status"] in ("connected_verified_offline", "connected_declared_bounds")
    )
    failed_s = sum(1 for s in surface_audits if s["connect_status"] == "failed_probe")
    unprobed_s = len(surface_audits) - passed_s - failed_s
    probed_s = sum(1 for s in surface_audits if s["probe_attempted"])
    return {
        "step_count": len(step_audits),
        "surface_count": len(surface_audits),
        "probed_surface_count": probed_s,
        "passed_surface_count": passed_s,
        "failed_surface_count": failed_s,
        "unprobed_surface_count": unprobed_s,
        "required_dimension_count": len(RESOURCE_DIMENSIONS),
        "total_cost_cells": total_cells,
        "known_cost_cells": known_cells,
        "unknown_cost_cells": unknown_cells,
    }


def _reconcile_actuals(
    *,
    plan_id: str,
    step_audits: Sequence[Mapping[str, Any]],
    planned_totals: Mapping[str, int | None],
    raw_actuals: Sequence[Mapping[str, Any]] | None,
) -> dict[str, Any] | None:
    if raw_actuals is None:
        return None
    if not isinstance(raw_actuals, Sequence) or isinstance(raw_actuals, (str, bytes)):
        raise PreflightPlanFailure("type_error", "actuals must be a list or null")
    if len(raw_actuals) > MAX_STEPS:
        raise PreflightPlanFailure("out_of_bounds", f"actuals exceeds MAX_STEPS={MAX_STEPS}")

    planned_by_id = {s["step_id"]: s for s in step_audits}
    seen_norm: set[str] = set()
    actual_by_id: dict[str, dict[str, int | None]] = {}
    unplanned_steps: list[str] = []

    for idx, a in enumerate(raw_actuals):
        if not isinstance(a, Mapping):
            raise PreflightPlanFailure("type_error", f"actuals[{idx}] must be an object")
        uk = sorted(set(a.keys()) - ALLOWED_ACTUAL_KEYS)
        if uk:
            raise PreflightPlanFailure("unknown_key", f"Unknown key(s) in actuals[{idx}]: {uk}")
        sid = _check_clean_id(a.get("step_id"), f"actuals[{idx}].step_id")
        nk = _norm_key(sid)
        if nk in seen_norm:
            raise PreflightPlanFailure("duplicate_step_id", f"Duplicate actual step_id: {sid!r}")
        seen_norm.add(nk)
        costs = _validate_step_costs(a.get("costs"), f"actuals[{idx}].costs", min_steps=0)
        actual_by_id[sid] = costs
        if sid not in planned_by_id:
            unplanned_steps.append(sid)

    dropped_steps = sorted(set(planned_by_id.keys()) - set(actual_by_id.keys()))
    step_recons: list[dict[str, Any]] = []
    all_step_ids = sorted(set(planned_by_id.keys()) | set(actual_by_id.keys()))
    for sid in all_step_ids:
        pc = planned_by_id[sid]["costs"] if sid in planned_by_id else {d: None for d in RESOURCE_DIMENSIONS}
        ac = actual_by_id[sid] if sid in actual_by_id else {d: None for d in RESOURCE_DIMENSIONS}
        var: dict[str, int | None] = {}
        over_dims: list[str] = []
        for dim in RESOURCE_DIMENSIONS:
            pv, av = pc.get(dim), ac.get(dim)
            if pv is not None and av is not None:
                var[dim] = av - pv
                if av > pv:
                    over_dims.append(dim)
            else:
                var[dim] = None
        step_recons.append(
            {
                "step_id": sid,
                "planned_costs": pc,
                "actual_costs": ac,
                "variance": var,
                "overrun_dimensions": over_dims,
                "unplanned": sid in unplanned_steps,
                "missing_actual": sid in dropped_steps,
                "absence_claimable": False,
            }
        )

    actual_totals: dict[str, int | None] = {}
    dim_variance: dict[str, int | None] = {}
    overrun_dimensions: list[str] = []
    unknown_actual_dims: list[str] = []
    for dim in RESOURCE_DIMENSIONS:
        vals = [actual_by_id[sid][dim] for sid in all_step_ids if sid in actual_by_id]
        if len(vals) != len(all_step_ids) or any(v is None for v in vals):
            actual_totals[dim] = None
            dim_variance[dim] = None
            unknown_actual_dims.append(dim)
        else:
            atot = sum(v for v in vals if v is not None)
            actual_totals[dim] = atot
            ptot = planned_totals.get(dim)
            if ptot is None:
                dim_variance[dim] = None
            else:
                dim_variance[dim] = atot - ptot
                if atot > ptot:
                    overrun_dimensions.append(dim)

    if unplanned_steps or dropped_steps or unknown_actual_dims:
        recon_status = "overrun_and_incomplete" if overrun_dimensions else "incomplete"
    elif overrun_dimensions:
        recon_status = "overrun"
    else:
        recon_status = "within_plan"

    recon: dict[str, Any] = {
        "schema": RECONCILIATION_SCHEMA,
        "plan_id": plan_id,
        "reconciliation_status": recon_status,
        "actual_totals": actual_totals,
        "variance": dim_variance,
        "overrun_dimensions": sorted(overrun_dimensions),
        "unknown_actual_dimensions": sorted(unknown_actual_dims),
        "dropped_actual_steps": dropped_steps,
        "unplanned_steps": sorted(unplanned_steps),
        "step_reconciliations": step_recons,
        "feeds_scorecards": True,
        "scorecard_signal": {
            "plan_accuracy_status": recon_status,
            "overrun_count": len(overrun_dimensions),
            "unknown_actual_dimension_count": len(unknown_actual_dims),
            "unplanned_step_count": len(unplanned_steps),
            "dropped_step_count": len(dropped_steps),
            "overrun_dimensions": sorted(overrun_dimensions),
            "absence_claimable": False,
        },
        "absence_claimable": False,
    }
    recon["reconciliation_seal"] = compute_reconciliation_seal(recon)
    return recon


def evaluate_preflight_plan(
    *,
    plan_id: str | None = None,
    recipe_id: str | None = None,
    recipe_digest: str | None = None,
    surface: str | None = "generic_fixture",
    fleet_id: str | None = "fleet-gov-1",
    capability_id: str | None = None,
    as_of_utc: str | None = None,
    steps: Sequence[Mapping[str, Any]] | None = None,
    bounds: Mapping[str, Any] | None = None,
    connect_checks: Sequence[Mapping[str, Any]] | None = None,
    actuals: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate a dry-run preflight plan and per-surface connect checks with pre-spend refusal."""
    eff_policy = validate_policy(policy)
    reasons: list[str] = []
    contradictions: list[str] = []

    eff_plan_id = _check_clean_id(plan_id, "plan_id") if plan_id is not None else "unnamed-plan"
    if plan_id is None:
        reasons.append("missing_plan_id")

    eff_recipe_id = _check_clean_id(recipe_id, "recipe_id") if recipe_id is not None else "unknown"
    if recipe_id is None:
        reasons.append("missing_recipe_id")

    if surface is None:
        eff_surface = "unknown"
        reasons.append("missing_surface")
    else:
        eff_surface = _check_clean_id(surface, "surface")
        if eff_surface not in VALID_SURFACES:
            raise PreflightPlanFailure("unsupported_surface", f"Unsupported surface {eff_surface!r}")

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

    # Validate bounds strictly.
    eff_bounds = _validate_bounds(bounds, eff_policy)

    # Validate declared steps strictly (deterministic sorted order; duplicate/normalized IDs rejected).
    raw_step_list: list[Mapping[str, Any]] = []
    if steps is not None:
        if not isinstance(steps, Sequence) or isinstance(steps, (str, bytes)):
            raise PreflightPlanFailure("type_error", "steps must be a list or null")
        if len(steps) > MAX_STEPS:
            raise PreflightPlanFailure("out_of_bounds", f"steps exceeds MAX_STEPS={MAX_STEPS}")
        raw_step_list = list(steps)

    seen_step_norm: set[str] = set()
    step_audits: list[dict[str, Any]] = []
    referenced_surfaces: set[str] = set()
    for idx, st in enumerate(raw_step_list):
        if not isinstance(st, Mapping):
            raise PreflightPlanFailure("type_error", f"steps[{idx}] must be an object")
        uk = sorted(set(st.keys()) - ALLOWED_STEP_KEYS)
        if uk:
            raise PreflightPlanFailure("unknown_key", f"Unknown key(s) in steps[{idx}]: {uk}")
        sid = _check_clean_id(st.get("step_id"), f"steps[{idx}].step_id")
        nk = _norm_key(sid)
        if nk in seen_step_norm:
            raise PreflightPlanFailure("duplicate_step_id", f"Duplicate or colliding step_id: {sid!r}")
        seen_step_norm.add(nk)
        ssurf = _check_clean_id(st.get("surface"), f"steps[{idx}].surface") if st.get("surface") is not None else None
        if ssurf is not None:
            referenced_surfaces.add(ssurf)
        scap = _check_clean_id(st["capability_id"], f"steps[{idx}].capability_id") if st.get("capability_id") is not None else None
        if eff_cap is not None and scap is not None and scap != eff_cap:
            raise PreflightPlanFailure("cross_capability_replay", f"step {sid!r} capability_id {scap!r} != {eff_cap!r}")
        costs = _validate_step_costs(st.get("costs"), f"steps[{idx}].costs", min_steps=1)
        slbl = _check_label_opt(st.get("declared_label"), f"steps[{idx}].declared_label")
        unk_dims = sorted(d for d in RESOURCE_DIMENSIONS if costs[d] is None)
        if ssurf is None:
            step_status = "unknown_missing_surface"
        elif unk_dims:
            step_status = "unknown_cost"
        else:
            step_status = "costed"
        if slbl is not None and slbl.lower() in FAVOURABLE_LABELS and step_status != "costed":
            contradictions.append(f"step:{sid}:favourable_label_{slbl}_contradicts_{step_status}")
        step_audits.append(
            {
                "step_id": sid,
                "surface": ssurf,
                "capability_id": scap,
                "costs": costs,
                "unknown_dimensions": unk_dims,
                "status": step_status,
                "declared_label": slbl,
                "absence_claimable": False,
            }
        )
    step_audits.sort(key=lambda s: s["step_id"])

    eff_recipe_digest = _check_digest(recipe_digest, "recipe_digest") if recipe_digest is not None else compute_recipe_digest(raw_step_list)

    # Validate connect checks strictly (unique surface_id; anti-replay scope checks).
    checks_by_surface: dict[str, dict[str, Any]] = {}
    if connect_checks is not None:
        if not isinstance(connect_checks, Sequence) or isinstance(connect_checks, (str, bytes)):
            raise PreflightPlanFailure("type_error", "connect_checks must be a list or null")
        if len(connect_checks) > MAX_CHECKS:
            raise PreflightPlanFailure("out_of_bounds", f"connect_checks exceeds MAX_CHECKS={MAX_CHECKS}")
        for idx, rc in enumerate(connect_checks):
            vc = _validate_connect_check_raw(rc, idx)
            csid = vc["surface_id"]
            if csid in checks_by_surface:
                raise PreflightPlanFailure("duplicate_surface_check", f"Duplicate connect_check for surface {csid!r}")
            if eff_fleet != "unknown" and vc["fleet_id"] is not None and vc["fleet_id"] != eff_fleet:
                raise PreflightPlanFailure(
                    "cross_fleet_replay",
                    f"connect_check {csid!r} fleet_id {vc['fleet_id']!r} != {eff_fleet!r}",
                )
            if eff_cap is not None and vc["capability_id"] is not None and vc["capability_id"] != eff_cap:
                raise PreflightPlanFailure(
                    "cross_capability_replay",
                    f"connect_check {csid!r} capability_id {vc['capability_id']!r} != {eff_cap!r}",
                )
            checks_by_surface[csid] = vc

    if as_of_dt is None or eff_surface == "unknown" or eff_fleet == "unknown" or eff_recipe_id == "unknown" or not step_audits:
        if not step_audits:
            reasons.append("empty_steps")
        if is_fleet_whole_scope(eff_scope):
            contradictions.append("subset_presented_as_fleet_whole")
        if eff_label is not None and eff_label.lower() in FAVOURABLE_LABELS:
            contradictions.append(f"plan:{eff_plan_id}:favourable_label_{eff_label}_contradicts_incomplete")
        planned_totals_inc = {d: None for d in RESOURCE_DIMENSIONS}
        dim_audits_inc = [_derive_dimension_audit(d, None, eff_bounds[d]) for d in RESOURCE_DIMENSIONS]
        denom_inc = _compute_denominator(step_audits=step_audits, surface_audits=[])
        refusal_inc = _build_refusal_record(
            plan_id=eff_plan_id,
            recipe_id=eff_recipe_id,
            recipe_digest=eff_recipe_digest,
            surface=eff_surface,
            as_of_utc=as_of_utc,
            planned_totals=planned_totals_inc,
            bounds=eff_bounds,
            denominator=denom_inc,
            refusal_reasons=sorted(set(reasons)),
        )
        rep: dict[str, Any] = {
            "schema": EVALUATION_SCHEMA,
            "plan_id": eff_plan_id,
            "recipe_id": eff_recipe_id,
            "recipe_digest": eff_recipe_digest,
            "surface": eff_surface,
            "fleet_id": eff_fleet,
            "capability_id": eff_cap,
            "as_of_utc": as_of_utc,
            "policy": eff_policy,
            "verdict": "incomplete",
            "proceed_allowed": False,
            "pre_spend_refused": True,
            "spend_incurred": False,
            "refusal_reasons": sorted(set(reasons)),
            "contradictions": sorted(set(contradictions)),
            "label_contradicts_shape": bool(contradictions),
            "declared_label": eff_label,
            "declared_scope": eff_scope,
            "fleet_wide_verified": False,
            "bounds": eff_bounds,
            "planned_totals": planned_totals_inc,
            "dimension_audits": dim_audits_inc,
            "denominator": denom_inc,
            "step_audits": step_audits,
            "surface_audits": [],
            "refusal_record": refusal_inc,
            "reconciliation": None,
            "wired_surfaces": list(WIRED_SURFACES),
            "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
            "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
            "limitations": list(PREFLIGHT_LIMITATIONS),
            "seals_are_unkeyed_tamper_evidence": True,
            "records_are_claims_not_attestation": True,
            "version_is_claim_not_attestation": True,
            "absence_claimable": False,
        }
        rep["evaluation_seal"] = compute_evaluation_seal(rep)
        return rep

    # Derive planned totals strictly from step_audits (unknown on ANY step -> total is None, NEVER 0).
    planned_totals: dict[str, int | None] = {}
    for dim in RESOURCE_DIMENSIONS:
        vals = [s["costs"][dim] for s in step_audits]
        if any(v is None for v in vals):
            planned_totals[dim] = None
        else:
            planned_totals[dim] = sum(v for v in vals if v is not None)

    dim_audits = [_derive_dimension_audit(dim, planned_totals[dim], eff_bounds[dim]) for dim in RESOURCE_DIMENSIONS]

    # Evaluate per-surface connect checks (every referenced surface + every supplied check).
    all_surfaces = sorted(referenced_surfaces | set(checks_by_surface.keys()))
    surface_audits: list[dict[str, Any]] = []
    for sid in all_surfaces:
        vc = checks_by_surface.get(sid)
        if vc is None:
            surface_audits.append(
                {
                    "surface_id": sid,
                    "executor_version": None,
                    "version_is_claim_not_attestation": True,
                    "probe_mode": None,
                    "task_probe_status": "unprobed",
                    "tool_probe_status": "unprobed",
                    "checked_at_utc": None,
                    "age_seconds": None,
                    "seal_present": False,
                    "probe_attempted": False,
                    "connect_status": "unknown_unprobed",
                    "declared_label": None,
                    "absence_claimable": False,
                }
            )
            continue

        age_s: int | None = None
        is_stale = False
        if vc["_checked_dt"] is not None:
            age_f = (as_of_dt - vc["_checked_dt"]).total_seconds()
            if age_f < -MAX_FUTURE_SKEW_SECONDS:
                raise PreflightPlanFailure(
                    "future_timestamp",
                    f"connect_check {sid!r} checked_at_utc {vc['checked_at_utc']!r} exceeds as_of_utc",
                )
            age_s = int(age_f)
            is_stale = age_f > eff_policy["max_check_age_seconds"]

        probe_attempted = vc["task_probe_status"] != "unprobed" or vc["tool_probe_status"] != "unprobed"
        if not vc["seal_present"]:
            cst = "unknown_unsealed"
        elif vc["executor_version"] is None:
            cst = "unknown_missing_field"
        elif vc["_checked_dt"] is None:
            cst = "unknown_missing_checked_at"
        elif is_stale:
            cst = "unknown_stale_probe"
        elif vc["task_probe_status"] == "fail" or vc["tool_probe_status"] == "fail":
            cst = "failed_probe"
        elif vc["task_probe_status"] != "pass" or vc["tool_probe_status"] != "pass":
            cst = "unknown_incomplete_probe"
        elif vc["probe_mode"] == "offline_fixture":
            cst = "connected_verified_offline"
        else:
            cst = "connected_declared_bounds"

        clbl = vc["declared_label"]
        if clbl is not None and clbl.lower() in FAVOURABLE_LABELS and cst not in (
            "connected_verified_offline",
            "connected_declared_bounds",
        ):
            contradictions.append(f"surface:{sid}:favourable_label_{clbl}_contradicts_{cst}")

        surface_audits.append(
            {
                "surface_id": sid,
                "executor_version": vc["executor_version"],
                "version_is_claim_not_attestation": True,
                "probe_mode": vc["probe_mode"],
                "task_probe_status": vc["task_probe_status"],
                "tool_probe_status": vc["tool_probe_status"],
                "checked_at_utc": vc["checked_at_utc"],
                "age_seconds": age_s,
                "seal_present": vc["seal_present"],
                "probe_attempted": probe_attempted,
                "connect_status": cst,
                "declared_label": clbl,
                "absence_claimable": False,
            }
        )

    # Also treat steps missing a surface as unprobed/unknown surface gap.
    for st in step_audits:
        if st["surface"] is None:
            reasons.append(f"step_{st['step_id']}_missing_surface")

    verdict, v_reasons = _derive_verdict_from_audits(
        dim_audits=dim_audits,
        surface_audits=surface_audits,
        step_count=len(step_audits),
    )
    all_reasons = sorted(set(reasons + v_reasons))
    if any(st["surface"] is None for st in step_audits) and verdict == "sufficient":
        verdict = "incomplete"
    proceed_allowed = verdict == "sufficient" and not all_reasons
    pre_spend_refused = not proceed_allowed

    denominator = _compute_denominator(step_audits=step_audits, surface_audits=surface_audits)
    refusal_record = (
        _build_refusal_record(
            plan_id=eff_plan_id,
            recipe_id=eff_recipe_id,
            recipe_digest=eff_recipe_digest,
            surface=eff_surface,
            as_of_utc=as_of_utc,
            planned_totals=planned_totals,
            bounds=eff_bounds,
            denominator=denominator,
            refusal_reasons=all_reasons,
        )
        if pre_spend_refused
        else None
    )

    reconciliation = _reconcile_actuals(
        plan_id=eff_plan_id,
        step_audits=step_audits,
        planned_totals=planned_totals,
        raw_actuals=actuals,
    )

    if is_fleet_whole_scope(eff_scope):
        contradictions.append("subset_presented_as_fleet_whole")
    if eff_label is not None and eff_label.lower() in FAVOURABLE_LABELS and not proceed_allowed:
        contradictions.append(f"plan:{eff_plan_id}:favourable_label_{eff_label}_contradicts_{verdict}")

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="preflight_plan",
        candidate_verdict=verdict,
        records={"steps": steps, "bounds": bounds, "connect_checks": connect_checks, "actuals": actuals},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
    )
    if _rbg_lbl_red and type(declared_label) is str:
        declared_label = _rbg_safe_lbl
    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "plan_id": eff_plan_id,
        "recipe_id": eff_recipe_id,
        "recipe_digest": eff_recipe_digest,
        "surface": eff_surface,
        "fleet_id": eff_fleet,
        "capability_id": eff_cap,
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "verdict": verdict,
        "proceed_allowed": proceed_allowed,
        "pre_spend_refused": pre_spend_refused,
        "spend_incurred": False,
        "refusal_reasons": all_reasons,
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": bool(contradictions),
        "declared_label": eff_label,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "bounds": eff_bounds,
        "planned_totals": planned_totals,
        "dimension_audits": dim_audits,
        "denominator": denominator,
        "step_audits": step_audits,
        "surface_audits": surface_audits,
        "refusal_record": refusal_record,
        "reconciliation": reconciliation,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(PREFLIGHT_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "version_is_claim_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _build_refusal_record(
    *,
    plan_id: str,
    recipe_id: str,
    recipe_digest: str,
    surface: str,
    as_of_utc: str | None,
    planned_totals: Mapping[str, int | None],
    bounds: Mapping[str, int | None],
    denominator: Mapping[str, int],
    refusal_reasons: list[str],
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "schema": REFUSAL_SCHEMA,
        "plan_id": plan_id,
        "recipe_id": recipe_id,
        "recipe_digest": recipe_digest,
        "surface": surface,
        "as_of_utc": as_of_utc,
        "planned_totals": dict(planned_totals),
        "bounds": dict(bounds),
        "denominator": dict(denominator),
        "refusal_reasons": list(refusal_reasons),
        "pre_spend": True,
        "absence_claimable": False,
    }
    rec["refusal_seal"] = compute_refusal_seal(rec)
    return rec


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    """Verify seal, strict types, totals, dimensions, denominator, surface checks, refusal, and reconciliation."""
    if not isinstance(report, Mapping):
        raise PreflightPlanFailure("type_error", "report must be a mapping")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise PreflightPlanFailure("missing_report_fields", f"Evaluation report missing required field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise PreflightPlanFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")
    if report["absence_claimable"] is not False:
        raise PreflightPlanFailure("absence_claim_violation", "report.absence_claimable must be strictly false")
    if report["seals_are_unkeyed_tamper_evidence"] is not True:
        raise PreflightPlanFailure("seal_declaration_violation", "seals_are_unkeyed_tamper_evidence must be strictly true")
    if report["records_are_claims_not_attestation"] is not True:
        raise PreflightPlanFailure("claim_declaration_violation", "records_are_claims_not_attestation must be strictly true")
    if report["version_is_claim_not_attestation"] is not True:
        raise PreflightPlanFailure("claim_declaration_violation", "version_is_claim_not_attestation must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise PreflightPlanFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise PreflightPlanFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    eff_policy = validate_policy(report["policy"])
    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise PreflightPlanFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")

    if not isinstance(report["proceed_allowed"], bool) or not isinstance(report["pre_spend_refused"], bool):
        raise PreflightPlanFailure("type_error", "proceed_allowed and pre_spend_refused must be strict bools")
    if report["proceed_allowed"] is report["pre_spend_refused"]:
        raise PreflightPlanFailure("rederivation_mismatch", "proceed_allowed and pre_spend_refused must be opposites")

    as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc") if report["as_of_utc"] is not None else None
    eff_bounds = _validate_bounds(report["bounds"], eff_policy)

    step_audits = report["step_audits"]
    if not isinstance(step_audits, list):
        raise PreflightPlanFailure("type_error", "step_audits must be a list")
    seen_step_norm: set[str] = set()
    for st in step_audits:
        if not isinstance(st, Mapping) or st.get("absence_claimable") is not False:
            raise PreflightPlanFailure("rederivation_mismatch", "Invalid step_audit entry or absence_claimable != false")
        sid = st.get("step_id")
        if not isinstance(sid, str) or not sid or _norm_key(sid) in seen_step_norm:
            raise PreflightPlanFailure("rederivation_mismatch", f"Duplicate or invalid step_audit id: {sid!r}")
        seen_step_norm.add(_norm_key(sid))
        scosts = _validate_step_costs(st.get("costs"), f"step_audit.{sid}.costs", min_steps=1)
        if scosts != dict(st["costs"]):
            raise PreflightPlanFailure("rederivation_mismatch", f"step_audit {sid!r} costs malformed")

    surface_audits = report["surface_audits"]
    if not isinstance(surface_audits, list):
        raise PreflightPlanFailure("type_error", "surface_audits must be a list")
    seen_surfs: set[str] = set()
    for sa in surface_audits:
        if not isinstance(sa, Mapping) or sa.get("absence_claimable") is not False:
            raise PreflightPlanFailure("rederivation_mismatch", "Invalid surface_audit entry or absence_claimable != false")
        if sa.get("version_is_claim_not_attestation") is not True:
            raise PreflightPlanFailure("claim_declaration_violation", "surface_audit.version_is_claim_not_attestation must be true")
        ssid = sa.get("surface_id")
        if not isinstance(ssid, str) or not ssid or ssid in seen_surfs:
            raise PreflightPlanFailure("rederivation_mismatch", f"Duplicate or invalid surface_audit id: {ssid!r}")
        seen_surfs.add(ssid)
        cst = sa.get("connect_status")
        if cst not in CONNECT_STATUSES:
            raise PreflightPlanFailure("rederivation_mismatch", f"Invalid connect_status: {cst!r}")
        # Re-derive connect_status when as_of_dt present.
        if as_of_dt is not None:
            chk_raw = sa.get("checked_at_utc")
            if sa.get("seal_present") is not True:
                if cst in ("connected_verified_offline", "connected_declared_bounds"):
                    raise PreflightPlanFailure("rederivation_mismatch", f"Unsealed surface {ssid!r} cannot be connected")
            elif chk_raw is None:
                if cst in ("connected_verified_offline", "connected_declared_bounds"):
                    raise PreflightPlanFailure("rederivation_mismatch", f"Surface {ssid!r} without checked_at_utc cannot be connected")
            else:
                chk_dt = parse_iso_utc(chk_raw, f"surface_audit.{ssid}.checked_at_utc")
                age_f = (as_of_dt - chk_dt).total_seconds()
                if age_f < -MAX_FUTURE_SKEW_SECONDS:
                    raise PreflightPlanFailure("future_timestamp", f"surface_audit {ssid!r} checked_at_utc exceeds as_of_utc")
                exp_age = int(age_f)
                if not _is_strict_int(sa.get("age_seconds")) or sa["age_seconds"] != exp_age:
                    raise PreflightPlanFailure("rederivation_mismatch", f"surface_audit {ssid!r} age_seconds mismatch")
                if age_f > eff_policy["max_check_age_seconds"] and cst in ("connected_verified_offline", "connected_declared_bounds"):
                    raise PreflightPlanFailure("rederivation_mismatch", f"Stale surface {ssid!r} cannot be connected")
                if (sa.get("task_probe_status") != "pass" or sa.get("tool_probe_status") != "pass") and cst in (
                    "connected_verified_offline",
                    "connected_declared_bounds",
                ):
                    raise PreflightPlanFailure("rederivation_mismatch", f"Surface {ssid!r} must pass both task and tool probes")

    # Cross-check totals strictly against step_audits.
    if verdict != "incomplete":
        exp_totals: dict[str, int | None] = {}
        for dim in RESOURCE_DIMENSIONS:
            vals = [st["costs"][dim] for st in step_audits]
            exp_totals[dim] = None if (not vals or any(v is None for v in vals)) else sum(v for v in vals if v is not None)
        if dict(report["planned_totals"]) != exp_totals:
            raise PreflightPlanFailure("rederivation_mismatch", "planned_totals disagrees with step_audits")

        exp_dim_audits = [_derive_dimension_audit(dim, exp_totals[dim], eff_bounds[dim]) for dim in RESOURCE_DIMENSIONS]
        if list(report["dimension_audits"]) != exp_dim_audits:
            raise PreflightPlanFailure("rederivation_mismatch", "dimension_audits disagrees with derived totals/bounds")

        exp_verdict, _ = _derive_verdict_from_audits(
            dim_audits=exp_dim_audits,
            surface_audits=surface_audits,
            step_count=len(step_audits),
        )
        if verdict != exp_verdict:
            raise PreflightPlanFailure("rederivation_mismatch", f"verdict {verdict!r} != derived {exp_verdict!r}")
        if report["proceed_allowed"] is not (exp_verdict == "sufficient"):
            raise PreflightPlanFailure("rederivation_mismatch", "proceed_allowed disagrees with derived verdict")

    if verdict == "incomplete" and report["proceed_allowed"] is not False:
        raise PreflightPlanFailure("rederivation_mismatch", "incomplete verdict cannot allow proceeding")

    exp_denom = _compute_denominator(step_audits=step_audits, surface_audits=surface_audits)
    if dict(report["denominator"]) != exp_denom:
        raise PreflightPlanFailure("rederivation_mismatch", "denominator disagrees with step_audits/surface_audits")

    # Refusal record cross-check.
    rrec = report["refusal_record"]
    if report["pre_spend_refused"]:
        if not isinstance(rrec, Mapping) or rrec.get("absence_claimable") is not False:
            raise PreflightPlanFailure("rederivation_mismatch", "refused report requires valid refusal_record with absence_claimable=false")
        rseal = rrec.get("refusal_seal")
        if not isinstance(rseal, str) or not _REFUSAL_SEAL_RX.match(rseal) or compute_refusal_seal(rrec) != rseal:
            raise PreflightPlanFailure("forged_refusal_record", "refusal_record seal invalid or forged")
        if rrec.get("planned_totals") != report["planned_totals"] or rrec.get("denominator") != report["denominator"]:
            raise PreflightPlanFailure("rederivation_mismatch", "refusal_record totals/denominator disagree with report")
        if rrec.get("recipe_digest") != report["recipe_digest"] or rrec.get("plan_id") != report["plan_id"]:
            raise PreflightPlanFailure("rederivation_mismatch", "refusal_record identity disagrees with report")
    elif rrec is not None:
        raise PreflightPlanFailure("rederivation_mismatch", "sufficient report cannot carry a refusal_record")

    # Reconciliation record cross-check.
    recon = report["reconciliation"]
    if recon is not None:
        if not isinstance(recon, Mapping) or recon.get("absence_claimable") is not False:
            raise PreflightPlanFailure("rederivation_mismatch", "reconciliation invalid or absence_claimable != false")
        rcseal = recon.get("reconciliation_seal")
        if not isinstance(rcseal, str) or not _RECON_SEAL_RX.match(rcseal) or compute_reconciliation_seal(recon) != rcseal:
            raise PreflightPlanFailure("forged_reconciliation", "reconciliation seal invalid or forged")
        # Re-verify variance = actual - planned for every known dimension.
        pt = report["planned_totals"]
        at = recon.get("actual_totals")
        var = recon.get("variance")
        if not isinstance(at, Mapping) or not isinstance(var, Mapping):
            raise PreflightPlanFailure("rederivation_mismatch", "reconciliation totals/variance malformed")
        for dim in RESOURCE_DIMENSIONS:
            pv, av = pt.get(dim), at.get(dim)
            exp_v_d = (av - pv) if (pv is not None and av is not None) else None
            if var.get(dim) != exp_v_d:
                raise PreflightPlanFailure("rederivation_mismatch", f"reconciliation variance mismatch on {dim}")


def verify_preflight_receipt(
    report: Mapping[str, Any],
    *,
    plan_id: str | None = None,
    recipe_id: str | None = None,
    recipe_digest: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    capability_id: str | None = None,
    as_of_utc: str | None = None,
    steps: Sequence[Mapping[str, Any]] | None = None,
    bounds: Mapping[str, Any] | None = None,
    connect_checks: Sequence[Mapping[str, Any]] | None = None,
    actuals: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source audit cross-checks, replay bindings, and full source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = any(x is not None for x in (steps, bounds, connect_checks, actuals))

    if not source_supplied:
        for field, expected in (
            ("plan_id", plan_id),
            ("recipe_id", recipe_id),
            ("recipe_digest", recipe_digest),
            ("surface", surface),
            ("fleet_id", fleet_id),
            ("capability_id", capability_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise PreflightPlanFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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
    eff_fleet = fleet_id if fleet_id is not None else "fleet-gov-1"
    exp_plan_id = plan_id if plan_id is not None else "unnamed-plan"
    exp_recipe_id = recipe_id if recipe_id is not None else "unknown"

    for field, expected in (
        ("plan_id", exp_plan_id),
        ("recipe_id", exp_recipe_id),
        ("surface", eff_surface),
        ("fleet_id", eff_fleet),
        ("capability_id", capability_id),
        ("as_of_utc", as_of_utc),
    ):
        if report[field] != expected:
            raise PreflightPlanFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
    if recipe_digest is not None and report["recipe_digest"] != recipe_digest:
        raise PreflightPlanFailure("replay_mismatch", f"recipe_digest mismatch: {report['recipe_digest']!r} != {recipe_digest!r}")

    rederived = evaluate_preflight_plan(
        plan_id=plan_id,
        recipe_id=recipe_id,
        recipe_digest=recipe_digest,
        surface=eff_surface,
        fleet_id=eff_fleet,
        capability_id=capability_id,
        as_of_utc=as_of_utc,
        steps=steps,
        bounds=bounds,
        connect_checks=connect_checks,
        actuals=actuals,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise PreflightPlanFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed preflight report disagrees with re-derived verdicts/totals from source records",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def authorize_post_preflight_execution(
    report: Mapping[str, Any] | None,
    *,
    recipe_id: str,
    recipe_digest: str,
    as_of_utc: str,
    max_plan_age_seconds: int = 3_600,
) -> dict[str, Any]:
    """Fail-closed execution gate blocking refusal bypass, edited plans, and stale-plan replays."""
    if report is None:
        raise PreflightPlanFailure("preflight_required", "Execution refused: preflight plan report is required")
    _verify_report_internal_consistency(report)
    if report["recipe_id"] != recipe_id:
        raise PreflightPlanFailure("replay_mismatch", f"Plan recipe_id {report['recipe_id']!r} != {recipe_id!r}")
    if report["recipe_digest"] != recipe_digest:
        raise PreflightPlanFailure("replay_mismatch", "Plan recipe_digest does not match target recipe (stale or edited recipe)")
    plan_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc") if report["as_of_utc"] is not None else None
    if plan_dt is None:
        raise PreflightPlanFailure("preflight_incomplete", "Plan missing as_of_utc cannot authorize execution")
    now_dt = parse_iso_utc(as_of_utc, "as_of_utc")
    age_s = (now_dt - plan_dt).total_seconds()
    max_age = _require_strict_int(max_plan_age_seconds, "max_plan_age_seconds", lo=1, hi=MAX_CHECK_AGE_CEILING)
    if age_s < -MAX_FUTURE_SKEW_SECONDS:
        raise PreflightPlanFailure("future_timestamp", "Plan as_of_utc is in the future relative to execution time")
    if age_s > max_age:
        raise PreflightPlanFailure("stale_plan_replay", f"Plan age {int(age_s)}s exceeds max_plan_age_seconds={max_age}")
    if report["proceed_allowed"] is not True or report["verdict"] != "sufficient":
        raise PreflightPlanFailure(
            "preflight_refused",
            f"Execution refused pre-spend: verdict={report['verdict']!r}, reasons={report['refusal_reasons']}",
        )
    return {
        "authorized": True,
        "plan_id": report["plan_id"],
        "recipe_id": recipe_id,
        "recipe_digest": recipe_digest,
        "evaluation_seal": report["evaluation_seal"],
        "absence_claimable": False,
    }


def export_preflight_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + internal cross-checks (and source re-derivation when supplied) before KG export.

    Never raises raw ``KeyError`` on missing seal or malformed report; raises
    ``PreflightPlanFailure``.
    """
    _verify_report_internal_consistency(report)
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise PreflightPlanFailure("type_error", "verify_source must be a mapping or null")
        verify_preflight_receipt(report, **verify_source)
        export_verification = "source_rederived"
    else:
        export_verification = "seal_and_shape_only_not_source_rederived"

    subj = str(report["evaluation_seal"])
    prov = f"preflight_plan:{report['plan_id']}"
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

    _add(subj, "preflight_plan_id", str(report["plan_id"]))
    _add(subj, "preflight_recipe_id", str(report["recipe_id"]))
    _add(subj, "preflight_surface", str(report["surface"]))
    _add(subj, "preflight_verdict", str(report["verdict"]))
    _add(subj, "preflight_proceed_allowed", str(bool(report["proceed_allowed"])).lower())
    _add(subj, "preflight_pre_spend_refused", str(bool(report["pre_spend_refused"])).lower())
    _add(subj, "preflight_export_verification", export_verification)
    _add(subj, "preflight_step_count", str(report["denominator"]["step_count"]))
    _add(subj, "preflight_surface_count", str(report["denominator"]["surface_count"]))
    _add(subj, "preflight_unknown_cost_cells", str(report["denominator"]["unknown_cost_cells"]))
    _add(subj, "preflight_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "preflight_contradiction_count", str(len(report["contradictions"])))
    for contra in report["contradictions"]:
        _add(subj, "preflight_contradiction", str(contra))
    for d in report["dimension_audits"]:
        dname = d["dimension"]
        _add(subj, f"preflight_dim_{dname}_status", str(d["status"]))
        _add(subj, f"preflight_dim_{dname}_planned", "unknown" if d["planned_total"] is None else str(d["planned_total"]))
        _add(subj, f"preflight_dim_{dname}_bound", "unknown" if d["bound"] is None else str(d["bound"]))
    for s in report["surface_audits"]:
        ssubj = f"{subj}:surface:{s['surface_id']}"
        _add(ssubj, "surface_connect_status", str(s["connect_status"]))
        _add(ssubj, "surface_executor_version", "unknown" if s["executor_version"] is None else str(s["executor_version"]))
        _add(ssubj, "surface_task_probe", str(s["task_probe_status"]))
        _add(ssubj, "surface_tool_probe", str(s["tool_probe_status"]))
        _add(ssubj, "surface_absence_claimable", "false")
    if report["reconciliation"] is not None:
        rc = report["reconciliation"]
        _add(subj, "preflight_reconciliation_status", str(rc["reconciliation_status"]))
        _add(subj, "preflight_overrun_count", str(len(rc["overrun_dimensions"])))
        for od in rc["overrun_dimensions"]:
            _add(subj, "preflight_overrun_dimension", str(od))
    _add(subj, "preflight_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": subj,
        "triple_count": len(triples),
        "absence_claimable": False,
        "triples": triples,
    }


def project_to_budget_ledger_preflight(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified preflight plan to ``budget_ledger`` pre-spend gate (never coerces unknown to 0)."""
    _verify_report_internal_consistency(report)
    pt = report["planned_totals"]
    b = report["bounds"]
    cap_ok = pt["cap_pct"] is not None and b["cap_pct"] is not None and pt["cap_pct"] <= b["cap_pct"]
    tok_ok = pt["context_tokens"] is not None and b["context_tokens"] is not None and pt["context_tokens"] <= b["context_tokens"]
    return {
        "schema": "preflight_plan.budget_ledger_projection/1",
        "plan_id": report["plan_id"],
        "verdict": report["verdict"],
        "spend_authorized": bool(report["proceed_allowed"] and cap_ok and tok_ok),
        "planned_cap_pct": pt["cap_pct"],
        "bound_cap_pct": b["cap_pct"],
        "planned_tokens": pt["context_tokens"],
        "bound_tokens": b["context_tokens"],
        "cost_coverage": "complete" if (pt["cap_pct"] is not None and pt["context_tokens"] is not None) else "unknown",
        "pre_spend_refused": report["pre_spend_refused"],
        "absence_claimable": False,
    }


def project_to_capability_contract_preflight(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified preflight plan to ``capability_contracts`` cost-bounds gate."""
    _verify_report_internal_consistency(report)
    pt = report["planned_totals"]
    b = report["bounds"]
    all_known = all(pt[d] is not None for d in ("steps", "context_tokens", "cap_pct", "time_seconds"))
    all_bounded = all(b[d] is not None for d in ("steps", "context_tokens", "cap_pct", "time_seconds"))
    within = all_known and all_bounded and all(pt[d] <= b[d] for d in ("steps", "context_tokens", "cap_pct", "time_seconds"))
    return {
        "schema": "preflight_plan.capability_contract_projection/1",
        "plan_id": report["plan_id"],
        "verdict": report["verdict"],
        "cost_bounds_satisfied": bool(within and report["proceed_allowed"]),
        "max_steps": b["steps"],
        "planned_steps": pt["steps"],
        "max_tokens": b["context_tokens"],
        "planned_tokens": pt["context_tokens"],
        "max_cap_pct": b["cap_pct"],
        "planned_cap_pct": pt["cap_pct"],
        "max_duration_seconds": b["time_seconds"],
        "planned_duration_seconds": pt["time_seconds"],
        "cost_status": "complete" if all_known else "unknown",
        "absence_claimable": False,
    }


def project_to_probe_certify_readiness(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified per-surface connect checks to ``probe_certify`` readiness (offline never live_certified)."""
    _verify_report_internal_consistency(report)
    by_surface = {
        s["surface_id"]: {
            "connect_status": s["connect_status"],
            "executor_version": s["executor_version"],
            "version_is_claim_not_attestation": True,
            "probe_mode": s["probe_mode"],
            "readiness": (
                "offline_fixture_ready"
                if s["connect_status"] == "connected_verified_offline"
                else ("declared_bounds_ready" if s["connect_status"] == "connected_declared_bounds" else ("failed" if s["connect_status"] == "failed_probe" else "unknown"))
            ),
            "absence_claimable": False,
        }
        for s in report["surface_audits"]
    }
    return {
        "schema": "preflight_plan.probe_certify_projection/1",
        "plan_id": report["plan_id"],
        "verdict": report["verdict"],
        "live_certified": False,
        "surface_count": len(by_surface),
        "surfaces": by_surface,
        "absence_claimable": False,
    }
