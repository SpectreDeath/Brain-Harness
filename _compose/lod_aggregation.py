"""Pure-stdlib level-of-detail (LOD) aggregation honesty core (Pylibs #7).

Original stdlib implementation inspired by the *mechanism* of XY (level-of-detail
rendering over large series — GPU rendering excluded as a dependency):
- Every aggregated view is explicitly labelled ``view_mode="aggregated"`` with
  declared ``resolution``; absence in view is never claimable as absence in data
  (``absence_in_view_is_absence_in_data: false``, ``absence_claimable: false``).
- Every occupied bucket declares ``count``, ``min_value``, ``max_value``, and
  ``mean_value`` (computed in exact ``Decimal``); extremes are preserved verbatim
  with provenance (``point_id``, ``x``, ``y``, ``source_ref``, ``point_seal``,
  ``flagged``). Empty buckets are **omitted, never fabricated as zero**.
- Flagged / outlier / anomaly points (either ``flagged: true`` or outside
  declared policy ``anomaly_lower_bound`` / ``anomaly_upper_bound``) are never
  averaged away; any bucket containing a flagged point sets
  ``contains_flagged: true`` and surfaces all ``flagged_point_ids`` and verbatim
  ``flagged_extremes``.
- Deterministic bucketing: origin-aligned integer floor division
  ``(x - x_origin) // resolution``, canonical sorting by ``(x, point_id)``, and
  exact ``Decimal`` aggregation guarantee shuffled input produces identical
  buckets, extremes, counts, verdict, and seal.
- Duplicate detection: duplicate ``point_id`` values are never allowed to
  inflate bucket counts (tracked in ``denominator.duplicate_point_count`` with
  ``dropped_point_count: 0``; conflicting duplicate payloads raise
  ``duplicate_point_conflict``).
- Scope & label honesty: uses shared token-normalized ``is_fleet_whole_scope``
  (so ``whole``/``entire``/``total``/``full``/``fleet``/``all``/``universe``/
  ``global``/``complete`` variants contradict as
  ``subset_presented_as_fleet_whole`` without false-positiving on ``totality``).
  Shape governs over favourable labels (``clean``/``verified``/``full``/
  ``latest``/``safe``).
- Policy floors: unknown keys at every level block; ``null`` policy resolves to
  bounded ``DEFAULT_POLICY`` (never weaker); weakening/skip/trust keys block;
  strict types reject string-bools, bool-as-int, NaN/Infinity, and huge ints.
- Unkeyed SHA-256 seals (``lapl:``/``lasr:``/``lapt:``/``laev:``) provide
  tamper-evidence against accidental edits and inconsistent re-seals, not keyed
  cryptographic signatures. No-source ``verify``, KG export, and all
  projections cross-check buckets, extremes, flags, denominators, resolution,
  scope/label contradictions, and future timestamps (never raw ``KeyError``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_EVEN
import hashlib
import json
import math
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "lod_aggregation.policy/1"
SERIES_SCHEMA = "lod_aggregation.series/1"
POINT_SCHEMA = "lod_aggregation.point/1"
EVALUATION_SCHEMA = "lod_aggregation.evaluation/1"
KG_TRIPLES_SCHEMA = "lod_aggregation.kg_triples/1"

POLICY_SEAL_PREFIX = "lapl:"
SERIES_SEAL_PREFIX = "lasr:"
POINT_SEAL_PREFIX = "lapt:"
EVAL_SEAL_PREFIX = "laev:"

WIRED_SURFACES: tuple[str, ...] = (
    "knowledge_image",
    "budget_ledger",
    "corpus_ingest",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_xy_gpu_renderer",
    "live_webgl_canvas_pipeline",
    "live_dataframe_engine",
    "live_dashboard_streaming_socket",
)

VERDICTS: frozenset[str] = frozenset(
    {
        "complete_aggregated",
        "partial_flagged_anomalies",
        "partial_with_duplicates",
        "stale_record",
        "incomplete",
        "unknown_empty_series",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "complete",
        "valid",
        "ok",
        "noanomalies",
        "smooth",
        "normal",
        "optimal",
    }
)

LOD_AGGREGATION_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (lapl:/lasr:/lapt:/laev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Recorded series, point coordinates, timestamps, and anomaly flags are provenance claims, not live telemetry/GPU attestation (records_are_claims_not_attestation=true).",
    "absence_claimable and absence_in_view_is_absence_in_data are strictly false on every verdict, bucket, projection, and KG triple; empty buckets are omitted rather than fabricated as zero, and empty input reads unknown_empty_series (never clean).",
    "Pure-stdlib offline LOD aggregation only (no GPU renderer or dataframe dependency); live_xy_gpu_renderer, live_webgl_canvas_pipeline, live_dataframe_engine, and live_dashboard_streaming_socket are de-scoped pending a separate dependency/bounds decision.",
    "Aggregated views preserve min/max extremes verbatim with source point provenance and surface every flagged/out-of-bounds point in its containing bucket (never averaged away). Bucket means are rounded deterministically using Decimal ROUND_HALF_EVEN to 6 decimal places.",
    "max_record_age_seconds is bounded to [60, 604800] (1 minute to 7 days); null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_SAFE_REF_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#=-]{0,127}$")
_POLICY_SEAL_RX = re.compile(r"^lapl:[0-9a-f]{64}$")
_SERIES_SEAL_RX = re.compile(r"^lasr:[0-9a-f]{64}$")
_POINT_SEAL_RX = re.compile(r"^lapt:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^laev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 604_800  # 7 days
MAX_POINTS_CEILING = 100_000
MAX_BUCKETS_CEILING = 10_000
MAX_RESOLUTION_CEILING = 1_000_000
MAX_ABS_INT = 10**15
MAX_ABS_VALUE = 1e15
MEAN_QUANTIZE = Decimal("0.000001")

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_drop_extremes",
    "allow_hide_flagged",
    "allow_strip_resolution",
    "allow_duplicate_inflation",
    "allow_empty_bucket_as_zero",
    "allow_subset_as_whole",
    "skip_stale_check",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_drop_extremes": False,
    "allow_hide_flagged": False,
    "allow_strip_resolution": False,
    "allow_duplicate_inflation": False,
    "allow_empty_bucket_as_zero": False,
    "allow_subset_as_whole": False,
    "skip_stale_check": False,
    "trust_label": False,
    "max_points": 100_000,
    "max_buckets": 10_000,
    "max_record_age_seconds": 604_800,
    "min_resolution": 1,
    "anomaly_lower_bound": None,
    "anomaly_upper_bound": None,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
OPTIONAL_NULL_POLICY_KEYS: frozenset[str] = frozenset({"anomaly_lower_bound", "anomaly_upper_bound"})

REQUIRED_SERIES_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "series_id",
        "x_unit",
        "y_unit",
        "resolution",
        "x_origin",
        "captured_at_utc",
        "series_seal",
    }
)
ALLOWED_SERIES_INPUT_KEYS: frozenset[str] = REQUIRED_SERIES_KEYS | frozenset({"declared_label", "declared_scope"})

REQUIRED_POINT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "point_id",
        "x",
        "y",
        "captured_at_utc",
        "flagged",
        "flag_reason",
        "source_ref",
        "point_seal",
    }
)
ALLOWED_POINT_INPUT_KEYS: frozenset[str] = REQUIRED_POINT_KEYS

REQUIRED_PROVENANCE_KEYS: frozenset[str] = frozenset(
    {"point_id", "x", "y", "source_ref", "point_seal", "flagged"}
)
REQUIRED_FLAGGED_EXTREME_KEYS: frozenset[str] = frozenset(
    {"point_id", "x", "y", "flag_reason", "source_ref", "anomaly_source"}
)
REQUIRED_BUCKET_KEYS: frozenset[str] = frozenset(
    {
        "bucket_index",
        "bucket_start",
        "bucket_end",
        "resolution",
        "count",
        "duplicate_dropped_from_count",
        "raw_point_count",
        "min_value",
        "min_provenance",
        "max_value",
        "max_provenance",
        "mean_value",
        "contains_flagged",
        "flagged_count",
        "flagged_point_ids",
        "flagged_extremes",
        "unsealed_point_count",
        "point_ids",
        "absence_claimable",
    }
)
REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "total_input_point_count",
        "distinct_point_count",
        "duplicate_point_count",
        "dropped_point_count",
        "bucket_count",
        "empty_gap_bucket_count",
        "flagged_point_count",
        "flagged_bucket_count",
        "unsealed_point_count",
    }
)
REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "fleet_id",
        "series_id",
        "series_seal",
        "series_sealed",
        "x_unit",
        "y_unit",
        "x_origin",
        "resolution",
        "view_mode",
        "empty_bucket_policy",
        "extremes_preserved_verbatim",
        "as_of_utc",
        "captured_at_utc",
        "policy",
        "policy_hash",
        "verdict",
        "partial",
        "complete",
        "claim_blocked",
        "buckets",
        "global_min",
        "global_max",
        "flagged_point_ids",
        "flagged_bucket_indices",
        "denominator",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
        "reasons",
        "contradictions",
        "label_contradicts_shape",
        "wired_surfaces",
        "de_scoped_surfaces",
        "unwired_surfaces_status",
        "limitations",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_in_view_is_absence_in_data",
        "absence_claimable",
        "evaluation_seal",
    }
)


class LodAggregationFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, duplicate, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise LodAggregationFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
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
        raise LodAggregationFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise LodAggregationFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise LodAggregationFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise LodAggregationFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise LodAggregationFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except LodAggregationFailure:
        raise
    except Exception as exc:
        raise LodAggregationFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int | None = None, hi: int | None = None) -> int:
    if not _is_strict_int(val):
        raise LodAggregationFailure("type_error", f"{field} must be strict int (not bool/float/str)")
    if abs(val) > MAX_ABS_INT:
        raise LodAggregationFailure("out_of_bounds", f"{field} exceeds abs bound {MAX_ABS_INT}")
    if lo is not None and val < lo:
        raise LodAggregationFailure("out_of_bounds", f"{field} must be >= {lo}")
    if hi is not None and val > hi:
        raise LodAggregationFailure("out_of_bounds", f"{field} must be <= {hi}")
    return val


def _require_finite_number(val: Any, field: str) -> int | float:
    if isinstance(val, bool):
        raise LodAggregationFailure("type_error", f"{field} cannot be bool")
    if isinstance(val, int):
        if abs(val) > MAX_ABS_INT:
            raise LodAggregationFailure("out_of_bounds", f"{field} exceeds abs bound {MAX_ABS_INT}")
        return val
    if isinstance(val, float):
        if not math.isfinite(val):
            raise LodAggregationFailure("non_finite_value", f"{field} cannot be NaN/Infinity")
        if abs(val) > MAX_ABS_VALUE:
            raise LodAggregationFailure("out_of_bounds", f"{field} exceeds abs bound {MAX_ABS_VALUE}")
        return val
    raise LodAggregationFailure("type_error", f"{field} must be finite int or float (never bool/str)")


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise LodAggregationFailure("type_error", f"{field} must be strict bool")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise LodAggregationFailure("invalid_identifier", f"{field} must match strict ASCII identifier pattern")
    return val


def _check_source_ref(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_REF_RX.match(val):
        raise LodAggregationFailure("invalid_identifier", f"{field} must match strict ASCII source ref pattern")
    return val


def _check_text_opt(val: Any, field: str, *, max_len: int = 256) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise LodAggregationFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars) or null")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise LodAggregationFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _check_text_req(val: Any, field: str, *, max_len: int = 128) -> str:
    out = _check_text_opt(val, field, max_len=max_len)
    if out is None:
        raise LodAggregationFailure("missing_field", f"{field} must be a non-empty str")
    return out


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def _to_decimal(val: int | float) -> Decimal:
    return Decimal(val) if _is_strict_int(val) else Decimal(str(val))


def _canonical_number(val: int | float) -> int | float:
    """Keep ints as int, floats as float, normalizing -0.0 to 0.0."""
    if isinstance(val, float) and val == 0.0:
        return 0.0
    return val


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise LodAggregationFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise LodAggregationFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_series_seal(series: Mapping[str, Any]) -> str:
    body = {k: v for k, v in series.items() if k != "series_seal"}
    return f"{SERIES_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_point_seal(point: Mapping[str, Any]) -> str:
    body = {k: v for k, v in point.items() if k != "point_seal"}
    return f"{POINT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate and normalize policy; null policy resolves to bounded DEFAULT_POLICY (never weaker)."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise LodAggregationFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise LodAggregationFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    for k, v in policy.items():
        if k == "schema":
            if v != POLICY_SCHEMA:
                raise LodAggregationFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
            out[k] = v
        elif k in POLICY_FLOOR_FLAG_KEYS:
            if v is None:
                raise LodAggregationFailure("null_policy_field", f"policy.{k} cannot be null")
            bv = _require_strict_bool(v, f"policy.{k}")
            if bv is not False:
                raise LodAggregationFailure("policy_floor_violation", f"policy.{k} cannot be enabled (must be false)")
            out[k] = False
        elif k == "max_points":
            if v is None:
                raise LodAggregationFailure("null_policy_field", "policy.max_points cannot be null")
            out[k] = _require_strict_int(v, "policy.max_points", lo=1, hi=MAX_POINTS_CEILING)
        elif k == "max_buckets":
            if v is None:
                raise LodAggregationFailure("null_policy_field", "policy.max_buckets cannot be null")
            out[k] = _require_strict_int(v, "policy.max_buckets", lo=1, hi=MAX_BUCKETS_CEILING)
        elif k == "max_record_age_seconds":
            if v is None:
                raise LodAggregationFailure("null_policy_field", "policy.max_record_age_seconds cannot be null")
            out[k] = _require_strict_int(
                v, "policy.max_record_age_seconds", lo=MAX_RECORD_AGE_FLOOR, hi=MAX_RECORD_AGE_CEILING
            )
        elif k == "min_resolution":
            if v is None:
                raise LodAggregationFailure("null_policy_field", "policy.min_resolution cannot be null")
            out[k] = _require_strict_int(v, "policy.min_resolution", lo=1, hi=MAX_RESOLUTION_CEILING)
        elif k in OPTIONAL_NULL_POLICY_KEYS:
            out[k] = None if v is None else _canonical_number(_require_finite_number(v, f"policy.{k}"))
    lo_b = out["anomaly_lower_bound"]
    hi_b = out["anomaly_upper_bound"]
    if lo_b is not None and hi_b is not None and _to_decimal(lo_b) > _to_decimal(hi_b):
        raise LodAggregationFailure("out_of_bounds", "policy.anomaly_lower_bound cannot exceed anomaly_upper_bound")
    return out


def build_series_spec(
    *,
    series_id: str,
    x_unit: str,
    y_unit: str,
    resolution: int,
    captured_at_utc: str,
    x_origin: int = 0,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Build and seal a deterministic LOD series specification."""
    parse_iso_utc(captured_at_utc, "series.captured_at_utc")
    spec: dict[str, Any] = {
        "schema": SERIES_SCHEMA,
        "series_id": _check_clean_id(series_id, "series.series_id"),
        "x_unit": _check_text_req(x_unit, "series.x_unit", max_len=64),
        "y_unit": _check_text_req(y_unit, "series.y_unit", max_len=64),
        "resolution": _require_strict_int(resolution, "series.resolution", lo=1, hi=MAX_RESOLUTION_CEILING),
        "x_origin": _require_strict_int(x_origin, "series.x_origin"),
        "captured_at_utc": captured_at_utc,
    }
    if declared_label is not None:
        spec["declared_label"] = _check_text_req(declared_label, "series.declared_label", max_len=128)
    if declared_scope is not None:
        spec["declared_scope"] = _check_text_req(declared_scope, "series.declared_scope", max_len=128)
    spec["series_seal"] = compute_series_seal(spec)
    return spec


