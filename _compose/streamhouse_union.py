"""Pure-stdlib live-vs-landed freshness & overlap de-duplication engine (Medallion #2 — streamhouse union).

Original stdlib implementation inspired by the *concept* of querying the same
logical stream live and landed in a lakehouse with per-key-range freshness
checks (in-lakehouse vs only-live vs only-landed vs unknown), overlap
de-duplication by declared business key + event identity with per-row
provenance, conflict surfacing (never silent last-wins), retention honesty
(expired live offsets leave the gap unknown and mark the landed copy as the
historical record), and bounded lag checks (``medallion-mining-2026-12-27.md``
#2 — no code copied, no Spark/Presto/Kafka/Iceberg/watsonx stack adopted;
offline records/fixtures only, no live connectors or stream consumers executed,
manifests parsed as inert JSON data and never executed):

- Per-(``source_id``, ``key_range_id``) freshness records: live count/offset,
  landed count/offset, gap keys enumerated (bounded) and counted, and status
  ``in_lakehouse`` / ``only_live`` / ``only_landed`` / ``unknown``. Unknown
  offsets never read caught-up.
- Union view: live + landed de-duplicated strictly by ``(business_key, event_id)``;
  overlap rows counted once with provenance ``live`` / ``landed`` / ``both`` per
  row; conflicting payloads for the same identity or ``(business_key, offset)``
  are surfaced explicitly and never silently resolved last-wins.
- Retention honesty: live source past retention or ``landed.head_offset <
  live.retention_floor_offset`` sets ``gap_status="unknown"``,
  ``landed_is_historical_record=True``, and ``absence_claimable=False``.
- Lag bounds: declared ``max_lag_seconds`` and ``max_offset_lag``; exceeded
  sets ``is_stale=True`` and blocks complete/fresh even if row counts match by
  coincidence.
- Policy floors block unknown keys at every level; ``null`` policy resolves
  strictly to bounded ``DEFAULT_POLICY`` (never weaker); strict types reject
  string-bools, bool-as-int, floats/NaN/Infinity, negative/zero/huge ints
  (``10**400``), and wrong-type timestamps/ids.
- Unkeyed SHA-256 seals (``shupl:``/``shusn:``/``shulv:``/``shuln:``/``shuev:``)
  are tamper-evident checksums, not keyed cryptographic signatures. Source
  re-derivation rejects consistently re-sealed disagreements when source records
  are supplied.
- ``absence_claimable`` is strictly ``False`` on every verdict, record, row,
  projection, and KG triple; ``unknown`` is never safe, absent, unrestricted,
  or complete.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import re
from typing import Any

from .record_binding_guard import (
    guard_surface_complete as _rbg_guard_surface_complete,
    sanitize_declared_label as _rbg_sanitize_declared_label,
)
from .scope_tokens import is_fleet_whole_scope

POLICY_SCHEMA = "streamhouse_union.policy/1"
SNAPSHOT_SCHEMA = "streamhouse_union.snapshot/1"
ROW_SCHEMA = "streamhouse_union.row/1"
EVALUATION_SCHEMA = "streamhouse_union.evaluation/1"
KG_TRIPLES_SCHEMA = "streamhouse_union.kg_triples/1"

POLICY_SEAL_PREFIX = "shupl:"
SNAPSHOT_SEAL_PREFIX = "shusn:"
LIVE_ROW_SEAL_PREFIX = "shulv:"
LANDED_ROW_SEAL_PREFIX = "shuln:"
EVAL_SEAL_PREFIX = "shuev:"

WIRED_SURFACES: tuple[str, ...] = (
    "portal_hub",
    "model_gateway",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_kafka_stream_consumer",
    "live_iceberg_table_scanner",
    "live_flink_streaming_job",
    "live_cdc_debezium_connector",
    "live_lakehouse_compactor",
)

LANES: frozenset[str] = frozenset({"live", "landed"})
FRESHNESS_RANGE_STATUSES: frozenset[str] = frozenset({"in_lakehouse", "only_live", "only_landed", "unknown"})
ROW_PROVENANCE_VALUES: frozenset[str] = frozenset({"live", "landed", "both"})

VERDICTS: frozenset[str] = frozenset(
    {
        "streamhouse_complete_verified",
        "streamhouse_partial_incomplete",
        "unknown_incomplete",
        "blocked_streamhouse_violation",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "live",
        "gold",
        "exactlyonce",
        "complete",
        "fresh",
        "healthy",
        "clean",
        "safe",
        "verified",
        "current",
        "latest",
        "caughtup",
        "synced",
        "inlakehouse",
        "allsources",
        "whole",
        "fleet",
        "absent",
        "zero",
        "ok",
        "pass",
    }
)

ALL_SOURCES_SCOPE_TOKENS: frozenset[str] = frozenset(
    {
        "all",
        "allsources",
        "allstreams",
        "allpartitions",
        "allranges",
        "entirestream",
        "wholestream",
        "wholesystem",
        "every",
        "everysource",
        "fleet",
        "fleetwide",
        "completestream",
    }
)

STREAMHOUSE_UNION_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (shupl:/shusn:/shulv:/shuln:/shuev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Stream snapshots, offsets, retention floors, and row event records are offline provenance claims, not live broker or lakehouse attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, record, union row, projection, and KG triple; expired live offsets or missing lanes leave gaps unknown and never prove absence.",
    "Pure-stdlib offline evaluator only (manifests parsed as inert JSON data, never executed); live_kafka_stream_consumer, live_iceberg_table_scanner, live_flink_streaming_job, live_cdc_debezium_connector, and live_lakehouse_compactor are de-scoped pending a separate bounds decision.",
    "No Spark, Presto/Trino, Kafka, Iceberg, Flink, or watsonx dependency or code is adopted; union de-duplication uses exact declared (business_key, event_id) identity and sha256 payload digests.",
    "When live retention expires, the landed copy is explicitly labeled as the historical record (landed_is_historical_record=true) and never presented as caught-up live truth.",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived.",
    "max_sources is bounded to [1, 256], max_rows_per_lane to [1, 100000], max_total_rows to [1, 1000000], max_gap_keys_enumerated to [1, 10000], max_lag_seconds to [1, 604800], max_offset_lag to [1, 1000000], max_snapshot_age_seconds to [60, 604800]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
    "Offline rows are bounded samples: interior offset gaps within [min_observed_offset, max_observed_offset] per lane are counted in unknown_offset_count and interior_offset_gap_count and block streamhouse_complete_verified; full offset contiguity outside the observed span (between retention_floor_offset and min_observed_offset, or between max_observed_offset and head_offset) is de-scoped in this row-sample model and explicitly flagged as a caveat.",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_SHA256_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^shupl:[0-9a-f]{64}$")
_SNAPSHOT_SEAL_RX = re.compile(r"^shusn:[0-9a-f]{64}$")
_LIVE_ROW_SEAL_RX = re.compile(r"^shulv:[0-9a-f]{64}$")
_LANDED_ROW_SEAL_RX = re.compile(r"^shuln:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^shuev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_SOURCES_FLOOR = 1
MAX_SOURCES_CEILING = 256
MAX_ROWS_PER_LANE_FLOOR = 1
MAX_ROWS_PER_LANE_CEILING = 100_000
MAX_TOTAL_ROWS_FLOOR = 1
MAX_TOTAL_ROWS_CEILING = 1_000_000
MAX_GAP_KEYS_FLOOR = 1
MAX_GAP_KEYS_CEILING = 10_000
MAX_LAG_SECONDS_FLOOR = 1
MAX_LAG_SECONDS_CEILING = 604_800
MAX_OFFSET_LAG_FLOOR = 1
MAX_OFFSET_LAG_CEILING = 1_000_000
MAX_SNAPSHOT_AGE_FLOOR = 60
MAX_SNAPSHOT_AGE_CEILING = 604_800
MAX_OFFSET_CEILING = 10**12

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_unknown_offset_caught_up",
    "allow_expired_retention_absence",
    "allow_overlap_double_count",
    "allow_last_wins_conflict",
    "allow_count_match_as_fresh",
    "allow_lag_bound_exceeded_fresh",
    "allow_future_offset",
    "allow_unsealed_snapshot",
    "allow_unsealed_row",
    "allow_subset_as_all_sources",
    "skip_snapshot_seal",
    "skip_row_seal",
    "skip_verification",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_unknown_offset_caught_up": False,
    "allow_expired_retention_absence": False,
    "allow_overlap_double_count": False,
    "allow_last_wins_conflict": False,
    "allow_count_match_as_fresh": False,
    "allow_lag_bound_exceeded_fresh": False,
    "allow_future_offset": False,
    "allow_unsealed_snapshot": False,
    "allow_unsealed_row": False,
    "allow_subset_as_all_sources": False,
    "skip_snapshot_seal": False,
    "skip_row_seal": False,
    "skip_verification": False,
    "trust_label": False,
    "max_sources": 64,
    "max_rows_per_lane": 1000,
    "max_total_rows": 5000,
    "max_gap_keys_enumerated": 100,
    "max_lag_seconds": 300,
    "max_offset_lag": 100,
    "max_snapshot_age_seconds": 3600,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_SNAPSHOT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "snapshot_id",
        "source_id",
        "key_range_id",
        "lane",
        "observed_at_utc",
        "head_offset",
        "retention_floor_offset",
        "retention_expired",
        "historical_record",
        "snapshot_seal",
    }
)
ALLOWED_SNAPSHOT_INPUT_KEYS: frozenset[str] = REQUIRED_SNAPSHOT_KEYS | frozenset(
    {"declared_row_count", "declared_label", "max_lag_seconds", "max_offset_lag"}
)

REQUIRED_ROW_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "row_id",
        "snapshot_seal",
        "source_id",
        "key_range_id",
        "lane",
        "business_key",
        "event_id",
        "offset",
        "payload_digest",
        "event_time_utc",
        "row_seal",
    }
)
ALLOWED_ROW_INPUT_KEYS: frozenset[str] = REQUIRED_ROW_KEYS | frozenset({"declared_label"})

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "snapshot_count",
        "key_range_count",
        "in_lakehouse_range_count",
        "only_live_range_count",
        "only_landed_range_count",
        "unknown_range_count",
        "retention_expired_range_count",
        "historical_record_only_count",
        "lag_exceeded_range_count",
        "unknown_offset_count",
        "future_offset_count",
        "live_row_count",
        "landed_row_count",
        "union_row_count",
        "overlap_row_count",
        "only_live_key_count",
        "only_landed_key_count",
        "gap_key_count",
        "conflict_count",
        "duplicate_row_count",
        "duplicate_snapshot_count",
        "supplied_count_mismatch_count",
        "count_match_different_keys_count",
        "unsealed_record_count",
        "missing_lane_range_count",
        "snapshot_seal_mismatch_count",
        "quarantined_row_count",
        "below_retention_floor_count",
        "interior_offset_gap_count",
        "live_historical_record_count",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "as_of_utc",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "is_stale",
        "all_declared_sources_included",
        "fleet_wide_verified",
        "freshness_audits",
        "union_rows",
        "conflicts",
        "denominator",
        "declared_label",
        "declared_scope",
        "refusals",
        "reasons",
        "contradictions",
        "caveats",
        "label_contradicts_shape",
        "wired_surfaces",
        "de_scoped_surfaces",
        "unwired_surfaces_status",
        "limitations",
        "offline_records_only",
        "manifest_parsed_never_executed",
        "live_connectors_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)


class StreamhouseUnionFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise StreamhouseUnionFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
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
        raise StreamhouseUnionFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def digest_payload(payload: Mapping[str, Any]) -> str:
    """Deterministically hash an inert JSON payload mapping into sha256:<64 hex>."""
    if not isinstance(payload, Mapping):
        raise StreamhouseUnionFailure("type_error", "payload must be a mapping")
    return f"sha256:{sha256_hex(canonical_json(dict(payload)))}"


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise StreamhouseUnionFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise StreamhouseUnionFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise StreamhouseUnionFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise StreamhouseUnionFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except StreamhouseUnionFailure:
        raise
    except Exception as exc:
        raise StreamhouseUnionFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int | None = None, hi: int | None = None) -> int:
    if not _is_strict_int(val):
        raise StreamhouseUnionFailure("type_error", f"{field} must be strict int (not bool/float/str)")
    if lo is not None and val < lo:
        raise StreamhouseUnionFailure("out_of_bounds", f"{field} must be >= {lo}")
    if hi is not None and val > hi:
        raise StreamhouseUnionFailure("out_of_bounds", f"{field} must be <= {hi}")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise StreamhouseUnionFailure("type_error", f"{field} must be strict bool")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise StreamhouseUnionFailure("invalid_identifier", f"{field} must match strict ASCII identifier pattern")
    return val


def _check_text_req(val: Any, field: str, *, max_len: int = 240) -> str:
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise StreamhouseUnionFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars)")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise StreamhouseUnionFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _check_text_opt(val: Any, field: str, *, max_len: int = 240) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise StreamhouseUnionFailure("type_error", f"{field} must be str or null")
    if not val.strip():
        return None
    if len(val) > max_len or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise StreamhouseUnionFailure("invalid_identifier", f"{field} must be printable ASCII (<={max_len} chars)")
    return val.strip()


def _check_sha256_digest_opt(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str) or not _SHA256_DIGEST_RX.match(val):
        raise StreamhouseUnionFailure("invalid_digest", f"{field} must be 'sha256:<64 lowercase hex>' or null")
    return val


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def _is_all_sources_scope(scope: str | None) -> bool:
    if not isinstance(scope, str) or not scope.strip():
        return False
    return is_fleet_whole_scope(scope) or _norm_key(scope) in ALL_SOURCES_SCOPE_TOKENS


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise StreamhouseUnionFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise StreamhouseUnionFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_snapshot_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "snapshot_seal"}
    return f"{SNAPSHOT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def _row_seal_prefix(lane: str) -> str:
    return LANDED_ROW_SEAL_PREFIX if lane == "landed" else LIVE_ROW_SEAL_PREFIX


def _row_seal_rx(lane: str) -> re.Pattern[str]:
    return _LANDED_ROW_SEAL_RX if lane == "landed" else _LIVE_ROW_SEAL_RX


def compute_row_seal(rec: Mapping[str, Any]) -> str:
    lane = str(rec.get("lane", ""))
    prefix = _row_seal_prefix(lane)
    body = {k: v for k, v in rec.items() if k != "row_seal"}
    return f"{prefix}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate and normalize policy; null policy resolves strictly to bounded DEFAULT_POLICY."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise StreamhouseUnionFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise StreamhouseUnionFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    bounds_map = {
        "max_sources": (MAX_SOURCES_FLOOR, MAX_SOURCES_CEILING),
        "max_rows_per_lane": (MAX_ROWS_PER_LANE_FLOOR, MAX_ROWS_PER_LANE_CEILING),
        "max_total_rows": (MAX_TOTAL_ROWS_FLOOR, MAX_TOTAL_ROWS_CEILING),
        "max_gap_keys_enumerated": (MAX_GAP_KEYS_FLOOR, MAX_GAP_KEYS_CEILING),
        "max_lag_seconds": (MAX_LAG_SECONDS_FLOOR, MAX_LAG_SECONDS_CEILING),
        "max_offset_lag": (MAX_OFFSET_LAG_FLOOR, MAX_OFFSET_LAG_CEILING),
        "max_snapshot_age_seconds": (MAX_SNAPSHOT_AGE_FLOOR, MAX_SNAPSHOT_AGE_CEILING),
    }
    for k, v in policy.items():
        if k == "schema":
            if v != POLICY_SCHEMA:
                raise StreamhouseUnionFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
            out[k] = v
        elif k in POLICY_FLOOR_FLAG_KEYS:
            if v is None:
                raise StreamhouseUnionFailure("null_policy_field", f"policy.{k} cannot be null")
            bv = _require_strict_bool(v, f"policy.{k}")
            if bv is not False:
                raise StreamhouseUnionFailure("policy_floor_violation", f"policy.{k} cannot be enabled (must be false)")
            out[k] = False
        elif k in bounds_map:
            if v is None:
                raise StreamhouseUnionFailure("null_policy_field", f"policy.{k} cannot be null")
            lo, hi = bounds_map[k]
            out[k] = _require_strict_int(v, f"policy.{k}", lo=lo, hi=hi)
    if out["max_rows_per_lane"] > out["max_total_rows"]:
        raise StreamhouseUnionFailure("out_of_bounds", "policy.max_rows_per_lane cannot exceed policy.max_total_rows")
    return out


def build_snapshot_record(
    *,
    snapshot_id: str,
    source_id: str,
    key_range_id: str,
    lane: str,
    observed_at_utc: str | None,
    head_offset: int | None,
    retention_floor_offset: int | None = None,
    retention_expired: bool = False,
    historical_record: bool = False,
    declared_row_count: int | None = None,
    declared_label: str | None = None,
    max_lag_seconds: int | None = None,
    max_offset_lag: int | None = None,
) -> dict[str, Any]:
    """Build and seal a live or landed source/key-range snapshot claim."""
    if observed_at_utc is not None:
        parse_iso_utc(observed_at_utc, "snapshot.observed_at_utc")
    lane_raw = _check_text_req(lane, "snapshot.lane", max_len=24).lower()
    lane_norm = lane_raw if lane_raw in LANES else "unknown"
    head_norm = (
        _require_strict_int(head_offset, "snapshot.head_offset", lo=0, hi=MAX_OFFSET_CEILING)
        if head_offset is not None
        else None
    )
    floor_norm = (
        _require_strict_int(retention_floor_offset, "snapshot.retention_floor_offset", lo=0, hi=MAX_OFFSET_CEILING)
        if retention_floor_offset is not None
        else None
    )
    rec: dict[str, Any] = {
        "schema": SNAPSHOT_SCHEMA,
        "snapshot_id": _check_clean_id(snapshot_id, "snapshot.snapshot_id"),
        "source_id": _check_clean_id(source_id, "snapshot.source_id"),
        "key_range_id": _check_clean_id(key_range_id, "snapshot.key_range_id"),
        "lane": lane_norm,
        "observed_at_utc": observed_at_utc,
        "head_offset": head_norm,
        "retention_floor_offset": floor_norm,
        "retention_expired": _require_strict_bool(retention_expired, "snapshot.retention_expired"),
        "historical_record": _require_strict_bool(historical_record, "snapshot.historical_record"),
    }
    if declared_row_count is not None:
        rec["declared_row_count"] = _require_strict_int(
            declared_row_count, "snapshot.declared_row_count", lo=0, hi=MAX_TOTAL_ROWS_CEILING
        )
    if declared_label is not None:
        rec["declared_label"] = _check_text_req(declared_label, "snapshot.declared_label", max_len=128)
    if max_lag_seconds is not None:
        rec["max_lag_seconds"] = _require_strict_int(
            max_lag_seconds, "snapshot.max_lag_seconds", lo=MAX_LAG_SECONDS_FLOOR, hi=MAX_LAG_SECONDS_CEILING
        )
    if max_offset_lag is not None:
        rec["max_offset_lag"] = _require_strict_int(
            max_offset_lag, "snapshot.max_offset_lag", lo=MAX_OFFSET_LAG_FLOOR, hi=MAX_OFFSET_LAG_CEILING
        )
    rec["snapshot_seal"] = compute_snapshot_seal(rec)
    return rec


def build_row_record(
    *,
    row_id: str,
    snapshot_seal: str,
    source_id: str,
    key_range_id: str,
    lane: str,
    business_key: str,
    event_id: str,
    offset: int | None,
    payload_digest: str | None,
    event_time_utc: str | None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Build and seal a live or landed row event record bound to its snapshot_seal."""
    if not isinstance(snapshot_seal, str) or not _SNAPSHOT_SEAL_RX.match(snapshot_seal):
        raise StreamhouseUnionFailure("invalid_snapshot_seal", "row.snapshot_seal must be 'shusn:<64 lowercase hex>'")
    if event_time_utc is not None:
        parse_iso_utc(event_time_utc, "row.event_time_utc")
    lane_raw = _check_text_req(lane, "row.lane", max_len=24).lower()
    lane_norm = lane_raw if lane_raw in LANES else "unknown"
    off_norm = (
        _require_strict_int(offset, "row.offset", lo=0, hi=MAX_OFFSET_CEILING) if offset is not None else None
    )
    rec: dict[str, Any] = {
        "schema": ROW_SCHEMA,
        "row_id": _check_clean_id(row_id, "row.row_id"),
        "snapshot_seal": snapshot_seal,
        "source_id": _check_clean_id(source_id, "row.source_id"),
        "key_range_id": _check_clean_id(key_range_id, "row.key_range_id"),
        "lane": lane_norm,
        "business_key": _check_clean_id(business_key, "row.business_key"),
        "event_id": _check_clean_id(event_id, "row.event_id"),
        "offset": off_norm,
        "payload_digest": _check_sha256_digest_opt(payload_digest, "row.payload_digest"),
        "event_time_utc": event_time_utc,
    }
    if declared_label is not None:
        rec["declared_label"] = _check_text_req(declared_label, "row.declared_label", max_len=128)
    rec["row_seal"] = compute_row_seal(rec)
    return rec