def build_point(
    *,
    point_id: str,
    x: int,
    y: int | float,
    captured_at_utc: str,
    source_ref: str,
    flagged: bool = False,
    flag_reason: str | None = None,
) -> dict[str, Any]:
    """Build and seal a single telemetry point."""
    parse_iso_utc(captured_at_utc, "point.captured_at_utc")
    f_bool = _require_strict_bool(flagged, "point.flagged")
    f_reason = _check_text_opt(flag_reason, "point.flag_reason", max_len=128)
    if f_bool and f_reason is None:
        raise LodAggregationFailure("missing_field", "flagged point requires non-empty flag_reason")
    if not f_bool and f_reason is not None:
        raise LodAggregationFailure("contradictory_flag", "unflagged point cannot carry flag_reason")
    pt: dict[str, Any] = {
        "schema": POINT_SCHEMA,
        "point_id": _check_clean_id(point_id, "point.point_id"),
        "x": _require_strict_int(x, "point.x"),
        "y": _canonical_number(_require_finite_number(y, "point.y")),
        "captured_at_utc": captured_at_utc,
        "flagged": f_bool,
        "flag_reason": f_reason,
        "source_ref": _check_source_ref(source_ref, "point.source_ref"),
    }
    pt["point_seal"] = compute_point_seal(pt)
    return pt


def _normalize_series(raw: Mapping[str, Any], *, min_resolution: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise LodAggregationFailure("type_error", "series must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_SERIES_INPUT_KEYS)
    if unknown:
        raise LodAggregationFailure("unknown_key", f"Unknown key(s) in series: {unknown}")
    required_no_seal = REQUIRED_SERIES_KEYS - {"series_seal"}
    missing = sorted(required_no_seal - set(raw.keys()))
    if missing:
        raise LodAggregationFailure("missing_field", f"series missing required field(s): {missing}")
    if raw["schema"] != SERIES_SCHEMA:
        raise LodAggregationFailure("invalid_schema", f"series.schema must be {SERIES_SCHEMA!r}")
    sid = _check_clean_id(raw["series_id"], "series.series_id")
    x_unit = _check_text_req(raw["x_unit"], "series.x_unit", max_len=64)
    y_unit = _check_text_req(raw["y_unit"], "series.y_unit", max_len=64)
    resolution = _require_strict_int(raw["resolution"], "series.resolution", lo=1, hi=MAX_RESOLUTION_CEILING)
    if resolution < min_resolution:
        raise LodAggregationFailure(
            "policy_floor_violation",
            f"series.resolution={resolution} is below policy.min_resolution={min_resolution}",
        )
    x_origin = _require_strict_int(raw["x_origin"], "series.x_origin")
    cap_ts = raw["captured_at_utc"]
    if cap_ts is not None:
        parse_iso_utc(cap_ts, "series.captured_at_utc")
    decl_lbl = _check_text_opt(raw.get("declared_label"), "series.declared_label", max_len=128)
    decl_scope = _check_text_opt(raw.get("declared_scope"), "series.declared_scope", max_len=128)

    seal = raw.get("series_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _SERIES_SEAL_RX.match(seal):
            raise LodAggregationFailure("invalid_series_seal", "series.series_seal malformed")
        expected = compute_series_seal(raw)
        if seal != expected:
            raise LodAggregationFailure("forged_series_seal", "series.series_seal mismatch against canonical body")
        sealed = True
    return (
        {
            "series_id": sid,
            "x_unit": x_unit,
            "y_unit": y_unit,
            "resolution": resolution,
            "x_origin": x_origin,
            "captured_at_utc": cap_ts,
            "declared_label": decl_lbl,
            "declared_scope": decl_scope,
            "series_seal": seal,
        },
        sealed,
    )


def _normalize_point(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise LodAggregationFailure("type_error", f"points[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_POINT_INPUT_KEYS)
    if unknown:
        raise LodAggregationFailure("unknown_key", f"Unknown key(s) in points[{idx}]: {unknown}")
    required_no_seal = REQUIRED_POINT_KEYS - {"point_seal"}
    missing = sorted(required_no_seal - set(raw.keys()))
    if missing:
        raise LodAggregationFailure("missing_field", f"points[{idx}] missing required field(s): {missing}")
    if raw["schema"] != POINT_SCHEMA:
        raise LodAggregationFailure("invalid_schema", f"points[{idx}].schema must be {POINT_SCHEMA!r}")
    pid = _check_clean_id(raw["point_id"], f"points[{idx}].point_id")
    x = _require_strict_int(raw["x"], f"points[{idx}].x")
    y = _canonical_number(_require_finite_number(raw["y"], f"points[{idx}].y"))
    cap_ts = raw["captured_at_utc"]
    parse_iso_utc(cap_ts, f"points[{idx}].captured_at_utc")
    flagged = _require_strict_bool(raw["flagged"], f"points[{idx}].flagged")
    flag_reason = _check_text_opt(raw["flag_reason"], f"points[{idx}].flag_reason", max_len=128)
    if flagged and flag_reason is None:
        raise LodAggregationFailure("missing_field", f"points[{idx}] flagged=true requires flag_reason")
    if not flagged and flag_reason is not None:
        raise LodAggregationFailure("contradictory_flag", f"points[{idx}] flagged=false cannot carry flag_reason")
    source_ref = _check_source_ref(raw["source_ref"], f"points[{idx}].source_ref")

    seal = raw.get("point_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _POINT_SEAL_RX.match(seal):
            raise LodAggregationFailure("invalid_point_seal", f"points[{idx}].point_seal malformed")
        expected = compute_point_seal(raw)
        if seal != expected:
            raise LodAggregationFailure("forged_point_seal", f"points[{idx}].point_seal mismatch against canonical body")
        sealed = True
    return (
        {
            "point_id": pid,
            "x": x,
            "y": y,
            "captured_at_utc": cap_ts,
            "flagged": flagged,
            "flag_reason": flag_reason,
            "source_ref": source_ref,
            "point_seal": seal,
        },
        sealed,
    )


def _point_anomaly_info(pt: Mapping[str, Any], policy: Mapping[str, Any]) -> tuple[bool, str | None, str | None]:
    """Determine anomaly flag from explicit point flag OR policy anomaly bounds."""
    y_dec = _to_decimal(pt["y"])
    lo_b = policy["anomaly_lower_bound"]
    hi_b = policy["anomaly_upper_bound"]
    out_of_bounds = (lo_b is not None and y_dec < _to_decimal(lo_b)) or (
        hi_b is not None and y_dec > _to_decimal(hi_b)
    )
    if pt["flagged"] and out_of_bounds:
        return True, pt["flag_reason"], "both"
    if pt["flagged"]:
        return True, pt["flag_reason"], "point_flag"
    if out_of_bounds:
        return True, "policy_anomaly_bound_exceeded", "policy_bound"
    return False, None, None


def _point_payload_key(pt: Mapping[str, Any]) -> tuple[Any, ...]:
    return (pt["x"], _to_decimal(pt["y"]), pt["captured_at_utc"], pt["flagged"], pt["flag_reason"], pt["source_ref"])


def _provenance_of(pt: Mapping[str, Any], *, is_flagged: bool) -> dict[str, Any]:
    return {
        "point_id": pt["point_id"],
        "x": pt["x"],
        "y": pt["y"],
        "source_ref": pt["source_ref"],
        "point_seal": pt["point_seal"],
        "flagged": is_flagged,
    }


def _aggregate_points(
    points: list[tuple[dict[str, Any], bool]],
    *,
    x_origin: int,
    resolution: int,
    policy: Mapping[str, Any],
) -> tuple[
    list[dict[str, Any]],
    dict[str, Any] | None,
    dict[str, Any] | None,
    list[str],
    list[int],
    dict[str, int],
]:
    """Deterministically deduplicate and aggregate points into origin-aligned buckets."""
    # Canonical sort makes shuffled input produce bit-for-bit identical output.
    # For duplicate point_ids, prefer sealed record if identical payload; raise on conflict.
    seen_by_id: dict[str, tuple[dict[str, Any], bool]] = {}
    dup_count_by_bucket: dict[int, int] = {}
    total_dup = 0
    for pt, sealed in sorted(points, key=lambda pair: (pair[0]["x"], pair[0]["point_id"], 0 if pair[1] else 1)):
        pid = pt["point_id"]
        if pid in seen_by_id:
            prev_pt, _ = seen_by_id[pid]
            if _point_payload_key(prev_pt) != _point_payload_key(pt):
                raise LodAggregationFailure(
                    "duplicate_point_conflict",
                    f"Duplicate point_id {pid!r} carries conflicting payload",
                )
            b_idx = (pt["x"] - x_origin) // resolution
            dup_count_by_bucket[b_idx] = dup_count_by_bucket.get(b_idx, 0) + 1
            total_dup += 1
        else:
            seen_by_id[pid] = (pt, sealed)

    grouped: dict[int, list[tuple[dict[str, Any], bool]]] = {}
    for pt, sealed in seen_by_id.values():
        b_idx = (pt["x"] - x_origin) // resolution
        grouped.setdefault(b_idx, []).append((pt, sealed))

    if len(grouped) > policy["max_buckets"]:
        raise LodAggregationFailure(
            "out_of_bounds",
            f"Occupied bucket count {len(grouped)} exceeds policy.max_buckets={policy['max_buckets']}",
        )

    buckets: list[dict[str, Any]] = []
    global_min_pair: tuple[Decimal, int, str, dict[str, Any]] | None = None
    global_max_pair: tuple[Decimal, int, str, dict[str, Any]] | None = None
    all_flagged_ids: list[str] = []
    flagged_bucket_indices: list[int] = []
    total_unsealed = 0
    total_flagged = 0

    for b_idx in sorted(grouped.keys()):
        items = sorted(grouped[b_idx], key=lambda pair: (pair[0]["x"], pair[0]["point_id"]))
        dec_sum = Decimal(0)
        min_pair: tuple[Decimal, int, str, dict[str, Any]] | None = None
        max_pair: tuple[Decimal, int, str, dict[str, Any]] | None = None
        b_flagged_ids: list[str] = []
        b_flagged_extremes: list[dict[str, Any]] = []
        b_unsealed = 0
        b_point_ids: list[str] = []

        for pt, sealed in items:
            b_point_ids.append(pt["point_id"])
            if not sealed:
                b_unsealed += 1
                total_unsealed += 1
            y_dec = _to_decimal(pt["y"])
            dec_sum += y_dec
            is_flag, f_reason, f_source = _point_anomaly_info(pt, policy)
            prov = _provenance_of(pt, is_flagged=is_flag)
            key = (y_dec, pt["x"], pt["point_id"])
            if min_pair is None or key < (min_pair[0], min_pair[1], min_pair[2]):
                min_pair = (y_dec, pt["x"], pt["point_id"], prov)
            if max_pair is None or key > (max_pair[0], max_pair[1], max_pair[2]):
                max_pair = (y_dec, pt["x"], pt["point_id"], prov)
            if global_min_pair is None or key < (global_min_pair[0], global_min_pair[1], global_min_pair[2]):
                global_min_pair = (y_dec, pt["x"], pt["point_id"], prov)
            if global_max_pair is None or key > (global_max_pair[0], global_max_pair[1], global_max_pair[2]):
                global_max_pair = (y_dec, pt["x"], pt["point_id"], prov)
            if is_flag:
                total_flagged += 1
                b_flagged_ids.append(pt["point_id"])
                all_flagged_ids.append(pt["point_id"])
                b_flagged_extremes.append(
                    {
                        "point_id": pt["point_id"],
                        "x": pt["x"],
                        "y": pt["y"],
                        "flag_reason": f_reason,
                        "source_ref": pt["source_ref"],
                        "anomaly_source": f_source,
                    }
                )

        assert min_pair is not None and max_pair is not None
        mean_dec = (dec_sum / Decimal(len(items))).quantize(MEAN_QUANTIZE, rounding=ROUND_HALF_EVEN)
        mean_val = _canonical_number(float(mean_dec))
        b_dups = dup_count_by_bucket.get(b_idx, 0)
        b_flagged_ids_sorted = sorted(b_flagged_ids)
        if b_flagged_ids_sorted:
            flagged_bucket_indices.append(b_idx)
        b_flagged_extremes_sorted = sorted(b_flagged_extremes, key=lambda d: (d["x"], d["point_id"]))
        buckets.append(
            {
                "bucket_index": b_idx,
                "bucket_start": x_origin + b_idx * resolution,
                "bucket_end": x_origin + (b_idx + 1) * resolution,
                "resolution": resolution,
                "count": len(items),
                "duplicate_dropped_from_count": b_dups,
                "raw_point_count": len(items) + b_dups,
                "min_value": min_pair[3]["y"],
                "min_provenance": min_pair[3],
                "max_value": max_pair[3]["y"],
                "max_provenance": max_pair[3],
                "mean_value": mean_val,
                "contains_flagged": bool(b_flagged_ids_sorted),
                "flagged_count": len(b_flagged_ids_sorted),
                "flagged_point_ids": b_flagged_ids_sorted,
                "flagged_extremes": b_flagged_extremes_sorted,
                "unsealed_point_count": b_unsealed,
                "point_ids": sorted(b_point_ids),
                "absence_claimable": False,
            }
        )

    gap_count = (
        (buckets[-1]["bucket_index"] - buckets[0]["bucket_index"] + 1) - len(buckets)
        if buckets
        else 0
    )
    denom = {
        "total_input_point_count": len(seen_by_id) + total_dup,
        "distinct_point_count": len(seen_by_id),
        "duplicate_point_count": total_dup,
        "dropped_point_count": 0,
        "bucket_count": len(buckets),
        "empty_gap_bucket_count": gap_count,
        "flagged_point_count": total_flagged,
        "flagged_bucket_count": len(flagged_bucket_indices),
        "unsealed_point_count": total_unsealed,
    }
    g_min = global_min_pair[3] if global_min_pair is not None else None
    g_max = global_max_pair[3] if global_max_pair is not None else None
    return buckets, g_min, g_max, sorted(all_flagged_ids), sorted(flagged_bucket_indices), denom


def evaluate_lod_aggregation(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = "fleet-gov-1",
    series: Mapping[str, Any] | None = None,
    points: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate a deterministic, extreme-preserving LOD aggregation over inert telemetry points."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_surf = _check_clean_id(surface, "surface") if surface is not None else None
    if eff_surf is not None:
        if eff_surf in DE_SCOPED_SURFACES:
            raise LodAggregationFailure("unsupported_surface", f"Surface {eff_surf!r} is de-scoped")
        if eff_surf not in VALID_SURFACES:
            raise LodAggregationFailure("unsupported_surface", f"Unknown surface: {eff_surf!r}")
    eff_fleet = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)

    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    if as_of_dt is not None and as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        raise LodAggregationFailure("future_timestamp", "as_of_utc exceeds current UTC time")

    reasons: list[str] = []
    contradictions: list[str] = []

    norm_series: dict[str, Any] | None = None
    series_sealed = False
    if series is not None:
        norm_series, series_sealed = _normalize_series(series, min_resolution=eff_policy["min_resolution"])
        if eff_lbl is None:
            eff_lbl = norm_series["declared_label"]
        if eff_scope is None:
            eff_scope = norm_series["declared_scope"]

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_surf is None:
        reasons.append("missing_surface")
    if eff_fleet is None:
        reasons.append("missing_fleet_id")
    if as_of_dt is None:
        reasons.append("missing_as_of_utc")
    if norm_series is None:
        reasons.append("missing_series")
    elif not series_sealed:
        reasons.append("unsealed_series")

    cap_ts = norm_series["captured_at_utc"] if norm_series is not None else None
    is_stale = False
    if norm_series is not None and cap_ts is None:
        reasons.append("missing_captured_at_utc")
    elif as_of_dt is not None and cap_ts is not None:
        cap_dt = parse_iso_utc(cap_ts, "series.captured_at_utc")
        age_s = (as_of_dt - cap_dt).total_seconds()
        if age_s < -MAX_FUTURE_SKEW_SECONDS:
            raise LodAggregationFailure("future_timestamp", "series.captured_at_utc exceeds as_of_utc")
        if age_s > eff_policy["max_record_age_seconds"]:
            is_stale = True
            reasons.append("stale_record")

    fleet_scope_claim = is_fleet_whole_scope(eff_scope)
    if fleet_scope_claim:
        contradictions.append("subset_presented_as_fleet_whole")
        reasons.append("subset_presented_as_fleet_whole")

    norm_points: list[tuple[dict[str, Any], bool]] = []
    if points is None:
        reasons.append("missing_points")
    elif isinstance(points, (str, bytes)) or not isinstance(points, Sequence):
        raise LodAggregationFailure("type_error", "points must be a sequence of point objects")
    else:
        if len(points) > eff_policy["max_points"]:
            raise LodAggregationFailure(
                "out_of_bounds",
                f"Point count {len(points)} exceeds policy.max_points={eff_policy['max_points']}",
            )
        for idx, raw_pt in enumerate(points):
            pt, pt_sealed = _normalize_point(raw_pt, idx)
            if as_of_dt is not None:
                pt_dt = parse_iso_utc(pt["captured_at_utc"], f"points[{idx}].captured_at_utc")
                pt_age = (as_of_dt - pt_dt).total_seconds()
                if pt_age < -MAX_FUTURE_SKEW_SECONDS:
                    raise LodAggregationFailure("future_timestamp", f"points[{idx}].captured_at_utc exceeds as_of_utc")
                if pt_age > eff_policy["max_record_age_seconds"]:
                    is_stale = True
                    if "stale_record" not in reasons:
                        reasons.append("stale_record")
            norm_points.append((pt, pt_sealed))

    x_origin = norm_series["x_origin"] if norm_series is not None else 0
    resolution = norm_series["resolution"] if norm_series is not None else None

    if norm_points and resolution is not None:
        buckets, global_min, global_max, flagged_ids, flagged_b_idxs, denom = _aggregate_points(
            norm_points,
            x_origin=x_origin,
            resolution=resolution,
            policy=eff_policy,
        )
    else:
        buckets = []
        global_min = None
        global_max = None
        flagged_ids = []
        flagged_b_idxs = []
        denom = {
            "total_input_point_count": len(norm_points),
            "distinct_point_count": 0,
            "duplicate_point_count": 0,
            "dropped_point_count": 0,
            "bucket_count": 0,
            "empty_gap_bucket_count": 0,
            "flagged_point_count": 0,
            "flagged_bucket_count": 0,
            "unsealed_point_count": sum(1 for _, s in norm_points if not s),
        }

    if denom["unsealed_point_count"] > 0:
        reasons.append("unsealed_points_present")
    if denom["duplicate_point_count"] > 0:
        reasons.append("duplicate_points_present")
    if denom["flagged_point_count"] > 0:
        reasons.append("flagged_anomalies_present")

    # Derive verdict strictly from shape (never from caller labels).
    if not norm_points:
        verdict = "unknown_empty_series"
        partial, complete, claim_blocked = True, False, True
        if "empty_series" not in reasons:
            reasons.append("empty_series")
    elif (
        eff_rid is None
        or eff_surf is None
        or eff_fleet is None
        or as_of_dt is None
        or norm_series is None
        or not series_sealed
        or cap_ts is None
        or denom["unsealed_point_count"] > 0
        or fleet_scope_claim
    ):
        verdict = "incomplete"
        partial, complete, claim_blocked = True, False, True
    elif is_stale:
        verdict = "stale_record"
        partial, complete, claim_blocked = True, False, True
    elif denom["flagged_point_count"] > 0:
        verdict = "partial_flagged_anomalies"
        partial, complete, claim_blocked = True, False, True
    elif denom["duplicate_point_count"] > 0:
        verdict = "partial_with_duplicates"
        partial, complete, claim_blocked = True, False, True
    else:
        verdict = "complete_aggregated"
        partial, complete, claim_blocked = False, True, False

    if eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS and verdict != "complete_aggregated":
        contradictions.append(f"favourable_label_{_norm_key(eff_lbl)}_contradicts_{verdict}")

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="lod_aggregation",
        candidate_verdict=verdict,
        records={"series": series, "points": points},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
    )
    if _rbg_lbl_red and type(declared_label) is str:
        declared_label = _rbg_safe_lbl
    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "unnamed-run",
        "surface": eff_surf or "unknown",
        "fleet_id": eff_fleet or "unknown",
        "series_id": norm_series["series_id"] if norm_series is not None else "unknown",
        "series_seal": norm_series["series_seal"] if norm_series is not None else None,
        "series_sealed": series_sealed,
        "x_unit": norm_series["x_unit"] if norm_series is not None else "unknown",
        "y_unit": norm_series["y_unit"] if norm_series is not None else "unknown",
        "x_origin": x_origin,
        "resolution": resolution,
        "view_mode": "aggregated",
        "empty_bucket_policy": "omitted_never_zero",
        "extremes_preserved_verbatim": True,
        "as_of_utc": as_of_utc,
        "captured_at_utc": cap_ts,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "partial": partial,
        "complete": complete,
        "claim_blocked": claim_blocked,
        "buckets": buckets,
        "global_min": global_min,
        "global_max": global_max,
        "flagged_point_ids": flagged_ids,
        "flagged_bucket_indices": flagged_b_idxs,
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "reasons": sorted(set(reasons)),
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": bool(contradictions),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(LOD_AGGREGATION_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_in_view_is_absence_in_data": False,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_provenance(prov: Any, label: str) -> dict[str, Any]:
    if not isinstance(prov, Mapping) or set(prov.keys()) != REQUIRED_PROVENANCE_KEYS:
        raise LodAggregationFailure("missing_report_fields", f"{label} missing/unknown provenance keys")
    _check_clean_id(prov["point_id"], f"{label}.point_id")
    _require_strict_int(prov["x"], f"{label}.x")
    _require_finite_number(prov["y"], f"{label}.y")
    _check_source_ref(prov["source_ref"], f"{label}.source_ref")
    _require_strict_bool(prov["flagged"], f"{label}.flagged")
    ps = prov["point_seal"]
    if ps is not None and (not isinstance(ps, str) or not _POINT_SEAL_RX.match(ps)):
        raise LodAggregationFailure("invalid_point_seal", f"{label}.point_seal malformed")
    return dict(prov)


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    """Cross-check seal, policy, buckets, extremes, flags, denominators, resolution, scope/label, and timestamps."""
    if not isinstance(report, Mapping):
        raise LodAggregationFailure("type_error", "report must be a mapping")
    unknown_keys = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown_keys:
        raise LodAggregationFailure("unknown_key", f"Unknown key(s) in evaluation report: {unknown_keys}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise LodAggregationFailure("missing_report_fields", f"Evaluation report missing required field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise LodAggregationFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "absence_in_view_is_absence_in_data", "fleet_wide_verified"):
        if report[must_false] is not False:
            raise LodAggregationFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in ("extremes_preserved_verbatim", "seals_are_unkeyed_tamper_evidence", "records_are_claims_not_attestation"):
        if report[must_true] is not True:
            raise LodAggregationFailure("invariant_violation", f"report.{must_true} must be strictly true")
    if report["view_mode"] != "aggregated":
        raise LodAggregationFailure("invariant_violation", "report.view_mode must be 'aggregated'")
    if report["empty_bucket_policy"] != "omitted_never_zero":
        raise LodAggregationFailure("invariant_violation", "report.empty_bucket_policy must be 'omitted_never_zero'")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise LodAggregationFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise LodAggregationFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise LodAggregationFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise LodAggregationFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if not isinstance(report["limitations"], list) or not report["limitations"] or not all(
        isinstance(x, str) and x.strip() for x in report["limitations"]
    ):
        raise LodAggregationFailure("missing_report_fields", "report.limitations must be a non-empty list of strings")
    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise LodAggregationFailure("missing_report_fields", "report.wired_surfaces must match WIRED_SURFACES")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise LodAggregationFailure("missing_report_fields", "report.de_scoped_surfaces must match DE_SCOPED_SURFACES")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise LodAggregationFailure("missing_report_fields", "report.unwired_surfaces_status must map de-scoped surfaces to unknown")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise LodAggregationFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")

    for bf in ("partial", "complete", "claim_blocked", "series_sealed", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise LodAggregationFailure("type_error", f"report.{bf} must be a strict bool")

    for sf in ("run_id", "surface", "fleet_id", "series_id", "x_unit", "y_unit"):
        if not isinstance(report[sf], str) or not report[sf].strip():
            raise LodAggregationFailure("type_error", f"report.{sf} must be a non-empty str")
    if report["surface"] in DE_SCOPED_SURFACES:
        raise LodAggregationFailure("unsupported_surface", f"report.surface cannot be de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES:
        if report["surface"] != "unknown" or verdict == "complete_aggregated" or "missing_surface" not in report["reasons"]:
            raise LodAggregationFailure("unsupported_surface", f"report.surface invalid: {report['surface']!r}")

    x_origin = _require_strict_int(report["x_origin"], "report.x_origin")
    res = report["resolution"]
    if res is not None:
        _require_strict_int(res, "report.resolution", lo=eff_policy["min_resolution"], hi=MAX_RESOLUTION_CEILING)

    ss = report["series_seal"]
    if ss is not None and (not isinstance(ss, str) or not _SERIES_SEAL_RX.match(ss)):
        raise LodAggregationFailure("invalid_series_seal", "report.series_seal malformed")
    if report["series_sealed"] and ss is None:
        raise LodAggregationFailure("rederivation_mismatch", "series_sealed=true requires non-null series_seal")

    if not isinstance(report["reasons"], list) or not all(isinstance(x, str) and x.strip() for x in report["reasons"]):
        raise LodAggregationFailure("type_error", "report.reasons must be a list of non-empty strings")
    if not isinstance(report["contradictions"], list) or not all(isinstance(x, str) and x.strip() for x in report["contradictions"]):
        raise LodAggregationFailure("type_error", "report.contradictions must be a list of non-empty strings")

    as_of_dt: datetime | None = None
    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise LodAggregationFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")
    if report["captured_at_utc"] is not None:
        cap_dt = parse_iso_utc(report["captured_at_utc"], "report.captured_at_utc")
        if as_of_dt is not None and (cap_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
            raise LodAggregationFailure("future_timestamp", "report.captured_at_utc exceeds as_of_utc")

    buckets = report["buckets"]
    if not isinstance(buckets, list):
        raise LodAggregationFailure("type_error", "report.buckets must be a list")
    if len(buckets) > eff_policy["max_buckets"]:
        raise LodAggregationFailure("out_of_bounds", "report.buckets exceeds policy.max_buckets")

    prev_idx: int | None = None
    sum_distinct = sum_dups = sum_flagged = sum_unsealed = 0
    derived_flagged_ids: list[str] = []
    derived_flagged_buckets: list[int] = []
    seen_all_pids: set[str] = set()
    g_min_expected: tuple[Decimal, int, str, dict[str, Any]] | None = None
    g_max_expected: tuple[Decimal, int, str, dict[str, Any]] | None = None

    for b in buckets:
        if not isinstance(b, Mapping) or set(b.keys()) != REQUIRED_BUCKET_KEYS:
            raise LodAggregationFailure("missing_report_fields", "Invalid bucket schema")
        if b["absence_claimable"] is not False:
            raise LodAggregationFailure("invariant_violation", "bucket.absence_claimable must be false")
        if res is None:
            raise LodAggregationFailure("rederivation_mismatch", "buckets present without declared resolution")
        b_idx = _require_strict_int(b["bucket_index"], "bucket.bucket_index")
        if prev_idx is not None and b_idx <= prev_idx:
            raise LodAggregationFailure("rederivation_mismatch", "buckets must be strictly sorted by unique bucket_index")
        prev_idx = b_idx
        if b["resolution"] != res:
            raise LodAggregationFailure("rederivation_mismatch", "bucket.resolution disagrees with report.resolution")
        if b["bucket_start"] != x_origin + b_idx * res or b["bucket_end"] != x_origin + (b_idx + 1) * res:
            raise LodAggregationFailure("rederivation_mismatch", "bucket boundaries disagree with x_origin/resolution")
        cnt = _require_strict_int(b["count"], "bucket.count", lo=1)
        dups = _require_strict_int(b["duplicate_dropped_from_count"], "bucket.duplicate_dropped_from_count", lo=0)
        raw_cnt = _require_strict_int(b["raw_point_count"], "bucket.raw_point_count", lo=1)
        if raw_cnt != cnt + dups:
            raise LodAggregationFailure("rederivation_mismatch", "bucket.raw_point_count != count + duplicate_dropped_from_count")

        pids = b["point_ids"]
        if not isinstance(pids, list) or len(pids) != cnt or pids != sorted(set(pids)):
            raise LodAggregationFailure("rederivation_mismatch", "bucket.point_ids must be sorted unique list of length count")
        for pid in pids:
            _check_clean_id(pid, "bucket.point_ids[]")
            if pid in seen_all_pids:
                raise LodAggregationFailure("rederivation_mismatch", f"Duplicate point_id across buckets: {pid!r}")
            seen_all_pids.add(pid)

        min_v = _require_finite_number(b["min_value"], "bucket.min_value")
        max_v = _require_finite_number(b["max_value"], "bucket.max_value")
        mean_v = _require_finite_number(b["mean_value"], "bucket.mean_value")
        min_d, max_d, mean_d = _to_decimal(min_v), _to_decimal(max_v), _to_decimal(mean_v)
        if min_d > max_d:
            raise LodAggregationFailure("rederivation_mismatch", "bucket.min_value > max_value")
        if mean_d < min_d - MEAN_QUANTIZE or mean_d > max_d + MEAN_QUANTIZE:
            raise LodAggregationFailure("rederivation_mismatch", "bucket.mean_value outside [min_value, max_value]")
        if cnt == 1:
            exp_mean = min_d.quantize(MEAN_QUANTIZE, rounding=ROUND_HALF_EVEN)
            if abs(mean_d - exp_mean) > MEAN_QUANTIZE:
                raise LodAggregationFailure("rederivation_mismatch", "single-point bucket.mean_value disagrees with min/max")
        elif cnt == 2:
            exp_mean = ((min_d + max_d) / Decimal(2)).quantize(MEAN_QUANTIZE, rounding=ROUND_HALF_EVEN)
            if abs(mean_d - exp_mean) > MEAN_QUANTIZE:
                raise LodAggregationFailure("rederivation_mismatch", "two-point bucket.mean_value disagrees with (min+max)/2")
        else:
            lo_possible = (((Decimal(cnt - 1) * min_d) + max_d) / Decimal(cnt)).quantize(MEAN_QUANTIZE, rounding=ROUND_HALF_EVEN)
            hi_possible = ((min_d + (Decimal(cnt - 1) * max_d)) / Decimal(cnt)).quantize(MEAN_QUANTIZE, rounding=ROUND_HALF_EVEN)
            if mean_d < lo_possible - MEAN_QUANTIZE or mean_d > hi_possible + MEAN_QUANTIZE:
                raise LodAggregationFailure("rederivation_mismatch", "bucket.mean_value outside mathematically feasible range")

        min_p = _verify_provenance(b["min_provenance"], "bucket.min_provenance")
        max_p = _verify_provenance(b["max_provenance"], "bucket.max_provenance")
        if min_p["y"] != min_v or min_p["point_id"] not in pids:
            raise LodAggregationFailure("rederivation_mismatch", "bucket.min_provenance disagrees with min_value/point_ids")
        if max_p["y"] != max_v or max_p["point_id"] not in pids:
            raise LodAggregationFailure("rederivation_mismatch", "bucket.max_provenance disagrees with max_value/point_ids")
        if (min_p["x"] - x_origin) // res != b_idx or (max_p["x"] - x_origin) // res != b_idx:
            raise LodAggregationFailure("rederivation_mismatch", "bucket extreme provenance x falls outside bucket")

        min_key = (min_d, min_p["x"], min_p["point_id"])
        max_key = (max_d, max_p["x"], max_p["point_id"])
        if g_min_expected is None or min_key < (g_min_expected[0], g_min_expected[1], g_min_expected[2]):
            g_min_expected = (min_d, min_p["x"], min_p["point_id"], min_p)
        if g_max_expected is None or max_key > (g_max_expected[0], g_max_expected[1], g_max_expected[2]):
            g_max_expected = (max_d, max_p["x"], max_p["point_id"], max_p)

        cf = _require_strict_bool(b["contains_flagged"], "bucket.contains_flagged")
        fc = _require_strict_int(b["flagged_count"], "bucket.flagged_count", lo=0)
        fids = b["flagged_point_ids"]
        fext = b["flagged_extremes"]
        if not isinstance(fids, list) or len(fids) != fc or fids != sorted(set(fids)):
            raise LodAggregationFailure("rederivation_mismatch", "bucket.flagged_point_ids disagrees with flagged_count")
        if not set(fids).issubset(set(pids)):
            raise LodAggregationFailure("rederivation_mismatch", "bucket.flagged_point_ids contains unknown point_id")
        if cf is not (fc > 0):
            raise LodAggregationFailure("rederivation_mismatch", "bucket.contains_flagged disagrees with flagged_count")
        if not isinstance(fext, list) or len(fext) != fc:
            raise LodAggregationFailure("rederivation_mismatch", "bucket.flagged_extremes disagrees with flagged_count")
        seen_fext_ids: list[str] = []
        for fe in fext:
            if not isinstance(fe, Mapping) or set(fe.keys()) != REQUIRED_FLAGGED_EXTREME_KEYS:
                raise LodAggregationFailure("missing_report_fields", "Invalid bucket.flagged_extremes entry schema")
            fpid = _check_clean_id(fe["point_id"], "flagged_extreme.point_id")
            fx = _require_strict_int(fe["x"], "flagged_extreme.x")
            fy = _require_finite_number(fe["y"], "flagged_extreme.y")
            if (fx - x_origin) // res != b_idx:
                raise LodAggregationFailure("rederivation_mismatch", "flagged_extreme.x falls outside bucket")
            if _to_decimal(fy) < min_d or _to_decimal(fy) > max_d:
                raise LodAggregationFailure("rederivation_mismatch", "flagged_extreme.y falls outside bucket [min, max]")
            _check_text_req(fe["flag_reason"], "flagged_extreme.flag_reason", max_len=128)
            _check_source_ref(fe["source_ref"], "flagged_extreme.source_ref")
            if fe["anomaly_source"] not in ("point_flag", "policy_bound", "both"):
                raise LodAggregationFailure("rederivation_mismatch", "flagged_extreme.anomaly_source invalid")
            seen_fext_ids.append(fpid)
        if sorted(seen_fext_ids) != fids:
            raise LodAggregationFailure("rederivation_mismatch", "flagged_extremes IDs disagree with flagged_point_ids")
        if (min_p["flagged"] and min_p["point_id"] not in fids) or (max_p["flagged"] and max_p["point_id"] not in fids):
            raise LodAggregationFailure("rederivation_mismatch", "flagged extreme missing from bucket.flagged_point_ids")
        if (min_p["point_id"] in fids and not min_p["flagged"]) or (max_p["point_id"] in fids and not max_p["flagged"]):
            raise LodAggregationFailure("rederivation_mismatch", "extreme provenance flagged disagrees with flagged_point_ids")

        unsp = _require_strict_int(b["unsealed_point_count"], "bucket.unsealed_point_count", lo=0, hi=cnt)
        sum_distinct += cnt
        sum_dups += dups
        sum_flagged += fc
        sum_unsealed += unsp
        derived_flagged_ids.extend(fids)
        if cf:
            derived_flagged_buckets.append(b_idx)

    # Check global extremes verbatim.
    exp_gmin = g_min_expected[3] if g_min_expected is not None else None
    exp_gmax = g_max_expected[3] if g_max_expected is not None else None
    if report["global_min"] != exp_gmin:
        raise LodAggregationFailure("rederivation_mismatch", "global_min disagrees with bucket min_provenance")
    if report["global_max"] != exp_gmax:
        raise LodAggregationFailure("rederivation_mismatch", "global_max disagrees with bucket max_provenance")
    if report["flagged_point_ids"] != sorted(derived_flagged_ids):
        raise LodAggregationFailure("rederivation_mismatch", "flagged_point_ids disagrees with buckets")
    if report["flagged_bucket_indices"] != sorted(derived_flagged_buckets):
        raise LodAggregationFailure("rederivation_mismatch", "flagged_bucket_indices disagrees with buckets")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise LodAggregationFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)
    exp_gap = (buckets[-1]["bucket_index"] - buckets[0]["bucket_index"] + 1) - len(buckets) if buckets else 0
    if denom["dropped_point_count"] != 0:
        raise LodAggregationFailure("rederivation_mismatch", "dropped_point_count must be 0")
    if denom["distinct_point_count"] != sum_distinct:
        raise LodAggregationFailure("rederivation_mismatch", "denominator.distinct_point_count disagrees with buckets")
    if denom["duplicate_point_count"] != sum_dups:
        raise LodAggregationFailure("rederivation_mismatch", "denominator.duplicate_point_count disagrees with buckets")
    if denom["total_input_point_count"] != sum_distinct + sum_dups:
        raise LodAggregationFailure("rederivation_mismatch", "denominator.total_input_point_count disagrees with distinct + duplicate")
    if denom["bucket_count"] != len(buckets):
        raise LodAggregationFailure("rederivation_mismatch", "denominator.bucket_count disagrees with buckets")
    if denom["empty_gap_bucket_count"] != exp_gap:
        raise LodAggregationFailure("rederivation_mismatch", "denominator.empty_gap_bucket_count disagrees with buckets")
    if denom["flagged_point_count"] != sum_flagged:
        raise LodAggregationFailure("rederivation_mismatch", "denominator.flagged_point_count disagrees with buckets")
    if denom["flagged_bucket_count"] != len(derived_flagged_buckets):
        raise LodAggregationFailure("rederivation_mismatch", "denominator.flagged_bucket_count disagrees with buckets")
    if denom["unsealed_point_count"] != sum_unsealed:
        raise LodAggregationFailure("rederivation_mismatch", "denominator.unsealed_point_count disagrees with buckets")
    if denom["total_input_point_count"] > eff_policy["max_points"]:
        raise LodAggregationFailure("rederivation_mismatch", "denominator.total_input_point_count exceeds policy.max_points")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise LodAggregationFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")
    decl_scope = report["declared_scope"]
    scope_is_fleet = is_fleet_whole_scope(decl_scope)
    if scope_is_fleet and "subset_presented_as_fleet_whole" not in report["contradictions"]:
        raise LodAggregationFailure("rederivation_mismatch", "dropped subset_presented_as_fleet_whole contradiction")
    decl_lbl = report["declared_label"]
    if isinstance(decl_lbl, str) and _norm_key(decl_lbl) in FAVOURABLE_LABELS and verdict != "complete_aggregated":
        expected_c = f"favourable_label_{_norm_key(decl_lbl)}_contradicts_{verdict}"
        if expected_c not in report["contradictions"]:
            raise LodAggregationFailure("rederivation_mismatch", f"dropped label contradiction {expected_c!r}")

    if verdict == "complete_aggregated":
        if (
            report["partial"] is not False
            or report["complete"] is not True
            or report["claim_blocked"] is not False
            or denom["distinct_point_count"] <= 0
            or denom["duplicate_point_count"] != 0
            or denom["flagged_point_count"] != 0
            or denom["unsealed_point_count"] != 0
            or not report["series_sealed"]
            or res is None
            or report["as_of_utc"] is None
            or report["captured_at_utc"] is None
            or scope_is_fleet
        ):
            raise LodAggregationFailure("rederivation_mismatch", "complete_aggregated invariants violated")
    else:
        if report["partial"] is not True or report["complete"] is not False or report["claim_blocked"] is not True:
            raise LodAggregationFailure("rederivation_mismatch", f"non-complete verdict {verdict!r} must be partial=true, complete=false, claim_blocked=true")
        if not report["reasons"]:
            raise LodAggregationFailure("rederivation_mismatch", f"non-complete verdict {verdict!r} cannot drop reasons")
        if verdict == "partial_flagged_anomalies" and denom["flagged_point_count"] <= 0:
            raise LodAggregationFailure("rederivation_mismatch", "partial_flagged_anomalies requires flagged_point_count > 0")
        if verdict == "partial_with_duplicates" and (denom["duplicate_point_count"] <= 0 or denom["flagged_point_count"] != 0):
            raise LodAggregationFailure("rederivation_mismatch", "partial_with_duplicates requires duplicates > 0 and flagged == 0")
        if verdict == "unknown_empty_series" and denom["distinct_point_count"] != 0:
            raise LodAggregationFailure("rederivation_mismatch", "unknown_empty_series requires distinct_point_count == 0")


def verify_lod_aggregation(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    series: Mapping[str, Any] | None = None,
    points: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source bucket/extreme cross-checks, replay bindings, and full source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = series is not None or points is not None
    if not source_supplied:
        for field, expected in (("run_id", run_id), ("surface", surface), ("fleet_id", fleet_id), ("as_of_utc", as_of_utc)):
            if expected is not None and report[field] != expected:
                raise LodAggregationFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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

    rederived = evaluate_lod_aggregation(
        run_id=run_id,
        surface=surface if surface is not None else "generic_fixture",
        fleet_id=fleet_id if fleet_id is not None else "fleet-gov-1",
        series=series,
        points=points,
        as_of_utc=as_of_utc,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise LodAggregationFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed report disagrees with re-derived buckets/extremes/verdicts from source records",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _verify_for_export(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> str:
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise LodAggregationFailure("type_error", "verify_source must be a mapping")
        verify_lod_aggregation(report, **verify_source)
        return "source_rederived"
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_lod_aggregation_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"lod_agg:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "loda_run_id", str(report["run_id"]))
    _add(subj, "loda_surface", str(report["surface"]))
    _add(subj, "loda_series_id", str(report["series_id"]))
    _add(subj, "loda_view_mode", str(report["view_mode"]))
    if report["resolution"] is not None:
        _add(subj, "loda_resolution", str(report["resolution"]))
    _add(subj, "loda_empty_bucket_policy", str(report["empty_bucket_policy"]))
    _add(subj, "loda_extremes_preserved_verbatim", "true")
    _add(subj, "loda_verdict", str(report["verdict"]))
    _add(subj, "loda_partial", str(bool(report["partial"])).lower())
    _add(subj, "loda_complete", str(bool(report["complete"])).lower())
    _add(subj, "loda_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "loda_fleet_wide_verified", "false")
    if report["global_min"] is not None:
        _add(subj, "loda_global_min_value", str(report["global_min"]["y"]))
        _add(subj, "loda_global_min_point_id", str(report["global_min"]["point_id"]))
    if report["global_max"] is not None:
        _add(subj, "loda_global_max_value", str(report["global_max"]["y"]))
        _add(subj, "loda_global_max_point_id", str(report["global_max"]["point_id"]))
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"loda_{k}", str(d[k]))
    for b in report["buckets"]:
        bs = f"{subj}:bucket:{b['bucket_index']}"
        _add(subj, "loda_has_bucket", bs)
        _add(bs, "loda_bucket_count", str(b["count"]))
        _add(bs, "loda_bucket_resolution", str(b["resolution"]))
        _add(bs, "loda_bucket_min_value", str(b["min_value"]))
        _add(bs, "loda_bucket_min_point_id", str(b["min_provenance"]["point_id"]))
        _add(bs, "loda_bucket_max_value", str(b["max_value"]))
        _add(bs, "loda_bucket_max_point_id", str(b["max_provenance"]["point_id"]))
        if export_verification == "source_rederived":
            _add(bs, "loda_bucket_mean_value", str(b["mean_value"]))
            _add(bs, "loda_bucket_mean_verification", "source_rederived")
        elif b["count"] <= 2:
            _add(bs, "loda_bucket_mean_value", str(b["mean_value"]))
            _add(bs, "loda_bucket_mean_verification", "rederived_from_exact_extremes")
        else:
            _add(bs, "loda_bucket_mean_value", "unknown_unverified_no_source")
            _add(bs, "loda_bucket_mean_verification", "unverified_seal_only_no_source")
        _add(bs, "loda_bucket_contains_flagged", str(bool(b["contains_flagged"])).lower())
        _add(bs, "loda_bucket_flagged_count", str(b["flagged_count"]))
        _add(bs, "loda_bucket_absence_claimable", "false")
    _add(subj, "loda_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    for c in report["contradictions"]:
        _add(subj, "loda_contradiction", str(c))
    _add(subj, "loda_export_verification", export_verification)
    _add(subj, "loda_absence_in_view_is_absence_in_data", "false")
    _add(subj, "loda_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "run_id": report["run_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "export_verification": export_verification,
        "triples": triples,
        "triple_count": len(triples),
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_in_view_is_absence_in_data": False,
        "absence_claimable": False,
    }


def _base_projection(report: Mapping[str, Any], *, surface_name: str, verify_source: Mapping[str, Any] | None) -> dict[str, Any]:
    export_verification = _verify_for_export(report, verify_source=verify_source)
    has_unverifiable_mean = export_verification != "source_rederived" and any(b["count"] >= 3 for b in report["buckets"])
    mean_verification_mode = (
        "source_rederived"
        if export_verification == "source_rederived"
        else ("unverified_seal_only_no_source" if has_unverifiable_mean else "rederived_from_exact_extremes")
    )
    return {
        "surface": surface_name,
        "run_id": report["run_id"],
        "series_id": report["series_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "partial": report["partial"],
        "complete": report["complete"],
        "claim_blocked": report["claim_blocked"],
        "view_mode": report["view_mode"],
        "resolution": report["resolution"],
        "empty_bucket_policy": report["empty_bucket_policy"],
        "extremes_preserved_verbatim": True,
        "global_min": report["global_min"],
        "global_max": report["global_max"],
        "flagged_point_ids": list(report["flagged_point_ids"]),
        "flagged_bucket_indices": list(report["flagged_bucket_indices"]),
        "denominator": dict(report["denominator"]),
        "contradictions": list(report["contradictions"]),
        "export_verification": export_verification,
        "bucket_means_verified": not has_unverifiable_mean,
        "mean_verification_mode": mean_verification_mode,
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_in_view_is_absence_in_data": False,
        "absence_claimable": False,
    }


def project_to_knowledge_image(report: Mapping[str, Any], *, verify_source: Mapping[str, Any] | None = None) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="knowledge_image", verify_source=verify_source)
    proj["claim_proven"] = False
    proj["bucket_count"] = report["denominator"]["bucket_count"]
    return proj


def project_to_budget_ledger(report: Mapping[str, Any], *, verify_source: Mapping[str, Any] | None = None) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="budget_ledger", verify_source=verify_source)
    proj["anomalies_averaged_away"] = False
    proj["flagged_spend_bucket_count"] = report["denominator"]["flagged_bucket_count"]
    return proj


def project_to_corpus_ingest(report: Mapping[str, Any], *, verify_source: Mapping[str, Any] | None = None) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="corpus_ingest", verify_source=verify_source)
    proj["duplicates_inflate_bucket_count"] = False
    proj["duplicate_point_count"] = report["denominator"]["duplicate_point_count"]
    return proj