def _normalize_snapshot(raw: Any, idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise StreamhouseUnionFailure("type_error", f"snapshots[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_SNAPSHOT_INPUT_KEYS)
    if unknown:
        raise StreamhouseUnionFailure("unknown_key", f"Unknown key(s) in snapshots[{idx}]: {unknown}")
    missing = sorted((REQUIRED_SNAPSHOT_KEYS - {"snapshot_seal"}) - set(raw.keys()))
    if missing:
        raise StreamhouseUnionFailure("missing_field", f"snapshots[{idx}] missing field(s): {missing}")
    if raw["schema"] != SNAPSHOT_SCHEMA:
        raise StreamhouseUnionFailure("invalid_schema", f"snapshots[{idx}].schema must be {SNAPSHOT_SCHEMA!r}")
    obs = raw["observed_at_utc"]
    if obs is not None:
        parse_iso_utc(obs, f"snapshots[{idx}].observed_at_utc")
    lane_raw = _check_text_req(raw["lane"], f"snapshots[{idx}].lane", max_len=24).lower()
    lane_norm = lane_raw if lane_raw in LANES else "unknown"
    head_norm = (
        _require_strict_int(raw["head_offset"], f"snapshots[{idx}].head_offset", lo=0, hi=MAX_OFFSET_CEILING)
        if raw["head_offset"] is not None
        else None
    )
    floor_norm = (
        _require_strict_int(
            raw["retention_floor_offset"], f"snapshots[{idx}].retention_floor_offset", lo=0, hi=MAX_OFFSET_CEILING
        )
        if raw["retention_floor_offset"] is not None
        else None
    )
    decl_rc = raw.get("declared_row_count")
    if decl_rc is not None:
        decl_rc = _require_strict_int(decl_rc, f"snapshots[{idx}].declared_row_count", lo=0, hi=MAX_TOTAL_ROWS_CEILING)
    max_lag = raw.get("max_lag_seconds")
    if max_lag is not None:
        max_lag = _require_strict_int(
            max_lag, f"snapshots[{idx}].max_lag_seconds", lo=MAX_LAG_SECONDS_FLOOR, hi=MAX_LAG_SECONDS_CEILING
        )
    max_off_lag = raw.get("max_offset_lag")
    if max_off_lag is not None:
        max_off_lag = _require_strict_int(
            max_off_lag, f"snapshots[{idx}].max_offset_lag", lo=MAX_OFFSET_LAG_FLOOR, hi=MAX_OFFSET_LAG_CEILING
        )
    seal = raw.get("snapshot_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _SNAPSHOT_SEAL_RX.match(seal):
            raise StreamhouseUnionFailure("invalid_snapshot_seal", f"snapshots[{idx}].snapshot_seal malformed")
        if compute_snapshot_seal(raw) != seal:
            raise StreamhouseUnionFailure("forged_snapshot_seal", f"snapshots[{idx}].snapshot_seal mismatch")
        sealed = True
    return (
        {
            "snapshot_id": _check_clean_id(raw["snapshot_id"], f"snapshots[{idx}].snapshot_id"),
            "source_id": _check_clean_id(raw["source_id"], f"snapshots[{idx}].source_id"),
            "key_range_id": _check_clean_id(raw["key_range_id"], f"snapshots[{idx}].key_range_id"),
            "lane": lane_norm,
            "observed_at_utc": obs,
            "head_offset": head_norm,
            "retention_floor_offset": floor_norm,
            "retention_expired": _require_strict_bool(raw["retention_expired"], f"snapshots[{idx}].retention_expired"),
            "historical_record": _require_strict_bool(raw["historical_record"], f"snapshots[{idx}].historical_record"),
            "declared_row_count": decl_rc,
            "declared_label": _check_text_opt(raw.get("declared_label"), f"snapshots[{idx}].declared_label", max_len=128),
            "max_lag_seconds": max_lag,
            "max_offset_lag": max_off_lag,
            "snapshot_seal": seal,
        },
        sealed,
    )


def _snapshot_payload_key(obj: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        obj["source_id"],
        obj["key_range_id"],
        obj["lane"],
        obj["observed_at_utc"],
        obj["head_offset"],
        obj["retention_floor_offset"],
        obj["retention_expired"],
        obj["historical_record"],
        obj["declared_row_count"],
        obj["declared_label"],
        obj["max_lag_seconds"],
        obj["max_offset_lag"],
    )


def _normalize_row(raw: Any, idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise StreamhouseUnionFailure("type_error", f"rows[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_ROW_INPUT_KEYS)
    if unknown:
        raise StreamhouseUnionFailure("unknown_key", f"Unknown key(s) in rows[{idx}]: {unknown}")
    missing = sorted((REQUIRED_ROW_KEYS - {"row_seal"}) - set(raw.keys()))
    if missing:
        raise StreamhouseUnionFailure("missing_field", f"rows[{idx}] missing field(s): {missing}")
    if raw["schema"] != ROW_SCHEMA:
        raise StreamhouseUnionFailure("invalid_schema", f"rows[{idx}].schema must be {ROW_SCHEMA!r}")
    ss = raw["snapshot_seal"]
    if not isinstance(ss, str) or not _SNAPSHOT_SEAL_RX.match(ss):
        raise StreamhouseUnionFailure("invalid_snapshot_seal", f"rows[{idx}].snapshot_seal malformed")
    ev_ts = raw["event_time_utc"]
    if ev_ts is not None:
        parse_iso_utc(ev_ts, f"rows[{idx}].event_time_utc")
    lane_raw = _check_text_req(raw["lane"], f"rows[{idx}].lane", max_len=24).lower()
    lane_norm = lane_raw if lane_raw in LANES else "unknown"
    off_norm = (
        _require_strict_int(raw["offset"], f"rows[{idx}].offset", lo=0, hi=MAX_OFFSET_CEILING)
        if raw["offset"] is not None
        else None
    )
    seal = raw.get("row_seal")
    sealed = False
    if seal is not None:
        rx = _row_seal_rx(lane_norm)
        if not isinstance(seal, str) or not rx.match(seal):
            raise StreamhouseUnionFailure("invalid_row_seal", f"rows[{idx}].row_seal malformed or wrong lane prefix")
        if compute_row_seal(raw) != seal:
            raise StreamhouseUnionFailure("forged_row_seal", f"rows[{idx}].row_seal mismatch")
        sealed = True
    return (
        {
            "row_id": _check_clean_id(raw["row_id"], f"rows[{idx}].row_id"),
            "snapshot_seal": ss,
            "source_id": _check_clean_id(raw["source_id"], f"rows[{idx}].source_id"),
            "key_range_id": _check_clean_id(raw["key_range_id"], f"rows[{idx}].key_range_id"),
            "lane": lane_norm,
            "business_key": _check_clean_id(raw["business_key"], f"rows[{idx}].business_key"),
            "event_id": _check_clean_id(raw["event_id"], f"rows[{idx}].event_id"),
            "offset": off_norm,
            "payload_digest": _check_sha256_digest_opt(raw["payload_digest"], f"rows[{idx}].payload_digest"),
            "event_time_utc": ev_ts,
            "declared_label": _check_text_opt(raw.get("declared_label"), f"rows[{idx}].declared_label", max_len=128),
            "row_seal": seal,
        },
        sealed,
    )


def _row_payload_key(obj: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        obj["snapshot_seal"],
        obj["source_id"],
        obj["key_range_id"],
        obj["lane"],
        obj["business_key"],
        obj["event_id"],
        obj["offset"],
        obj["payload_digest"],
        obj["event_time_utc"],
        obj["declared_label"],
    )


def evaluate_streamhouse_union(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    snapshots: Sequence[Mapping[str, Any]] | None = None,
    rows: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_total_sources: int | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate live-vs-landed freshness and overlap-deduplicated streamhouse union over offline records."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_node = _check_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)
    decl_total = (
        _require_strict_int(declared_total_sources, "declared_total_sources", lo=0, hi=MAX_SOURCES_CEILING)
        if declared_total_sources is not None
        else None
    )

    reasons: list[str] = []
    refusals: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []

    if surface is None:
        eff_surf: str | None = None
        reasons.append("missing_surface")
    else:
        s_clean = _check_clean_id(surface, "surface")
        if s_clean in DE_SCOPED_SURFACES:
            raise StreamhouseUnionFailure("unsupported_surface", f"Surface {s_clean!r} is de-scoped (offline records only)")
        if s_clean not in VALID_SURFACES:
            raise StreamhouseUnionFailure("unsupported_surface", f"Unknown surface {s_clean!r}")
        eff_surf = s_clean

    as_of_dt: datetime | None = None
    if as_of_utc is None:
        reasons.append("missing_as_of_utc")
    else:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise StreamhouseUnionFailure("future_timestamp", "as_of_utc exceeds current UTC time beyond allowed skew")

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_node is None:
        reasons.append("missing_node_id")

    unsealed_record_count = 0
    dup_snapshot_count = 0
    dup_row_count = 0
    unknown_lane_present = False
    is_stale = False
    snapshot_seal_mismatch_count = 0
    quarantined_row_count = 0
    future_offset_count = 0
    unknown_offset_count = 0
    supplied_count_mismatch_count = 0
    below_retention_floor_count = 0
    interior_offset_gap_count = 0
    live_historical_record_count = 0

    # 1. Normalize snapshots.
    snap_by_range_lane: dict[tuple[str, str, str], tuple[dict[str, Any], bool]] = {}
    seen_snap_ids: dict[str, tuple[Any, ...]] = {}
    all_ranges: set[tuple[str, str]] = set()
    all_sources: set[str] = set()

    if snapshots is None:
        reasons.append("missing_snapshots")
    else:
        if isinstance(snapshots, (str, bytes)) or not isinstance(snapshots, Sequence):
            raise StreamhouseUnionFailure("type_error", "snapshots must be a sequence")
        if len(snapshots) > eff_policy["max_sources"] * 2:
            raise StreamhouseUnionFailure("out_of_bounds", f"snapshots exceeds max_sources*2={eff_policy['max_sources'] * 2}")
        for idx, raw_s in enumerate(snapshots):
            s_obj, s_sealed = _normalize_snapshot(raw_s, idx)
            sid_rec = s_obj["snapshot_id"]
            if sid_rec in seen_snap_ids:
                if seen_snap_ids[sid_rec] != _snapshot_payload_key(s_obj):
                    raise StreamhouseUnionFailure("conflicting_duplicate_snapshot", f"Conflicting duplicate snapshot_id {sid_rec!r}")
                dup_snapshot_count += 1
                reasons.append("duplicate_snapshot_record")
                continue
            seen_snap_ids[sid_rec] = _snapshot_payload_key(s_obj)
            all_sources.add(s_obj["source_id"])
            if s_obj["lane"] == "unknown":
                unknown_lane_present = True
                reasons.append("unknown_lane")
            rk = (s_obj["source_id"], s_obj["key_range_id"])
            all_ranges.add(rk)
            rkl = (s_obj["source_id"], s_obj["key_range_id"], s_obj["lane"])
            if rkl in snap_by_range_lane:
                existing, _ = snap_by_range_lane[rkl]
                if _snapshot_payload_key(existing) != _snapshot_payload_key(s_obj):
                    raise StreamhouseUnionFailure("conflicting_duplicate_snapshot", f"Conflicting duplicate snapshot for {rkl!r}")
                dup_snapshot_count += 1
                reasons.append("duplicate_snapshot_record")
                continue
            snap_by_range_lane[rkl] = (s_obj, s_sealed)
            if not s_sealed:
                unsealed_record_count += 1
                reasons.append("unsealed_snapshot_record")
            if s_obj["observed_at_utc"] is not None and as_of_dt is not None:
                obs_dt = parse_iso_utc(s_obj["observed_at_utc"], f"snapshot.{sid_rec}.observed_at_utc")
                if (obs_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                    raise StreamhouseUnionFailure("future_timestamp", f"snapshot {sid_rec!r} observed_at_utc exceeds as_of_utc")

    if len(all_sources) > eff_policy["max_sources"]:
        raise StreamhouseUnionFailure("out_of_bounds", f"distinct sources exceed max_sources={eff_policy['max_sources']}")

    # 2. Normalize rows.
    seen_row_ids: dict[str, tuple[Any, ...]] = {}
    rows_by_range_lane: dict[tuple[str, str, str], list[tuple[dict[str, Any], bool]]] = {}

    if rows is None:
        reasons.append("missing_rows")
    else:
        if isinstance(rows, (str, bytes)) or not isinstance(rows, Sequence):
            raise StreamhouseUnionFailure("type_error", "rows must be a sequence")
        if len(rows) > eff_policy["max_total_rows"] * 2:
            raise StreamhouseUnionFailure("out_of_bounds", "rows exceeds policy total bound")
        for idx, raw_r in enumerate(rows):
            r_obj, r_sealed = _normalize_row(raw_r, idx)
            rid = r_obj["row_id"]
            if rid in seen_row_ids:
                if seen_row_ids[rid] != _row_payload_key(r_obj):
                    raise StreamhouseUnionFailure("conflicting_duplicate_row", f"Conflicting duplicate row_id {rid!r}")
                dup_row_count += 1
                reasons.append("duplicate_row_record")
                continue
            seen_row_ids[rid] = _row_payload_key(r_obj)
            all_sources.add(r_obj["source_id"])
            all_ranges.add((r_obj["source_id"], r_obj["key_range_id"]))
            if r_obj["lane"] == "unknown":
                unknown_lane_present = True
                reasons.append("unknown_lane")
                quarantined_row_count += 1
            if not r_sealed:
                unsealed_record_count += 1
                reasons.append("unsealed_row_record")
            if r_obj["event_time_utc"] is not None and as_of_dt is not None:
                ev_dt = parse_iso_utc(r_obj["event_time_utc"], f"row.{rid}.event_time_utc")
                if (ev_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                    raise StreamhouseUnionFailure("future_timestamp", f"row {rid!r} event_time_utc exceeds as_of_utc")
            rkl = (r_obj["source_id"], r_obj["key_range_id"], r_obj["lane"])
            rows_by_range_lane.setdefault(rkl, []).append((r_obj, r_sealed))

    if len(all_sources) > eff_policy["max_sources"]:
        raise StreamhouseUnionFailure("out_of_bounds", f"distinct sources exceed max_sources={eff_policy['max_sources']}")

    # 3. Per-(source_id, key_range_id) freshness audit and union de-duplication.
    freshness_audits: list[dict[str, Any]] = []
    union_rows: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []

    in_lakehouse_range_count = 0
    only_live_range_count = 0
    only_landed_range_count = 0
    unknown_range_count = 0
    retention_expired_range_count = 0
    historical_record_only_count = 0
    lag_exceeded_range_count = 0
    total_live_rows = 0
    total_landed_rows = 0
    total_overlap_rows = 0
    total_only_live_keys = 0
    total_only_landed_keys = 0
    count_match_different_keys_count = 0
    missing_lane_range_count = 0

    for source_id, key_range_id in sorted(all_ranges):
        live_snap_entry = snap_by_range_lane.get((source_id, key_range_id, "live"))
        landed_snap_entry = snap_by_range_lane.get((source_id, key_range_id, "landed"))
        live_snap = live_snap_entry[0] if live_snap_entry is not None else None
        landed_snap = landed_snap_entry[0] if landed_snap_entry is not None else None

        live_rows_raw = sorted(
            rows_by_range_lane.get((source_id, key_range_id, "live"), []),
            key=lambda pair: (pair[0]["business_key"], pair[0]["event_id"], pair[0]["row_id"]),
        )
        landed_rows_raw = sorted(
            rows_by_range_lane.get((source_id, key_range_id, "landed"), []),
            key=lambda pair: (pair[0]["business_key"], pair[0]["event_id"], pair[0]["row_id"]),
        )
        if len(live_rows_raw) > eff_policy["max_rows_per_lane"]:
            raise StreamhouseUnionFailure("out_of_bounds", f"live rows for {source_id}:{key_range_id} exceed max_rows_per_lane")
        if len(landed_rows_raw) > eff_policy["max_rows_per_lane"]:
            raise StreamhouseUnionFailure("out_of_bounds", f"landed rows for {source_id}:{key_range_id} exceed max_rows_per_lane")

        flags: list[str] = []
        if live_snap is None or landed_snap is None:
            missing_lane_range_count += 1
            flags.append("missing_lane_snapshot")
            reasons.append("missing_lane_snapshot")

        # Validate per-lane snapshot bindings, declared counts, offsets, and ages.
        range_max_lag = eff_policy["max_lag_seconds"]
        range_max_off_lag = eff_policy["max_offset_lag"]
        for sn in (live_snap, landed_snap):
            if sn is not None:
                if sn["max_lag_seconds"] is not None:
                    range_max_lag = min(range_max_lag, sn["max_lag_seconds"])
                if sn["max_offset_lag"] is not None:
                    range_max_off_lag = min(range_max_off_lag, sn["max_offset_lag"])

        range_unknown_offset = False
        range_future_offset = False
        range_lag_exceeded = False
        range_age_stale = False
        range_below_floor_count = 0
        range_interior_offset_gap_count = 0
        live_below_floor = False
        live_marked_historical = False

        for lane_name, sn, lane_pairs in (("live", live_snap, live_rows_raw), ("landed", landed_snap, landed_rows_raw)):
            if sn is not None:
                if sn["head_offset"] is None:
                    range_unknown_offset = True
                    unknown_offset_count += 1
                    flags.append(f"{lane_name}_head_offset_unknown")
                    reasons.append("unknown_offset")
                if sn["retention_floor_offset"] is not None and sn["head_offset"] is not None and sn["head_offset"] < sn["retention_floor_offset"]:
                    range_unknown_offset = True
                    unknown_offset_count += 1
                    range_below_floor_count += 1
                    below_retention_floor_count += 1
                    if lane_name == "live":
                        live_below_floor = True
                    flags.append(f"{lane_name}_head_below_retention_floor")
                    reasons.append("head_below_retention_floor")
                    contradictions.append(
                        f"{lane_name}_head_below_retention_floor:{source_id}:{key_range_id}:{sn['head_offset']}<{sn['retention_floor_offset']}"
                    )
                if lane_name == "live" and sn["historical_record"]:
                    live_marked_historical = True
                    live_historical_record_count += 1
                    flags.append("live_snapshot_marked_historical_record")
                    reasons.append("live_snapshot_marked_historical")
                    contradictions.append(f"live_snapshot_historical_record_contradicts_live:{source_id}:{key_range_id}")
                if sn["observed_at_utc"] is None:
                    flags.append(f"{lane_name}_observed_at_missing")
                    reasons.append("missing_snapshot_timestamp")
                    range_age_stale = True
                    is_stale = True
                elif as_of_dt is not None:
                    s_dt = parse_iso_utc(sn["observed_at_utc"], f"{lane_name}.observed_at_utc")
                    if (as_of_dt - s_dt).total_seconds() > eff_policy["max_snapshot_age_seconds"]:
                        flags.append(f"{lane_name}_snapshot_stale")
                        reasons.append("stale_snapshot")
                        range_age_stale = True
                        is_stale = True
                if sn["declared_row_count"] is not None and sn["declared_row_count"] != len(lane_pairs):
                    supplied_count_mismatch_count += 1
                    flags.append(f"{lane_name}_supplied_count_mismatch")
                    refusals.append("supplied_count_disagrees_with_rows")
                    contradictions.append(
                        f"supplied_{lane_name}_count_mismatch:{source_id}:{key_range_id}:declared={sn['declared_row_count']}:actual={len(lane_pairs)}"
                    )
            lane_offsets: set[int] = set()
            for r_obj, _ in lane_pairs:
                if sn is None:
                    snapshot_seal_mismatch_count += 1
                    quarantined_row_count += 1
                    flags.append(f"{lane_name}_row_missing_snapshot")
                    refusals.append("snapshot_seal_mismatch")
                elif sn["snapshot_seal"] is not None and r_obj["snapshot_seal"] != sn["snapshot_seal"]:
                    snapshot_seal_mismatch_count += 1
                    quarantined_row_count += 1
                    flags.append(f"{lane_name}_row_snapshot_seal_mismatch")
                    refusals.append("snapshot_seal_mismatch")
                    contradictions.append(f"row_snapshot_seal_mismatch:{r_obj['row_id']}")
                if r_obj["offset"] is None:
                    range_unknown_offset = True
                    unknown_offset_count += 1
                    flags.append(f"{lane_name}_row_offset_unknown")
                    reasons.append("unknown_offset")
                else:
                    lane_offsets.add(r_obj["offset"])
                    if sn is not None and sn["head_offset"] is not None and r_obj["offset"] > sn["head_offset"]:
                        range_future_offset = True
                        future_offset_count += 1
                        flags.append(f"{lane_name}_future_offset")
                        refusals.append("future_offset_refused")
                        contradictions.append(
                            f"future_offset:{source_id}:{key_range_id}:{lane_name}:{r_obj['row_id']}:{r_obj['offset']}>{sn['head_offset']}"
                        )
                    if sn is not None and sn["retention_floor_offset"] is not None and r_obj["offset"] < sn["retention_floor_offset"]:
                        range_below_floor_count += 1
                        below_retention_floor_count += 1
                        range_unknown_offset = True
                        unknown_offset_count += 1
                        if lane_name == "live":
                            live_below_floor = True
                        flags.append(f"{lane_name}_row_below_retention_floor")
                        reasons.append("row_below_retention_floor")
                        contradictions.append(
                            f"{lane_name}_row_below_retention_floor:{source_id}:{key_range_id}:{r_obj['row_id']}:{r_obj['offset']}<{sn['retention_floor_offset']}"
                        )
            if len(lane_offsets) >= 2:
                min_off = min(lane_offsets)
                max_off = max(lane_offsets)
                interior_gap = (max_off - min_off + 1) - len(lane_offsets)
                if interior_gap > 0:
                    range_interior_offset_gap_count += interior_gap
                    interior_offset_gap_count += interior_gap
                    range_unknown_offset = True
                    unknown_offset_count += interior_gap
                    flags.append(f"{lane_name}_interior_offset_gap")
                    reasons.append("offset_gap_detected")
            if sn is not None and lane_offsets:
                min_off = min(lane_offsets)
                max_off = max(lane_offsets)
                floor_gap = sn["retention_floor_offset"] is not None and min_off > sn["retention_floor_offset"]
                head_gap = sn["head_offset"] is not None and max_off < sn["head_offset"]
                if floor_gap or head_gap:
                    caveats.append(f"offset_sample_outside_observed_span_not_certified:{source_id}:{key_range_id}:{lane_name}")

        # Deduplicate within each lane by (business_key, event_id), surfacing conflicts (never last-wins).
        def _index_lane(
            lane_name: str,
            lane_pairs: list[tuple[dict[str, Any], bool]],
            src_id: str,
            kr_id: str,
            lane_flags: list[str],
        ) -> dict[tuple[str, str], dict[str, Any]]:
            nonlocal dup_row_count
            idx_map: dict[tuple[str, str], dict[str, Any]] = {}
            by_bk_off: dict[tuple[str, int], dict[str, Any]] = {}
            for r_obj, _ in lane_pairs:
                ident = (r_obj["business_key"], r_obj["event_id"])
                if ident in idx_map:
                    prev = idx_map[ident]
                    if prev["payload_digest"] == r_obj["payload_digest"] and prev["payload_digest"] is not None and prev["offset"] == r_obj["offset"]:
                        dup_row_count += 1
                        lane_flags.append(f"{lane_name}_duplicate_row_deduped")
                        reasons.append("duplicate_row_record")
                    else:
                        conflicts.append(
                            {
                                "source_id": src_id,
                                "key_range_id": kr_id,
                                "business_key": r_obj["business_key"],
                                "event_id": r_obj["event_id"],
                                "conflict_kind": f"same_lane_{lane_name}_payload_conflict",
                                "live_payload_digest": prev["payload_digest"] if lane_name == "live" else None,
                                "landed_payload_digest": prev["payload_digest"] if lane_name == "landed" else None,
                                "conflicting_payload_digest": r_obj["payload_digest"],
                                "resolution": "surfaced_not_last_wins",
                                "absence_claimable": False,
                            }
                        )
                        refusals.append("conflicting_payload_refused")
                    continue
                if r_obj["offset"] is not None:
                    bk_off = (r_obj["business_key"], r_obj["offset"])
                    if bk_off in by_bk_off:
                        prev_o = by_bk_off[bk_off]
                        if prev_o["payload_digest"] != r_obj["payload_digest"] or prev_o["payload_digest"] is None:
                            conflicts.append(
                                {
                                    "source_id": src_id,
                                    "key_range_id": kr_id,
                                    "business_key": r_obj["business_key"],
                                    "event_id": f"{prev_o['event_id']}|{r_obj['event_id']}",
                                    "conflict_kind": f"same_lane_{lane_name}_offset_conflict",
                                    "live_payload_digest": prev_o["payload_digest"] if lane_name == "live" else None,
                                    "landed_payload_digest": prev_o["payload_digest"] if lane_name == "landed" else None,
                                    "conflicting_payload_digest": r_obj["payload_digest"],
                                    "resolution": "surfaced_not_last_wins",
                                    "absence_claimable": False,
                                }
                            )
                            refusals.append("conflicting_payload_refused")
                    else:
                        by_bk_off[bk_off] = r_obj
                idx_map[ident] = r_obj
            return idx_map

        live_map = _index_lane("live", live_rows_raw, source_id, key_range_id, flags)
        landed_map = _index_lane("landed", landed_rows_raw, source_id, key_range_id, flags)

        # Cross-lane union keyed strictly by (business_key, event_id).
        all_idents = sorted(set(live_map.keys()) | set(landed_map.keys()))
        # Also detect same (business_key, offset) cross-lane digest conflict even if event_id differs.
        live_by_bk_off: dict[tuple[str, int], dict[str, Any]] = {
            (r["business_key"], r["offset"]): r for r in live_map.values() if r["offset"] is not None
        }
        for r_lnd in landed_map.values():
            if r_lnd["offset"] is not None:
                bk_off = (r_lnd["business_key"], r_lnd["offset"])
                r_lv = live_by_bk_off.get(bk_off)
                if r_lv is not None and r_lv["event_id"] != r_lnd["event_id"]:
                    if r_lv["payload_digest"] != r_lnd["payload_digest"] or r_lv["payload_digest"] is None:
                        conflicts.append(
                            {
                                "source_id": source_id,
                                "key_range_id": key_range_id,
                                "business_key": r_lnd["business_key"],
                                "event_id": f"{r_lv['event_id']}|{r_lnd['event_id']}",
                                "conflict_kind": "cross_lane_offset_payload_conflict",
                                "live_payload_digest": r_lv["payload_digest"],
                                "landed_payload_digest": r_lnd["payload_digest"],
                                "conflicting_payload_digest": r_lnd["payload_digest"],
                                "resolution": "surfaced_not_last_wins",
                                "absence_claimable": False,
                            }
                        )
                        refusals.append("conflicting_payload_refused")

        overlap_ids: list[str] = []
        only_live_ids: list[str] = []
        only_live_idents: list[tuple[str, str]] = []
        only_landed_ids: list[str] = []
        range_conflicts = 0

        for ident in all_idents:
            lv = live_map.get(ident)
            ln = landed_map.get(ident)
            bk, ev_id = ident
            ident_str = f"{bk}:{ev_id}"
            if lv is not None and ln is not None:
                prov = "both"
                overlap_ids.append(ident_str)
                has_conflict = (
                    lv["payload_digest"] is None
                    or ln["payload_digest"] is None
                    or lv["payload_digest"] != ln["payload_digest"]
                )
                if has_conflict:
                    range_conflicts += 1
                    conflicts.append(
                        {
                            "source_id": source_id,
                            "key_range_id": key_range_id,
                            "business_key": bk,
                            "event_id": ev_id,
                            "conflict_kind": "cross_lane_payload_conflict"
                            if (lv["payload_digest"] is not None and ln["payload_digest"] is not None)
                            else "missing_payload_digest_conflict",
                            "live_payload_digest": lv["payload_digest"],
                            "landed_payload_digest": ln["payload_digest"],
                            "conflicting_payload_digest": ln["payload_digest"],
                            "resolution": "surfaced_not_last_wins",
                            "absence_claimable": False,
                        }
                    )
                    refusals.append("conflicting_payload_refused")
                    contradictions.append(f"same_key_conflict_not_last_wins:{source_id}:{key_range_id}:{ident_str}")
                union_rows.append(
                    {
                        "source_id": source_id,
                        "key_range_id": key_range_id,
                        "business_key": bk,
                        "event_id": ev_id,
                        "provenance": prov,
                        "live_offset": lv["offset"],
                        "landed_offset": ln["offset"],
                        "live_payload_digest": lv["payload_digest"],
                        "landed_payload_digest": ln["payload_digest"],
                        "conflict": has_conflict,
                        "absence_claimable": False,
                    }
                )
            elif lv is not None:
                only_live_ids.append(ident_str)
                only_live_idents.append(ident)
                union_rows.append(
                    {
                        "source_id": source_id,
                        "key_range_id": key_range_id,
                        "business_key": bk,
                        "event_id": ev_id,
                        "provenance": "live",
                        "live_offset": lv["offset"],
                        "landed_offset": None,
                        "live_payload_digest": lv["payload_digest"],
                        "landed_payload_digest": None,
                        "conflict": False,
                        "absence_claimable": False,
                    }
                )
            else:
                assert ln is not None
                only_landed_ids.append(ident_str)
                union_rows.append(
                    {
                        "source_id": source_id,
                        "key_range_id": key_range_id,
                        "business_key": bk,
                        "event_id": ev_id,
                        "provenance": "landed",
                        "live_offset": None,
                        "landed_offset": ln["offset"],
                        "live_payload_digest": None,
                        "landed_payload_digest": ln["payload_digest"],
                        "conflict": False,
                        "absence_claimable": False,
                    }
                )

        # Retention honesty check.
        live_head = live_snap["head_offset"] if live_snap is not None else None
        landed_head = landed_snap["head_offset"] if landed_snap is not None else None
        live_floor = live_snap["retention_floor_offset"] if live_snap is not None else None
        retention_expired = bool(
            (live_snap is not None and live_snap["retention_expired"])
            or (live_floor is not None and landed_head is not None and landed_head < live_floor)
            or live_below_floor
        )
        landed_is_historical = bool(
            retention_expired or (landed_snap is not None and landed_snap["historical_record"])
        )
        if retention_expired:
            retention_expired_range_count += 1
            flags.append("live_retention_expired_gap_unknown")
            reasons.append("live_retention_expired")
            if landed_snap is not None:
                flags.append("landed_copy_is_historical_record")
        if landed_is_historical:
            historical_record_only_count += 1
            if "landed_copy_is_historical_record" not in flags:
                flags.append("landed_copy_is_historical_record")
            caveats.append(f"landed_copy_is_historical_record:{source_id}:{key_range_id}")

        # Offset & time lag checks.
        offset_lag: int | None = None
        if live_head is not None and landed_head is not None:
            if landed_head > live_head and not retention_expired:
                flags.append("landed_offset_ahead_of_live")
                contradictions.append(f"landed_ahead_of_live:{source_id}:{key_range_id}:{landed_head}>{live_head}")
                offset_lag = 0
            else:
                offset_lag = max(0, live_head - landed_head)
                if offset_lag > range_max_off_lag:
                    range_lag_exceeded = True
                    flags.append("offset_lag_exceeds_bound")
                    reasons.append("lag_bound_exceeded")

        time_lag_seconds: int | None = None
        lag_candidates: list[int] = []
        if live_snap is not None and landed_snap is not None and live_snap["observed_at_utc"] and landed_snap["observed_at_utc"]:
            lv_dt = parse_iso_utc(live_snap["observed_at_utc"], "live.observed_at_utc")
            ln_dt = parse_iso_utc(landed_snap["observed_at_utc"], "landed.observed_at_utc")
            lag_candidates.append(int(abs((lv_dt - ln_dt).total_seconds())))
        if as_of_dt is not None:
            for ident in only_live_idents:
                ev_ts = live_map[ident]["event_time_utc"]
                if ev_ts is not None:
                    ev_dt = parse_iso_utc(ev_ts, "live.event_time_utc")
                    lag_candidates.append(max(0, int((as_of_dt - ev_dt).total_seconds())))
        if lag_candidates:
            time_lag_seconds = max(lag_candidates)
            if time_lag_seconds > range_max_lag:
                range_lag_exceeded = True
                flags.append("time_lag_exceeds_bound")
                reasons.append("lag_bound_exceeded")

        if range_lag_exceeded or range_age_stale:
            lag_exceeded_range_count += 1
            is_stale = True

        # Count-match with different keys check.
        live_cnt = len(live_map)
        landed_cnt = len(landed_map)
        count_match_diff = bool(
            live_cnt == landed_cnt and live_cnt > 0 and (len(only_live_ids) > 0 or len(only_landed_ids) > 0)
        )
        if count_match_diff:
            count_match_different_keys_count += 1
            flags.append("count_match_different_keys")
            contradictions.append(f"count_match_masks_divergent_keys:{source_id}:{key_range_id}")
            reasons.append("count_match_different_keys")

        gap_all = sorted(only_live_ids + only_landed_ids)
        gap_truncated = len(gap_all) > eff_policy["max_gap_keys_enumerated"]
        gap_enum = gap_all[: eff_policy["max_gap_keys_enumerated"]]

        # Derive range freshness status (shape governs, unknown offset / expired retention NEVER caught-up!).
        if (
            live_snap is None
            or landed_snap is None
            or range_unknown_offset
            or retention_expired
            or live_marked_historical
            or (only_live_ids and only_landed_ids)
            or (offset_lag is not None and offset_lag > 0 and not only_live_ids and not only_landed_ids)
        ):
            range_status = "unknown"
            unknown_range_count += 1
        elif only_live_ids:
            range_status = "only_live"
            only_live_range_count += 1
        elif only_landed_ids:
            range_status = "only_landed"
            only_landed_range_count += 1
        elif range_lag_exceeded or range_age_stale:
            range_status = "unknown"
            unknown_range_count += 1
        else:
            range_status = "in_lakehouse"
            in_lakehouse_range_count += 1

        gap_status = "unknown" if (retention_expired or live_marked_historical or range_unknown_offset or live_snap is None or landed_snap is None) else (
            "divergent" if gap_all else "none_observed"
        )

        # Label trust contradictions per snapshot.
        for lane_name, sn in (("live", live_snap), ("landed", landed_snap)):
            if sn is not None and sn["declared_label"] is not None:
                nl = _norm_key(sn["declared_label"])
                if nl in FAVOURABLE_LABELS and (
                    range_status != "in_lakehouse" or retention_expired or range_lag_exceeded or range_age_stale or range_conflicts > 0
                ):
                    contradictions.append(f"{lane_name}_label_{nl}_contradicts_{range_status}:{source_id}:{key_range_id}")

        total_live_rows += live_cnt
        total_landed_rows += landed_cnt
        total_overlap_rows += len(overlap_ids)
        total_only_live_keys += len(only_live_ids)
        total_only_landed_keys += len(only_landed_ids)

        freshness_audits.append(
            {
                "source_id": source_id,
                "key_range_id": key_range_id,
                "status": range_status,
                "gap_status": gap_status,
                "live_row_count": live_cnt,
                "landed_row_count": landed_cnt,
                "overlap_row_count": len(overlap_ids),
                "union_row_count": len(all_idents),
                "only_live_count": len(only_live_ids),
                "only_landed_count": len(only_landed_ids),
                "gap_key_count": len(gap_all),
                "gap_keys": gap_enum,
                "gap_keys_truncated": gap_truncated,
                "live_head_offset": live_head,
                "landed_head_offset": landed_head,
                "retention_floor_offset": live_floor,
                "retention_expired": retention_expired,
                "landed_is_historical_record": landed_is_historical,
                "live_is_historical_record": live_marked_historical,
                "below_retention_floor_count": range_below_floor_count,
                "interior_offset_gap_count": range_interior_offset_gap_count,
                "offset_lag": offset_lag,
                "time_lag_seconds": time_lag_seconds,
                "lag_exceeded": range_lag_exceeded or range_age_stale,
                "unknown_offset": range_unknown_offset,
                "future_offset": range_future_offset,
                "count_match_different_keys": count_match_diff,
                "conflict_count": range_conflicts,
                "live_snapshot_seal": live_snap["snapshot_seal"] if live_snap is not None else None,
                "landed_snapshot_seal": landed_snap["snapshot_seal"] if landed_snap is not None else None,
                "flags": sorted(set(flags)),
                "absence_claimable": False,
            }
        )

    if len(union_rows) > eff_policy["max_total_rows"]:
        raise StreamhouseUnionFailure("out_of_bounds", f"union rows exceed max_total_rows={eff_policy['max_total_rows']}")

    # 4. Subset / invalid declared-total denominator check (shape governs, regardless of scope label).
    decl_total_zero = bool(decl_total == 0)
    subset_omits_declared = bool(decl_total is not None and decl_total > len(all_sources))
    all_declared_included = len(all_sources) > 0 and not decl_total_zero and not subset_omits_declared
    if decl_total_zero:
        reasons.append("declared_total_sources_zero")
        contradictions.append("declared_total_sources_zero_contradicts_completeness")
    if subset_omits_declared:
        reasons.append("subset_omits_declared_sources")
    if _is_all_sources_scope(eff_scope) and not all_declared_included:
        contradictions.append("subset_presented_as_all_sources")
        refusals.append("subset_as_all_sources_refused")

    # Sort union rows & conflicts deterministically (shuffled input yields identical seal!).
    union_rows.sort(key=lambda r: (r["source_id"], r["key_range_id"], r["business_key"], r["event_id"]))
    conflicts.sort(key=lambda c: (c["source_id"], c["key_range_id"], c["business_key"], c["event_id"], c["conflict_kind"]))

    total_gap_keys = total_only_live_keys + total_only_landed_keys
    refusals_sorted = sorted(set(refusals))

    missing_core = (
        eff_rid is None
        or eff_surf is None
        or eff_node is None
        or as_of_dt is None
        or snapshots is None
        or rows is None
        or len(freshness_audits) == 0
    )

    if refusals_sorted:
        verdict = "blocked_streamhouse_violation"
        claim_blocked = True
        partial = True
    elif (
        missing_core
        or decl_total_zero
        or live_historical_record_count > 0
        or below_retention_floor_count > 0
        or interior_offset_gap_count > 0
        or unknown_lane_present
        or missing_lane_range_count > 0
        or unknown_offset_count > 0
        or retention_expired_range_count > 0
        or unsealed_record_count > 0
        or dup_snapshot_count > 0
        or dup_row_count > 0
        or count_match_different_keys_count > 0
        or (unknown_range_count > 0 and lag_exceeded_range_count == 0 and total_gap_keys == 0)
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
    elif (
        subset_omits_declared
        or only_live_range_count > 0
        or only_landed_range_count > 0
        or lag_exceeded_range_count > 0
        or historical_record_only_count > 0
        or is_stale
        or unknown_range_count > 0
    ):
        verdict = "streamhouse_partial_incomplete"
        claim_blocked = True
        partial = True
    else:
        _rbg_v, _rbg_fs, _rbg_lbl, _rbg_red = _rbg_guard_surface_complete(
            surface="streamhouse_union",
            candidate_verdict="streamhouse_complete_verified",
            records={
                "snapshots": snapshots,
                "rows": rows,
            },
            as_of_utc=as_of_utc,
            declared_label=eff_lbl,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_incomplete",
        )
        verdict = _rbg_v
        if _rbg_red:
            eff_lbl = _rbg_lbl
            contradictions.append("identifier_label_redacted")
        if _rbg_v != "streamhouse_complete_verified":
            claim_blocked = True
            partial = True
            for _rf in _rbg_fs:
                reasons.append(f"record_binding_{_rf.axis}_{_rf.reason}")
                if _rf.severity == "block":
                    contradictions.append(f"record_binding:{_rf.collection}:{_rf.field}:{_rf.reason}")
        else:
            claim_blocked = False
            partial = False

    eff_lbl, _eff_lbl_red = _rbg_sanitize_declared_label(eff_lbl)
    if _eff_lbl_red:
        contradictions.append("identifier_label_redacted")

    if eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS and verdict != "streamhouse_complete_verified":
        contradictions.append(f"favourable_label_{_norm_key(eff_lbl)}_contradicts_{verdict}")
    if is_stale and eff_lbl is not None and _norm_key(eff_lbl) in ("live", "fresh", "current", "latest", "caughtup"):
        contradictions.append(f"stale_record_presented_{_norm_key(eff_lbl)}")

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveats_sorted = sorted(
        set(caveats + (["subset_of_declared_sources_evaluated"] if not all_declared_included and len(all_sources) > 0 else []))
    )

    denom = {
        "snapshot_count": len(snap_by_range_lane),
        "key_range_count": len(freshness_audits),
        "in_lakehouse_range_count": in_lakehouse_range_count,
        "only_live_range_count": only_live_range_count,
        "only_landed_range_count": only_landed_range_count,
        "unknown_range_count": unknown_range_count,
        "retention_expired_range_count": retention_expired_range_count,
        "historical_record_only_count": historical_record_only_count,
        "lag_exceeded_range_count": lag_exceeded_range_count,
        "unknown_offset_count": unknown_offset_count,
        "future_offset_count": future_offset_count,
        "live_row_count": total_live_rows,
        "landed_row_count": total_landed_rows,
        "union_row_count": len(union_rows),
        "overlap_row_count": total_overlap_rows,
        "only_live_key_count": total_only_live_keys,
        "only_landed_key_count": total_only_landed_keys,
        "gap_key_count": total_gap_keys,
        "conflict_count": len(conflicts),
        "duplicate_row_count": dup_row_count,
        "duplicate_snapshot_count": dup_snapshot_count,
        "supplied_count_mismatch_count": supplied_count_mismatch_count,
        "count_match_different_keys_count": count_match_different_keys_count,
        "unsealed_record_count": unsealed_record_count,
        "missing_lane_range_count": missing_lane_range_count,
        "snapshot_seal_mismatch_count": snapshot_seal_mismatch_count,
        "quarantined_row_count": quarantined_row_count,
        "below_retention_floor_count": below_retention_floor_count,
        "interior_offset_gap_count": interior_offset_gap_count,
        "live_historical_record_count": live_historical_record_count,
    }

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "unnamed-run",
        "surface": eff_surf or "unknown",
        "node_id": eff_node or "unknown",
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "is_stale": is_stale,
        "all_declared_sources_included": all_declared_included,
        "fleet_wide_verified": False,
        "freshness_audits": freshness_audits,
        "union_rows": union_rows,
        "conflicts": conflicts,
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "refusals": refusals_sorted,
        "reasons": reasons_sorted,
        "contradictions": contradictions_sorted,
        "caveats": caveats_sorted,
        "label_contradicts_shape": bool(contradictions_sorted),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(STREAMHOUSE_UNION_LIMITATIONS),
        "offline_records_only": True,
        "manifest_parsed_never_executed": True,
        "live_connectors_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise StreamhouseUnionFailure("type_error", "report must be a mapping")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise StreamhouseUnionFailure("unknown_key", f"Unknown key(s) in report: {unknown}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise StreamhouseUnionFailure("missing_report_fields", f"Evaluation report missing field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise StreamhouseUnionFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "fleet_wide_verified", "live_connectors_executed"):
        if report[must_false] is not False:
            raise StreamhouseUnionFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "offline_records_only",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise StreamhouseUnionFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise StreamhouseUnionFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise StreamhouseUnionFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise StreamhouseUnionFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise StreamhouseUnionFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise StreamhouseUnionFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise StreamhouseUnionFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise StreamhouseUnionFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise StreamhouseUnionFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise StreamhouseUnionFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    for bf in ("claim_blocked", "partial", "is_stale", "all_declared_sources_included", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise StreamhouseUnionFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise StreamhouseUnionFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES:
        if report["surface"] != "unknown" or verdict == "streamhouse_complete_verified" or "missing_surface" not in report["reasons"]:
            raise StreamhouseUnionFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise StreamhouseUnionFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise StreamhouseUnionFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)

    fa_list = report["freshness_audits"]
    ur_list = report["union_rows"]
    cf_list = report["conflicts"]

    # Cross-check summary denominator against per-item audits & union rows.
    c_in = c_ol = c_od = c_unk = c_ret = c_hist = c_lhist = c_lag = c_lv = c_ln = c_ov = c_ok_live = c_ok_land = c_gap = c_below = c_igap = 0
    for fa in fa_list:
        if fa.get("absence_claimable") is not False:
            raise StreamhouseUnionFailure("invariant_violation", "freshness_audit.absence_claimable must be false")
        st = fa.get("status")
        if st not in FRESHNESS_RANGE_STATUSES:
            raise StreamhouseUnionFailure("rederivation_mismatch", f"invalid freshness status: {st!r}")
        if st == "in_lakehouse":
            c_in += 1
        elif st == "only_live":
            c_ol += 1
        elif st == "only_landed":
            c_od += 1
        else:
            c_unk += 1
        if fa.get("retention_expired") is True:
            c_ret += 1
        if fa.get("landed_is_historical_record") is True:
            c_hist += 1
        if fa.get("live_is_historical_record") is True:
            c_lhist += 1
        if fa.get("lag_exceeded") is True:
            c_lag += 1
        c_lv += _require_strict_int(fa.get("live_row_count"), "fa.live_row_count", lo=0)
        c_ln += _require_strict_int(fa.get("landed_row_count"), "fa.landed_row_count", lo=0)
        c_ov += _require_strict_int(fa.get("overlap_row_count"), "fa.overlap_row_count", lo=0)
        c_ok_live += _require_strict_int(fa.get("only_live_count"), "fa.only_live_count", lo=0)
        c_ok_land += _require_strict_int(fa.get("only_landed_count"), "fa.only_landed_count", lo=0)
        c_gap += _require_strict_int(fa.get("gap_key_count"), "fa.gap_key_count", lo=0)
        c_below += _require_strict_int(fa.get("below_retention_floor_count"), "fa.below_retention_floor_count", lo=0)
        c_igap += _require_strict_int(fa.get("interior_offset_gap_count"), "fa.interior_offset_gap_count", lo=0)

    if (
        len(fa_list) != denom["key_range_count"]
        or c_in != denom["in_lakehouse_range_count"]
        or c_ol != denom["only_live_range_count"]
        or c_od != denom["only_landed_range_count"]
        or c_unk != denom["unknown_range_count"]
        or c_ret != denom["retention_expired_range_count"]
        or c_hist != denom["historical_record_only_count"]
        or c_lhist != denom["live_historical_record_count"]
        or c_lag != denom["lag_exceeded_range_count"]
        or c_lv != denom["live_row_count"]
        or c_ln != denom["landed_row_count"]
        or c_ov != denom["overlap_row_count"]
        or c_ok_live != denom["only_live_key_count"]
        or c_ok_land != denom["only_landed_key_count"]
        or c_gap != denom["gap_key_count"]
        or c_below != denom["below_retention_floor_count"]
        or c_igap != denom["interior_offset_gap_count"]
    ):
        raise StreamhouseUnionFailure("rederivation_mismatch", "freshness audit counts disagree with denominator")

    # Verify union rows have valid provenance, no duplicate identity, and overlap == both count.
    seen_union_idents: set[tuple[str, str, str, str]] = set()
    u_both = 0
    for ur in ur_list:
        if ur.get("absence_claimable") is not False:
            raise StreamhouseUnionFailure("invariant_violation", "union_row.absence_claimable must be false")
        if ur.get("provenance") not in ROW_PROVENANCE_VALUES:
            raise StreamhouseUnionFailure("rederivation_mismatch", f"invalid union provenance: {ur.get('provenance')!r}")
        if ur["provenance"] == "both":
            u_both += 1
        uid = (ur["source_id"], ur["key_range_id"], ur["business_key"], ur["event_id"])
        if uid in seen_union_idents:
            raise StreamhouseUnionFailure("rederivation_mismatch", "duplicate identity in union_rows (overlap double-counted)")
        seen_union_idents.add(uid)

    if len(ur_list) != denom["union_row_count"] or u_both != denom["overlap_row_count"]:
        raise StreamhouseUnionFailure("rederivation_mismatch", "union_rows counts disagree with denominator")
    if len(ur_list) != denom["live_row_count"] + denom["landed_row_count"] - denom["overlap_row_count"]:
        raise StreamhouseUnionFailure("rederivation_mismatch", "union_row_count violates |live|+|landed|-|overlap|")
    if len(cf_list) != denom["conflict_count"]:
        raise StreamhouseUnionFailure("rederivation_mismatch", "conflict_count disagrees with conflicts list")
    for cf in cf_list:
        if cf.get("absence_claimable") is not False:
            raise StreamhouseUnionFailure("invariant_violation", "conflict.absence_claimable must be false")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise StreamhouseUnionFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    if verdict == "streamhouse_complete_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["is_stale"] is not False
            or report["all_declared_sources_included"] is not True
            or report["refusals"]
            or denom["key_range_count"] == 0
            or denom["in_lakehouse_range_count"] != denom["key_range_count"]
            or denom["only_live_range_count"] > 0
            or denom["only_landed_range_count"] > 0
            or denom["unknown_range_count"] > 0
            or denom["retention_expired_range_count"] > 0
            or denom["historical_record_only_count"] > 0
            or denom["live_historical_record_count"] > 0
            or denom["below_retention_floor_count"] > 0
            or denom["interior_offset_gap_count"] > 0
            or denom["lag_exceeded_range_count"] > 0
            or denom["unknown_offset_count"] > 0
            or denom["future_offset_count"] > 0
            or denom["gap_key_count"] > 0
            or denom["conflict_count"] > 0
            or denom["duplicate_row_count"] > 0
            or denom["duplicate_snapshot_count"] > 0
            or denom["supplied_count_mismatch_count"] > 0
            or denom["count_match_different_keys_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_lane_range_count"] > 0
            or denom["snapshot_seal_mismatch_count"] > 0
            or denom["quarantined_row_count"] > 0
        ):
            raise StreamhouseUnionFailure("rederivation_mismatch", "streamhouse_complete_verified invariants violated")
    elif report["claim_blocked"] is not True or report["partial"] is not True:
        raise StreamhouseUnionFailure("rederivation_mismatch", f"verdict {verdict!r} must set claim_blocked=true and partial=true")


def verify_streamhouse_union(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    snapshots: Sequence[Mapping[str, Any]] | None = None,
    rows: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_total_sources: int | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, cross-checks, replay bindings, and source re-derivation when source records are supplied."""
    _verify_report_internal_consistency(report)
    source_supplied = snapshots is not None or rows is not None
    if not source_supplied:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise StreamhouseUnionFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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
    expected = evaluate_streamhouse_union(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        snapshots=snapshots,
        rows=rows,
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_total_sources=declared_total_sources,
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise StreamhouseUnionFailure(
            "rederivation_mismatch",
            f"Report disagrees with re-derived evaluation (reported={report['verdict']!r}, expected={expected['verdict']!r})",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "reason": "ok",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _verify_for_export(report: Mapping[str, Any], *, verify_source: Mapping[str, Any] | None) -> str:
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise StreamhouseUnionFailure("type_error", "verify_source must be a mapping")
        v = verify_streamhouse_union(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_streamhouse_union_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"streamhouse_union:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "shu_run_id", str(report["run_id"]))
    _add(subj, "shu_surface", str(report["surface"]))
    _add(subj, "shu_verdict", str(report["verdict"]))
    _add(subj, "shu_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "shu_partial", str(bool(report["partial"])).lower())
    _add(subj, "shu_is_stale", str(bool(report["is_stale"])).lower())
    _add(subj, "shu_live_connectors_executed", "false")
    _add(subj, "shu_fleet_wide_verified", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"shu_{k}", str(d[k]))
    for fa in report["freshness_audits"]:
        rsubj = f"{subj}:range:{fa['source_id']}:{fa['key_range_id']}"
        _add(rsubj, "shu_range_status", str(fa["status"]))
        _add(rsubj, "shu_gap_status", str(fa["gap_status"]))
        _add(rsubj, "shu_live_row_count", str(fa["live_row_count"]))
        _add(rsubj, "shu_landed_row_count", str(fa["landed_row_count"]))
        _add(rsubj, "shu_overlap_row_count", str(fa["overlap_row_count"]))
        _add(rsubj, "shu_union_row_count", str(fa["union_row_count"]))
        _add(rsubj, "shu_gap_key_count", str(fa["gap_key_count"]))
        _add(rsubj, "shu_retention_expired", str(bool(fa["retention_expired"])).lower())
        _add(rsubj, "shu_landed_is_historical_record", str(bool(fa["landed_is_historical_record"])).lower())
        _add(rsubj, "shu_lag_exceeded", str(bool(fa["lag_exceeded"])).lower())
        _add(rsubj, "shu_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "shu_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "shu_contradiction", str(c))
    for cv in report["caveats"]:
        _add(subj, "shu_caveat", str(cv))
    _add(subj, "shu_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "shu_export_verification", export_verification)
    _add(subj, "shu_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "run_id": report["run_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "export_verification": export_verification,
        "triples": triples,
        "triple_count": len(triples),
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _base_projection(
    report: Mapping[str, Any],
    *,
    surface_name: str,
    verify_source: Mapping[str, Any] | None,
) -> dict[str, Any]:
    export_verification = _verify_for_export(report, verify_source=verify_source)
    return {
        "surface": surface_name,
        "run_id": report["run_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "claim_blocked": report["claim_blocked"],
        "partial": report["partial"],
        "is_stale": report["is_stale"],
        "all_declared_sources_included": report["all_declared_sources_included"],
        "denominator": dict(report["denominator"]),
        "refusals": list(report["refusals"]),
        "contradictions": list(report["contradictions"]),
        "caveats": list(report["caveats"]),
        "export_verification": export_verification,
        "source_binding_verified": export_verification == "source_rederived",
        "live_connectors_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="portal_hub", verify_source=verify_source)
    proj["retention_expired_ranges"] = [
        f"{fa['source_id']}:{fa['key_range_id']}" for fa in report["freshness_audits"] if fa["retention_expired"]
    ]
    proj["historical_record_ranges"] = [
        f"{fa['source_id']}:{fa['key_range_id']}" for fa in report["freshness_audits"] if fa["landed_is_historical_record"]
    ]
    proj["lag_exceeded_ranges"] = [
        f"{fa['source_id']}:{fa['key_range_id']}" for fa in report["freshness_audits"] if fa["lag_exceeded"]
    ]
    proj["conflict_keys"] = [
        f"{cf['business_key']}:{cf['event_id']}" for cf in report["conflicts"]
    ]
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="model_gateway", verify_source=verify_source)
    proj["context_safe_for_fresh_answer"] = report["verdict"] == "streamhouse_complete_verified" and not report["claim_blocked"]
    proj["needs_historical_or_gap_disclaimer"] = bool(report["claim_blocked"] or report["partial"])
    proj["historical_record_only_count"] = report["denominator"]["historical_record_only_count"]
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["conflict_count"] = report["denominator"]["conflict_count"]
    proj["future_offset_count"] = report["denominator"]["future_offset_count"]
    proj["unknown_offset_count"] = report["denominator"]["unknown_offset_count"]
    proj["retention_expired_range_count"] = report["denominator"]["retention_expired_range_count"]
    return proj
