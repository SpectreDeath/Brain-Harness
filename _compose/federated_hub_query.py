"""Pure-stdlib federated hub query honesty engine (Medallion #1 — connect, don't copy).

Original stdlib implementation inspired by the *concept* of federated
connect-in-place querying across heterogeneous table, stream, and operational
sources with registered catalogs, declared join keys, explicit filter pushdown,
schema-digest drift checks, and first-class per-source freshness/failure
accounting (``medallion-mining-2026-12-27.md`` #1 — no code copied, no
Spark/Presto/Kafka/Iceberg/watsonx stack adopted; offline records/fixtures only,
no live connectors or stream consumers executed, manifests parsed as inert JSON
data and never executed):

- Catalog registry records (``fhqsr:``): ``source_id``, ``kind``
  (``table``/``stream``/``operational``), ``schema_digest``, ``observed_at_utc``,
  ``read_only`` bound, ``execution_mode`` (``in_place``), declared ``join_keys``,
  ``columns``, and ``pushdown_capable``. Unregistered sources read ``unknown``
  and are refused (never queried by label).
- Federated plan (``fhqpn:``): planned sources, exact declared join specs (no
  undeclared or near-name column coercion), pushed vs local filters, per-source
  row caps, and plan seal verified before accepting any source result.
- Result honesty (``fhqrs:``): every source status (``ok`` / ``stale`` /
  ``unreachable`` / ``unknown-schema`` / ``unknown``) stays in the denominator;
  any non-ok source yields partial/unknown/blocked with ``claim_blocked=True``.
  Empty results from failed/stale/unknown sources never read as absence.
- Schema drift: mismatched or missing query-time ``schema_digest`` (or changed
  ``observed_columns``) degrades that source to ``unknown-schema`` and refuses
  coercion by column name similarity.
- Copied snapshots: materialized copies / snapshots presented as ``in_place``
  are flagged, contradicted, and refused.
- Policy floors block unknown keys at every level; ``null`` policy resolves
  strictly to bounded ``DEFAULT_POLICY`` (never weaker); strict types reject
  string-bools, bool-as-int, floats/NaN/Infinity, negative/zero/huge ints
  (``10**400``), and wrong-type timestamps/ids.
- Unkeyed SHA-256 seals (``fhqpl:``/``fhqsr:``/``fhqpn:``/``fhqrs:``/``fhqev:``)
  are tamper-evident checksums, not keyed cryptographic signatures. Source
  re-derivation rejects consistently re-sealed disagreements when source records
  are supplied.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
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

from .plan_bound_consent import detect_secret_shape as _pbc_detect_secret_shape
from .record_binding_guard import (
    guard_surface_complete as _rbg_guard_surface_complete,
    sanitize_declared_label as _rbg_sanitize_declared_label,
)
from .scope_tokens import is_fleet_whole_scope
from .traffic_contract import _scan_text_for_secret_classes as _tc_scan_text_for_secret_classes

POLICY_SCHEMA = "federated_hub_query.policy/1"
SOURCE_SCHEMA = "federated_hub_query.source/1"
PLAN_SCHEMA = "federated_hub_query.plan/1"
RESULT_SCHEMA = "federated_hub_query.source_result/1"
EVALUATION_SCHEMA = "federated_hub_query.evaluation/1"
KG_TRIPLES_SCHEMA = "federated_hub_query.kg_triples/1"

POLICY_SEAL_PREFIX = "fhqpl:"
SOURCE_SEAL_PREFIX = "fhqsr:"
PLAN_SEAL_PREFIX = "fhqpn:"
RESULT_SEAL_PREFIX = "fhqrs:"
EVAL_SEAL_PREFIX = "fhqev:"

WIRED_SURFACES: tuple[str, ...] = (
    "portal_hub",
    "model_gateway",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_presto_trino_coordinator",
    "live_kafka_stream_consumer",
    "live_iceberg_table_scanner",
    "live_postgres_jdbc_connector",
    "live_remote_mcp_gateway_probe",
)

SOURCE_KINDS: frozenset[str] = frozenset({"table", "stream", "operational"})
SOURCE_STATUSES: frozenset[str] = frozenset({"ok", "stale", "unreachable", "unknown-schema", "unknown"})
JOIN_TYPES: frozenset[str] = frozenset({"inner", "left", "semi", "anti"})
FILTER_OPS: frozenset[str] = frozenset({"eq", "ne", "lt", "lte", "gt", "gte", "in", "is_null", "not_null", "between"})
FRESHNESS_STATES: frozenset[str] = frozenset({"current", "stale", "mixed", "unknown"})

VERDICTS: frozenset[str] = frozenset(
    {
        "federated_complete_verified",
        "federated_partial_incomplete",
        "unknown_incomplete",
        "blocked_federation_violation",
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
        "inplace",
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
        "allcatalogs",
        "entirecatalog",
        "wholecatalog",
        "wholesystem",
        "every",
        "everysource",
        "fleet",
        "fleetwide",
        "completecatalog",
    }
)

FEDERATED_HUB_QUERY_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (fhqpl:/fhqsr:/fhqpn:/fhqrs:/fhqev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Catalog entries, plan records, schema digests, and source results are offline provenance claims, not live connector or remote-database attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, record, projection, and KG triple; empty results from failed, stale, unreachable, or unknown-schema sources never read as absence.",
    "Pure-stdlib offline evaluator only (manifests parsed as inert JSON data, never executed); live_presto_trino_coordinator, live_kafka_stream_consumer, live_iceberg_table_scanner, live_postgres_jdbc_connector, and live_remote_mcp_gateway_probe are de-scoped pending a separate bounds decision.",
    "No Spark, Presto/Trino, Kafka, Iceberg, or watsonx dependency or code is adopted; schema drift is detected strictly by sha256 digest and exact column-set equality, never coerced by column-name similarity.",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived.",
    "max_sources is bounded to [1, 256], max_rows_per_source to [1, 100000], max_total_rows to [1, 1000000], max_filters to [1, 256], max_joins to [1, 128], max_freshness_age_seconds and max_plan_age_seconds to [60, 604800]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_COL_NAME_RX = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_SHA256_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^fhqpl:[0-9a-f]{64}$")
_SOURCE_SEAL_RX = re.compile(r"^fhqsr:[0-9a-f]{64}$")
_PLAN_SEAL_RX = re.compile(r"^fhqpn:[0-9a-f]{64}$")
_RESULT_SEAL_RX = re.compile(r"^fhqrs:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^fhqev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

_COPY_MODE_TOKENS: frozenset[str] = frozenset(
    {"copy", "copied", "snapshot", "materialized", "materialised", "cache", "cached", "mirror", "replica", "extract", "dump", "export"}
)
IN_PLACE_EXECUTION_MODES: frozenset[str] = frozenset({"in_place", "in-place", "inplace"})
_CONNECTOR_REF_RX = re.compile(r"^conn:[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_SOURCES_FLOOR = 1
MAX_SOURCES_CEILING = 256
MAX_ROWS_PER_SOURCE_FLOOR = 1
MAX_ROWS_PER_SOURCE_CEILING = 100_000
MAX_TOTAL_ROWS_FLOOR = 1
MAX_TOTAL_ROWS_CEILING = 1_000_000
MAX_FILTERS_FLOOR = 1
MAX_FILTERS_CEILING = 256
MAX_JOINS_FLOOR = 1
MAX_JOINS_CEILING = 128
MAX_AGE_FLOOR = 60
MAX_AGE_CEILING = 604_800
MAX_LATENCY_MS_CEILING = 3_600_000

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_unregistered_source",
    "allow_non_readonly_source",
    "allow_schema_drift_coercion",
    "allow_undeclared_join_key",
    "allow_near_name_join_coercion",
    "allow_copied_snapshot_as_in_place",
    "allow_empty_failed_as_absence",
    "allow_subset_as_all_sources",
    "allow_stale_as_live",
    "allow_unsealed_plan",
    "allow_unsealed_source",
    "allow_unsealed_result",
    "skip_plan_seal",
    "skip_source_seal",
    "skip_result_seal",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_unregistered_source": False,
    "allow_non_readonly_source": False,
    "allow_schema_drift_coercion": False,
    "allow_undeclared_join_key": False,
    "allow_near_name_join_coercion": False,
    "allow_copied_snapshot_as_in_place": False,
    "allow_empty_failed_as_absence": False,
    "allow_subset_as_all_sources": False,
    "allow_stale_as_live": False,
    "allow_unsealed_plan": False,
    "allow_unsealed_source": False,
    "allow_unsealed_result": False,
    "skip_plan_seal": False,
    "skip_source_seal": False,
    "skip_result_seal": False,
    "trust_label": False,
    "max_sources": 64,
    "max_rows_per_source": 1000,
    "max_total_rows": 10_000,
    "max_filters": 64,
    "max_joins": 32,
    "max_freshness_age_seconds": 3600,
    "max_plan_age_seconds": 3600,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_SOURCE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "source_id",
        "kind",
        "connector_ref",
        "schema_digest",
        "columns",
        "observed_at_utc",
        "read_only",
        "execution_mode",
        "join_keys",
        "pushdown_capable",
        "max_row_cap",
        "source_seal",
    }
)
ALLOWED_SOURCE_INPUT_KEYS: frozenset[str] = REQUIRED_SOURCE_KEYS | frozenset(
    {"max_freshness_age_seconds", "declared_label"}
)

REQUIRED_JOIN_KEYS: frozenset[str] = frozenset(
    {"left_source_id", "left_key", "right_source_id", "right_key", "join_type"}
)
REQUIRED_FILTER_KEYS: frozenset[str] = frozenset({"source_id", "column", "op", "value_shape"})

REQUIRED_PLAN_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "plan_id",
        "source_ids",
        "join_specs",
        "filters_pushed",
        "filters_local",
        "row_caps",
        "planned_at_utc",
        "execution_mode",
        "plan_seal",
    }
)
ALLOWED_PLAN_INPUT_KEYS: frozenset[str] = REQUIRED_PLAN_KEYS | frozenset(
    {"catalog_total_count", "declared_label", "declared_scope"}
)

REQUIRED_RESULT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "result_id",
        "plan_seal",
        "source_id",
        "observed_status",
        "observed_schema_digest",
        "observed_at_utc",
        "row_count",
        "truncated",
        "execution_mode",
        "materialized_copy",
        "result_seal",
    }
)
ALLOWED_RESULT_INPUT_KEYS: frozenset[str] = REQUIRED_RESULT_KEYS | frozenset(
    {"observed_columns", "latency_ms", "failure_reason", "declared_label"}
)

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "catalog_source_count",
        "planned_source_count",
        "result_source_count",
        "ok_source_count",
        "stale_source_count",
        "unreachable_source_count",
        "unknown_schema_source_count",
        "unknown_source_count",
        "unregistered_source_count",
        "non_readonly_source_count",
        "schema_drift_count",
        "copied_snapshot_count",
        "empty_failed_source_count",
        "missing_result_count",
        "row_cap_truncated_count",
        "total_row_count",
        "join_count",
        "valid_join_count",
        "invalid_join_count",
        "undeclared_join_key_count",
        "near_name_join_key_count",
        "filter_pushed_count",
        "filter_local_count",
        "invalid_pushdown_count",
        "invalid_filter_column_count",
        "duplicate_source_count",
        "duplicate_plan_source_count",
        "duplicate_result_count",
        "unsealed_record_count",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "as_of_utc",
        "plan_id",
        "plan_seal",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "freshness_status",
        "is_stale",
        "all_catalog_sources_included",
        "fleet_wide_verified",
        "source_audits",
        "join_audits",
        "filter_audits",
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


class FederatedHubQueryFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, drift, join, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise FederatedHubQueryFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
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
        raise FederatedHubQueryFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise FederatedHubQueryFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise FederatedHubQueryFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise FederatedHubQueryFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise FederatedHubQueryFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except FederatedHubQueryFailure:
        raise
    except Exception as exc:
        raise FederatedHubQueryFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int | None = None, hi: int | None = None) -> int:
    if not _is_strict_int(val):
        raise FederatedHubQueryFailure("type_error", f"{field} must be strict int (not bool/float/str)")
    if lo is not None and val < lo:
        raise FederatedHubQueryFailure("out_of_bounds", f"{field} must be >= {lo}")
    if hi is not None and val > hi:
        raise FederatedHubQueryFailure("out_of_bounds", f"{field} must be <= {hi}")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise FederatedHubQueryFailure("type_error", f"{field} must be strict bool")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise FederatedHubQueryFailure("invalid_identifier", f"{field} must match strict ASCII identifier pattern")
    return val


def _check_col_name(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _COL_NAME_RX.match(val):
        raise FederatedHubQueryFailure("invalid_column_name", f"{field} must match strict ASCII column pattern")
    return val


def _check_text_req(val: Any, field: str, *, max_len: int = 240) -> str:
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise FederatedHubQueryFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars)")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise FederatedHubQueryFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _check_text_opt(val: Any, field: str, *, max_len: int = 240) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise FederatedHubQueryFailure("type_error", f"{field} must be str or null")
    if not val.strip():
        return None
    if len(val) > max_len or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise FederatedHubQueryFailure("invalid_identifier", f"{field} must be printable ASCII (<={max_len} chars)")
    return val.strip()


def _check_sha256_digest_opt(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str) or not _SHA256_DIGEST_RX.match(val):
        raise FederatedHubQueryFailure("invalid_digest", f"{field} must be 'sha256:<64 lowercase hex>' or null")
    return val


def _check_col_list(raw: Any, field: str, *, max_items: int = 256) -> list[str]:
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise FederatedHubQueryFailure("type_error", f"{field} must be a sequence of column names")
    if len(raw) > max_items:
        raise FederatedHubQueryFailure("out_of_bounds", f"{field} exceeds {max_items} items")
    return sorted({_check_col_name(c, f"{field}[{idx}]") for idx, c in enumerate(raw)})


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def _is_copy_mode(mode: str) -> bool:
    tokens = [t for t in re.split(r"[\s_\-.:/]+", mode.strip().lower()) if t]
    if any(t in _COPY_MODE_TOKENS for t in tokens):
        return True
    nk = _norm_key(mode)
    return nk in _COPY_MODE_TOKENS or any(nk.startswith(tok) for tok in ("copied", "snapshot", "materializ", "materialis"))


def _is_in_place_mode(mode: str) -> bool:
    if _is_copy_mode(mode):
        return False
    return mode.strip().lower() in IN_PLACE_EXECUTION_MODES


def _is_valid_connector_ref(ref: str) -> bool:
    return bool(_CONNECTOR_REF_RX.match(ref))


def _is_all_sources_scope(scope: str | None) -> bool:
    if not isinstance(scope, str) or not scope.strip():
        return False
    return is_fleet_whole_scope(scope) or _norm_key(scope) in ALL_SOURCES_SCOPE_TOKENS


def _is_near_name(candidate: str, declared_keys: Sequence[str]) -> str | None:
    """Return the declared key if ``candidate`` is a near-name (but NOT exact) match."""
    if not candidate or candidate in declared_keys:
        return None
    cn = _norm_key(candidate)
    for dk in declared_keys:
        dn = _norm_key(dk)
        if cn == dn and candidate != dk:
            return dk
        if cn.rstrip("s") == dn.rstrip("s") and candidate != dk:
            return dk
        if len(cn) >= 4 and len(dn) >= 4 and (cn.startswith(dn) or dn.startswith(cn)):
            if abs(len(cn) - len(dn)) <= 4:
                return dk
    return None


def _has_secret_in_text(text: str) -> bool:
    if re.search(r"[a-zA-Z0-9+.-]+://[^:/@\s]+:[^@\s]+@", text):
        return True
    return bool(_tc_scan_text_for_secret_classes(text) or _pbc_detect_secret_shape(text) is not None)


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise FederatedHubQueryFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise FederatedHubQueryFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def digest_schema_columns(columns: Sequence[str]) -> str:
    """Deterministically hash a column list into a canonical schema digest."""
    norm = sorted({_check_col_name(c, "columns") for c in columns})
    return f"sha256:{sha256_hex(canonical_json(norm))}"


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_source_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "source_seal"}
    return f"{SOURCE_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_plan_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "plan_seal"}
    return f"{PLAN_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_result_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "result_seal"}
    return f"{RESULT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate and normalize policy; null policy resolves strictly to bounded DEFAULT_POLICY."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise FederatedHubQueryFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise FederatedHubQueryFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    bounds_map = {
        "max_sources": (MAX_SOURCES_FLOOR, MAX_SOURCES_CEILING),
        "max_rows_per_source": (MAX_ROWS_PER_SOURCE_FLOOR, MAX_ROWS_PER_SOURCE_CEILING),
        "max_total_rows": (MAX_TOTAL_ROWS_FLOOR, MAX_TOTAL_ROWS_CEILING),
        "max_filters": (MAX_FILTERS_FLOOR, MAX_FILTERS_CEILING),
        "max_joins": (MAX_JOINS_FLOOR, MAX_JOINS_CEILING),
        "max_freshness_age_seconds": (MAX_AGE_FLOOR, MAX_AGE_CEILING),
        "max_plan_age_seconds": (MAX_AGE_FLOOR, MAX_AGE_CEILING),
    }
    for k, v in policy.items():
        if k == "schema":
            if v != POLICY_SCHEMA:
                raise FederatedHubQueryFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
            out[k] = v
        elif k in POLICY_FLOOR_FLAG_KEYS:
            if v is None:
                raise FederatedHubQueryFailure("null_policy_field", f"policy.{k} cannot be null")
            bv = _require_strict_bool(v, f"policy.{k}")
            if bv is not False:
                raise FederatedHubQueryFailure("policy_floor_violation", f"policy.{k} cannot be enabled (must be false)")
            out[k] = False
        elif k in bounds_map:
            if v is None:
                raise FederatedHubQueryFailure("null_policy_field", f"policy.{k} cannot be null")
            lo, hi = bounds_map[k]
            out[k] = _require_strict_int(v, f"policy.{k}", lo=lo, hi=hi)
    if out["max_rows_per_source"] > out["max_total_rows"]:
        raise FederatedHubQueryFailure("out_of_bounds", "policy.max_rows_per_source cannot exceed policy.max_total_rows")
    return out


def build_source_record(
    *,
    source_id: str,
    kind: str,
    connector_ref: str,
    schema_digest: str | None,
    columns: Sequence[str],
    observed_at_utc: str | None,
    read_only: bool = True,
    execution_mode: str = "in_place",
    join_keys: Sequence[str] = (),
    pushdown_capable: bool = True,
    max_row_cap: int = 1000,
    max_freshness_age_seconds: int | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Build and seal a catalog registry source record."""
    if observed_at_utc is not None:
        parse_iso_utc(observed_at_utc, "source.observed_at_utc")
    k_raw = _check_text_req(kind, "source.kind", max_len=32).lower()
    k_norm = k_raw if k_raw in SOURCE_KINDS else "unknown"
    conn_ref = _check_text_req(connector_ref, "source.connector_ref", max_len=200)
    if _has_secret_in_text(conn_ref):
        raise FederatedHubQueryFailure("secret_in_connector_ref", "source.connector_ref contains secret-shaped material")
    mode_norm = _check_text_req(execution_mode, "source.execution_mode", max_len=48).lower()
    rec: dict[str, Any] = {
        "schema": SOURCE_SCHEMA,
        "source_id": _check_clean_id(source_id, "source.source_id"),
        "kind": k_norm,
        "connector_ref": conn_ref,
        "schema_digest": _check_sha256_digest_opt(schema_digest, "source.schema_digest"),
        "columns": _check_col_list(columns, "source.columns"),
        "observed_at_utc": observed_at_utc,
        "read_only": _require_strict_bool(read_only, "source.read_only"),
        "execution_mode": mode_norm,
        "join_keys": _check_col_list(join_keys, "source.join_keys"),
        "pushdown_capable": _require_strict_bool(pushdown_capable, "source.pushdown_capable"),
        "max_row_cap": _require_strict_int(max_row_cap, "source.max_row_cap", lo=MAX_ROWS_PER_SOURCE_FLOOR, hi=MAX_ROWS_PER_SOURCE_CEILING),
    }
    if max_freshness_age_seconds is not None:
        rec["max_freshness_age_seconds"] = _require_strict_int(
            max_freshness_age_seconds, "source.max_freshness_age_seconds", lo=MAX_AGE_FLOOR, hi=MAX_AGE_CEILING
        )
    if declared_label is not None:
        rec["declared_label"] = _check_text_req(declared_label, "source.declared_label", max_len=128)
    rec["source_seal"] = compute_source_seal(rec)
    return rec


def build_query_plan(
    *,
    plan_id: str,
    source_ids: Sequence[str],
    join_specs: Sequence[Mapping[str, Any]] = (),
    filters_pushed: Sequence[Mapping[str, Any]] = (),
    filters_local: Sequence[Mapping[str, Any]] = (),
    row_caps: Mapping[str, int] | None = None,
    planned_at_utc: str,
    execution_mode: str = "in_place",
    catalog_total_count: int | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Build and seal a federated query plan before execution (offline records only)."""
    parse_iso_utc(planned_at_utc, "plan.planned_at_utc")
    if isinstance(source_ids, (str, bytes)) or not isinstance(source_ids, Sequence):
        raise FederatedHubQueryFailure("type_error", "plan.source_ids must be a sequence")
    src_norm = [_check_clean_id(s, f"plan.source_ids[{i}]") for i, s in enumerate(source_ids)]
    joins_norm = [_normalize_join_spec(j, i) for i, j in enumerate(join_specs)]
    fp_norm = [_normalize_filter_spec(f, i, "filters_pushed") for i, f in enumerate(filters_pushed)]
    fl_norm = [_normalize_filter_spec(f, i, "filters_local") for i, f in enumerate(filters_local)]
    caps_norm: dict[str, int] = {}
    if row_caps is not None:
        if not isinstance(row_caps, Mapping):
            raise FederatedHubQueryFailure("type_error", "plan.row_caps must be a mapping")
        for k, v in sorted(row_caps.items()):
            cid = _check_clean_id(k, "plan.row_caps key")
            caps_norm[cid] = _require_strict_int(v, f"plan.row_caps.{cid}", lo=MAX_ROWS_PER_SOURCE_FLOOR, hi=MAX_ROWS_PER_SOURCE_CEILING)
    mode_norm = _check_text_req(execution_mode, "plan.execution_mode", max_len=48).lower()
    rec: dict[str, Any] = {
        "schema": PLAN_SCHEMA,
        "plan_id": _check_clean_id(plan_id, "plan.plan_id"),
        "source_ids": src_norm,
        "join_specs": joins_norm,
        "filters_pushed": fp_norm,
        "filters_local": fl_norm,
        "row_caps": caps_norm,
        "planned_at_utc": planned_at_utc,
        "execution_mode": mode_norm,
    }
    if catalog_total_count is not None:
        rec["catalog_total_count"] = _require_strict_int(catalog_total_count, "plan.catalog_total_count", lo=0, hi=MAX_SOURCES_CEILING)
    if declared_label is not None:
        rec["declared_label"] = _check_text_req(declared_label, "plan.declared_label", max_len=128)
    if declared_scope is not None:
        rec["declared_scope"] = _check_text_req(declared_scope, "plan.declared_scope", max_len=128)
    rec["plan_seal"] = compute_plan_seal(rec)
    return rec


def build_source_result(
    *,
    result_id: str,
    plan_seal: str,
    source_id: str,
    observed_status: str,
    observed_schema_digest: str | None,
    observed_at_utc: str | None,
    row_count: int,
    truncated: bool = False,
    execution_mode: str = "in_place",
    materialized_copy: bool = False,
    observed_columns: Sequence[str] | None = None,
    latency_ms: int | None = None,
    failure_reason: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Build and seal a per-source offline query result record."""
    if not isinstance(plan_seal, str) or not _PLAN_SEAL_RX.match(plan_seal):
        raise FederatedHubQueryFailure("invalid_plan_seal", "result.plan_seal must be 'fhqpn:<64 lowercase hex>'")
    if observed_at_utc is not None:
        parse_iso_utc(observed_at_utc, "result.observed_at_utc")
    st_raw = _check_text_req(observed_status, "result.observed_status", max_len=32).lower()
    st_norm = st_raw if st_raw in SOURCE_STATUSES else "unknown"
    mode_norm = _check_text_req(execution_mode, "result.execution_mode", max_len=48).lower()
    rec: dict[str, Any] = {
        "schema": RESULT_SCHEMA,
        "result_id": _check_clean_id(result_id, "result.result_id"),
        "plan_seal": plan_seal,
        "source_id": _check_clean_id(source_id, "result.source_id"),
        "observed_status": st_norm,
        "observed_schema_digest": _check_sha256_digest_opt(observed_schema_digest, "result.observed_schema_digest"),
        "observed_at_utc": observed_at_utc,
        "row_count": _require_strict_int(row_count, "result.row_count", lo=0, hi=MAX_TOTAL_ROWS_CEILING),
        "truncated": _require_strict_bool(truncated, "result.truncated"),
        "execution_mode": mode_norm,
        "materialized_copy": _require_strict_bool(materialized_copy, "result.materialized_copy"),
    }
    if observed_columns is not None:
        rec["observed_columns"] = _check_col_list(observed_columns, "result.observed_columns")
    if latency_ms is not None:
        rec["latency_ms"] = _require_strict_int(latency_ms, "result.latency_ms", lo=0, hi=MAX_LATENCY_MS_CEILING)
    if failure_reason is not None:
        rec["failure_reason"] = _check_text_req(failure_reason, "result.failure_reason", max_len=200)
    if declared_label is not None:
        rec["declared_label"] = _check_text_req(declared_label, "result.declared_label", max_len=128)
    rec["result_seal"] = compute_result_seal(rec)
    return rec


def _normalize_join_spec(raw: Any, idx: int) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        raise FederatedHubQueryFailure("type_error", f"join_specs[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - REQUIRED_JOIN_KEYS)
    if unknown:
        raise FederatedHubQueryFailure("unknown_key", f"Unknown key(s) in join_specs[{idx}]: {unknown}")
    missing = sorted(REQUIRED_JOIN_KEYS - set(raw.keys()))
    if missing:
        raise FederatedHubQueryFailure("missing_field", f"join_specs[{idx}] missing field(s): {missing}")
    jt_raw = _check_text_req(raw["join_type"], f"join_specs[{idx}].join_type", max_len=24).lower()
    jt_norm = jt_raw if jt_raw in JOIN_TYPES else "unknown"
    return {
        "left_source_id": _check_clean_id(raw["left_source_id"], f"join_specs[{idx}].left_source_id"),
        "left_key": _check_col_name(raw["left_key"], f"join_specs[{idx}].left_key"),
        "right_source_id": _check_clean_id(raw["right_source_id"], f"join_specs[{idx}].right_source_id"),
        "right_key": _check_col_name(raw["right_key"], f"join_specs[{idx}].right_key"),
        "join_type": jt_norm,
    }


def _normalize_filter_spec(raw: Any, idx: int, label: str) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        raise FederatedHubQueryFailure("type_error", f"{label}[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - REQUIRED_FILTER_KEYS)
    if unknown:
        raise FederatedHubQueryFailure("unknown_key", f"Unknown key(s) in {label}[{idx}]: {unknown}")
    missing = sorted(REQUIRED_FILTER_KEYS - set(raw.keys()))
    if missing:
        raise FederatedHubQueryFailure("missing_field", f"{label}[{idx}] missing field(s): {missing}")
    op_raw = _check_text_req(raw["op"], f"{label}[{idx}].op", max_len=24).lower()
    op_norm = op_raw if op_raw in FILTER_OPS else "unknown"
    vs = _check_text_req(raw["value_shape"], f"{label}[{idx}].value_shape", max_len=64)
    if _has_secret_in_text(vs):
        raise FederatedHubQueryFailure("secret_in_filter_refused", f"{label}[{idx}].value_shape contains secret-shaped material")
    return {
        "source_id": _check_clean_id(raw["source_id"], f"{label}[{idx}].source_id"),
        "column": _check_col_name(raw["column"], f"{label}[{idx}].column"),
        "op": op_norm,
        "value_shape": vs,
    }


def _normalize_source(raw: Any, idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise FederatedHubQueryFailure("type_error", f"catalog[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_SOURCE_INPUT_KEYS)
    if unknown:
        raise FederatedHubQueryFailure("unknown_key", f"Unknown key(s) in catalog[{idx}]: {unknown}")
    missing = sorted((REQUIRED_SOURCE_KEYS - {"source_seal"}) - set(raw.keys()))
    if missing:
        raise FederatedHubQueryFailure("missing_field", f"catalog[{idx}] missing field(s): {missing}")
    if raw["schema"] != SOURCE_SCHEMA:
        raise FederatedHubQueryFailure("invalid_schema", f"catalog[{idx}].schema must be {SOURCE_SCHEMA!r}")
    obs = raw["observed_at_utc"]
    if obs is not None:
        parse_iso_utc(obs, f"catalog[{idx}].observed_at_utc")
    k_raw = _check_text_req(raw["kind"], f"catalog[{idx}].kind", max_len=32).lower()
    k_norm = k_raw if k_raw in SOURCE_KINDS else "unknown"
    conn_ref = _check_text_req(raw["connector_ref"], f"catalog[{idx}].connector_ref", max_len=200)
    if _has_secret_in_text(conn_ref):
        raise FederatedHubQueryFailure("secret_in_connector_ref", f"catalog[{idx}].connector_ref contains secret-shaped material")
    max_age = raw.get("max_freshness_age_seconds")
    if max_age is not None:
        max_age = _require_strict_int(max_age, f"catalog[{idx}].max_freshness_age_seconds", lo=MAX_AGE_FLOOR, hi=MAX_AGE_CEILING)
    seal = raw.get("source_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _SOURCE_SEAL_RX.match(seal):
            raise FederatedHubQueryFailure("invalid_source_seal", f"catalog[{idx}].source_seal malformed")
        if compute_source_seal(raw) != seal:
            raise FederatedHubQueryFailure("forged_source_seal", f"catalog[{idx}].source_seal mismatch")
        sealed = True
    return (
        {
            "source_id": _check_clean_id(raw["source_id"], f"catalog[{idx}].source_id"),
            "kind": k_norm,
            "connector_ref": conn_ref,
            "schema_digest": _check_sha256_digest_opt(raw["schema_digest"], f"catalog[{idx}].schema_digest"),
            "columns": _check_col_list(raw["columns"], f"catalog[{idx}].columns"),
            "observed_at_utc": obs,
            "read_only": _require_strict_bool(raw["read_only"], f"catalog[{idx}].read_only"),
            "execution_mode": _check_text_req(raw["execution_mode"], f"catalog[{idx}].execution_mode", max_len=48).lower(),
            "join_keys": _check_col_list(raw["join_keys"], f"catalog[{idx}].join_keys"),
            "pushdown_capable": _require_strict_bool(raw["pushdown_capable"], f"catalog[{idx}].pushdown_capable"),
            "max_row_cap": _require_strict_int(
                raw["max_row_cap"], f"catalog[{idx}].max_row_cap", lo=MAX_ROWS_PER_SOURCE_FLOOR, hi=MAX_ROWS_PER_SOURCE_CEILING
            ),
            "max_freshness_age_seconds": max_age,
            "declared_label": _check_text_opt(raw.get("declared_label"), f"catalog[{idx}].declared_label", max_len=128),
            "source_seal": seal,
        },
        sealed,
    )


def _source_payload_key(obj: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        obj["kind"],
        obj["connector_ref"],
        obj["schema_digest"],
        tuple(obj["columns"]),
        obj["observed_at_utc"],
        obj["read_only"],
        obj["execution_mode"],
        tuple(obj["join_keys"]),
        obj["pushdown_capable"],
        obj["max_row_cap"],
        obj["max_freshness_age_seconds"],
        obj["declared_label"],
    )


def _normalize_plan(raw: Any, eff_policy: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise FederatedHubQueryFailure("type_error", "plan must be a mapping or null")
    unknown = sorted(set(raw.keys()) - ALLOWED_PLAN_INPUT_KEYS)
    if unknown:
        raise FederatedHubQueryFailure("unknown_key", f"Unknown key(s) in plan: {unknown}")
    missing = sorted((REQUIRED_PLAN_KEYS - {"plan_seal"}) - set(raw.keys()))
    if missing:
        raise FederatedHubQueryFailure("missing_field", f"plan missing field(s): {missing}")
    if raw["schema"] != PLAN_SCHEMA:
        raise FederatedHubQueryFailure("invalid_schema", f"plan.schema must be {PLAN_SCHEMA!r}")
    parse_iso_utc(raw["planned_at_utc"], "plan.planned_at_utc")
    src_ids_raw = raw["source_ids"]
    if isinstance(src_ids_raw, (str, bytes)) or not isinstance(src_ids_raw, Sequence):
        raise FederatedHubQueryFailure("type_error", "plan.source_ids must be a sequence")
    if len(src_ids_raw) > eff_policy["max_sources"]:
        raise FederatedHubQueryFailure("out_of_bounds", f"plan.source_ids exceeds max_sources={eff_policy['max_sources']}")
    src_ids = [_check_clean_id(s, f"plan.source_ids[{i}]") for i, s in enumerate(src_ids_raw)]

    joins_raw = raw["join_specs"]
    if isinstance(joins_raw, (str, bytes)) or not isinstance(joins_raw, Sequence):
        raise FederatedHubQueryFailure("type_error", "plan.join_specs must be a sequence")
    if len(joins_raw) > eff_policy["max_joins"]:
        raise FederatedHubQueryFailure("out_of_bounds", f"plan.join_specs exceeds max_joins={eff_policy['max_joins']}")
    joins = [_normalize_join_spec(j, i) for i, j in enumerate(joins_raw)]

    fp_raw = raw["filters_pushed"]
    fl_raw = raw["filters_local"]
    if isinstance(fp_raw, (str, bytes)) or not isinstance(fp_raw, Sequence):
        raise FederatedHubQueryFailure("type_error", "plan.filters_pushed must be a sequence")
    if isinstance(fl_raw, (str, bytes)) or not isinstance(fl_raw, Sequence):
        raise FederatedHubQueryFailure("type_error", "plan.filters_local must be a sequence")
    if len(fp_raw) + len(fl_raw) > eff_policy["max_filters"]:
        raise FederatedHubQueryFailure("out_of_bounds", f"plan filters exceed max_filters={eff_policy['max_filters']}")
    fp = [_normalize_filter_spec(f, i, "plan.filters_pushed") for i, f in enumerate(fp_raw)]
    fl = [_normalize_filter_spec(f, i, "plan.filters_local") for i, f in enumerate(fl_raw)]

    caps_raw = raw["row_caps"]
    if not isinstance(caps_raw, Mapping):
        raise FederatedHubQueryFailure("type_error", "plan.row_caps must be a mapping")
    caps: dict[str, int] = {}
    for k, v in sorted(caps_raw.items()):
        cid = _check_clean_id(k, "plan.row_caps key")
        caps[cid] = _require_strict_int(v, f"plan.row_caps.{cid}", lo=MAX_ROWS_PER_SOURCE_FLOOR, hi=MAX_ROWS_PER_SOURCE_CEILING)

    cat_total = raw.get("catalog_total_count")
    if cat_total is not None:
        cat_total = _require_strict_int(cat_total, "plan.catalog_total_count", lo=0, hi=MAX_SOURCES_CEILING)

    seal = raw.get("plan_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _PLAN_SEAL_RX.match(seal):
            raise FederatedHubQueryFailure("invalid_plan_seal", "plan.plan_seal malformed")
        if compute_plan_seal(raw) != seal:
            raise FederatedHubQueryFailure("forged_plan_seal", "plan.plan_seal mismatch")
        sealed = True
    return (
        {
            "plan_id": _check_clean_id(raw["plan_id"], "plan.plan_id"),
            "source_ids": src_ids,
            "join_specs": joins,
            "filters_pushed": fp,
            "filters_local": fl,
            "row_caps": caps,
            "planned_at_utc": raw["planned_at_utc"],
            "execution_mode": _check_text_req(raw["execution_mode"], "plan.execution_mode", max_len=48).lower(),
            "catalog_total_count": cat_total,
            "declared_label": _check_text_opt(raw.get("declared_label"), "plan.declared_label", max_len=128),
            "declared_scope": _check_text_opt(raw.get("declared_scope"), "plan.declared_scope", max_len=128),
            "plan_seal": seal,
        },
        sealed,
    )


def _normalize_result(raw: Any, idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise FederatedHubQueryFailure("type_error", f"results[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_RESULT_INPUT_KEYS)
    if unknown:
        raise FederatedHubQueryFailure("unknown_key", f"Unknown key(s) in results[{idx}]: {unknown}")
    missing = sorted((REQUIRED_RESULT_KEYS - {"result_seal"}) - set(raw.keys()))
    if missing:
        raise FederatedHubQueryFailure("missing_field", f"results[{idx}] missing field(s): {missing}")
    if raw["schema"] != RESULT_SCHEMA:
        raise FederatedHubQueryFailure("invalid_schema", f"results[{idx}].schema must be {RESULT_SCHEMA!r}")
    ps = raw["plan_seal"]
    if not isinstance(ps, str) or not _PLAN_SEAL_RX.match(ps):
        raise FederatedHubQueryFailure("invalid_plan_seal", f"results[{idx}].plan_seal malformed")
    obs = raw["observed_at_utc"]
    if obs is not None:
        parse_iso_utc(obs, f"results[{idx}].observed_at_utc")
    st_raw = _check_text_req(raw["observed_status"], f"results[{idx}].observed_status", max_len=32).lower()
    st_norm = st_raw if st_raw in SOURCE_STATUSES else "unknown"
    obs_cols_raw = raw.get("observed_columns")
    obs_cols = _check_col_list(obs_cols_raw, f"results[{idx}].observed_columns") if obs_cols_raw is not None else None
    lat = raw.get("latency_ms")
    if lat is not None:
        lat = _require_strict_int(lat, f"results[{idx}].latency_ms", lo=0, hi=MAX_LATENCY_MS_CEILING)
    seal = raw.get("result_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _RESULT_SEAL_RX.match(seal):
            raise FederatedHubQueryFailure("invalid_result_seal", f"results[{idx}].result_seal malformed")
        if compute_result_seal(raw) != seal:
            raise FederatedHubQueryFailure("forged_result_seal", f"results[{idx}].result_seal mismatch")
        sealed = True
    return (
        {
            "result_id": _check_clean_id(raw["result_id"], f"results[{idx}].result_id"),
            "plan_seal": ps,
            "source_id": _check_clean_id(raw["source_id"], f"results[{idx}].source_id"),
            "observed_status": st_norm,
            "observed_schema_digest": _check_sha256_digest_opt(raw["observed_schema_digest"], f"results[{idx}].observed_schema_digest"),
            "observed_at_utc": obs,
            "row_count": _require_strict_int(raw["row_count"], f"results[{idx}].row_count", lo=0, hi=MAX_TOTAL_ROWS_CEILING),
            "truncated": _require_strict_bool(raw["truncated"], f"results[{idx}].truncated"),
            "execution_mode": _check_text_req(raw["execution_mode"], f"results[{idx}].execution_mode", max_len=48).lower(),
            "materialized_copy": _require_strict_bool(raw["materialized_copy"], f"results[{idx}].materialized_copy"),
            "observed_columns": obs_cols,
            "latency_ms": lat,
            "failure_reason": _check_text_opt(raw.get("failure_reason"), f"results[{idx}].failure_reason", max_len=200),
            "declared_label": _check_text_opt(raw.get("declared_label"), f"results[{idx}].declared_label", max_len=128),
            "result_seal": seal,
        },
        sealed,
    )


def _result_payload_key(obj: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        obj["plan_seal"],
        obj["source_id"],
        obj["observed_status"],
        obj["observed_schema_digest"],
        obj["observed_at_utc"],
        obj["row_count"],
        obj["truncated"],
        obj["execution_mode"],
        obj["materialized_copy"],
        tuple(obj["observed_columns"]) if obj["observed_columns"] is not None else None,
        obj["latency_ms"],
        obj["failure_reason"],
        obj["declared_label"],
    )


def evaluate_federated_hub_query(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    catalog: Sequence[Mapping[str, Any]] | None = None,
    plan: Mapping[str, Any] | None = None,
    results: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate an offline federated hub query against catalog, sealed plan, and per-source results."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_node = _check_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)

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
            raise FederatedHubQueryFailure("unsupported_surface", f"Surface {s_clean!r} is de-scoped (offline records only)")
        if s_clean not in VALID_SURFACES:
            raise FederatedHubQueryFailure("unsupported_surface", f"Unknown surface {s_clean!r}")
        eff_surf = s_clean

    as_of_dt: datetime | None = None
    if as_of_utc is None:
        reasons.append("missing_as_of_utc")
    else:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise FederatedHubQueryFailure("future_timestamp", "as_of_utc exceeds current UTC time beyond allowed skew")

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_node is None:
        reasons.append("missing_node_id")

    unsealed_record_count = 0
    dup_source_count = 0
    dup_plan_source_count = 0
    dup_result_count = 0
    is_stale = False

    # 1. Normalize catalog registry.
    catalog_by_id: dict[str, tuple[dict[str, Any], bool]] = {}
    if catalog is None:
        reasons.append("missing_catalog")
    else:
        if isinstance(catalog, (str, bytes)) or not isinstance(catalog, Sequence):
            raise FederatedHubQueryFailure("type_error", "catalog must be a sequence")
        if len(catalog) > eff_policy["max_sources"]:
            raise FederatedHubQueryFailure("out_of_bounds", f"catalog exceeds max_sources={eff_policy['max_sources']}")
        for idx, raw_s in enumerate(catalog):
            s_obj, s_sealed = _normalize_source(raw_s, idx)
            sid = s_obj["source_id"]
            if sid in catalog_by_id:
                existing, _ = catalog_by_id[sid]
                if _source_payload_key(existing) != _source_payload_key(s_obj):
                    raise FederatedHubQueryFailure("conflicting_duplicate_source", f"Conflicting duplicate catalog source {sid!r}")
                dup_source_count += 1
                reasons.append("duplicate_catalog_source")
                continue
            catalog_by_id[sid] = (s_obj, s_sealed)
            if not s_sealed:
                unsealed_record_count += 1
                reasons.append("unsealed_source_record")

    # 2. Normalize sealed query plan.
    plan_obj: dict[str, Any] | None = None
    plan_sealed = False
    if plan is None:
        reasons.append("missing_plan")
    else:
        plan_obj, plan_sealed = _normalize_plan(plan, eff_policy)
        if not plan_sealed:
            unsealed_record_count += 1
            reasons.append("unsealed_plan_record")
        if as_of_dt is not None:
            pl_dt = parse_iso_utc(plan_obj["planned_at_utc"], "plan.planned_at_utc")
            if (pl_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise FederatedHubQueryFailure("future_timestamp", "plan.planned_at_utc exceeds as_of_utc")
            if (as_of_dt - pl_dt).total_seconds() > eff_policy["max_plan_age_seconds"]:
                is_stale = True
                reasons.append("stale_query_plan")
        if _is_copy_mode(plan_obj["execution_mode"]):
            refusals.append("copied_snapshot_refused")
            contradictions.append(f"plan_execution_mode_not_in_place:{plan_obj['execution_mode']}")
        elif not _is_in_place_mode(plan_obj["execution_mode"]):
            reasons.append("unknown_execution_mode")
            plan_obj["execution_mode"] = "unknown"
        if plan_obj["declared_scope"] and not eff_scope:
            eff_scope = plan_obj["declared_scope"]
        if plan_obj["declared_label"] and not eff_lbl:
            eff_lbl = plan_obj["declared_label"]

    # 3. Normalize per-source results.
    results_by_source: dict[str, tuple[dict[str, Any], bool]] = {}
    seen_result_ids: dict[str, tuple[Any, ...]] = {}
    if results is None:
        reasons.append("missing_results")
    else:
        if isinstance(results, (str, bytes)) or not isinstance(results, Sequence):
            raise FederatedHubQueryFailure("type_error", "results must be a sequence")
        if len(results) > eff_policy["max_sources"] * 2:
            raise FederatedHubQueryFailure("out_of_bounds", "results sequence exceeds policy bounds")
        for idx, raw_r in enumerate(results):
            r_obj, r_sealed = _normalize_result(raw_r, idx)
            rid = r_obj["result_id"]
            if rid in seen_result_ids:
                if seen_result_ids[rid] != _result_payload_key(r_obj):
                    raise FederatedHubQueryFailure("conflicting_duplicate_result", f"Conflicting duplicate result_id {rid!r}")
                dup_result_count += 1
                reasons.append("duplicate_result_record")
                continue
            seen_result_ids[rid] = _result_payload_key(r_obj)
            sid = r_obj["source_id"]
            if sid in results_by_source:
                existing_r, _ = results_by_source[sid]
                if _result_payload_key(existing_r) != _result_payload_key(r_obj):
                    raise FederatedHubQueryFailure("conflicting_duplicate_result", f"Multiple conflicting results for source {sid!r}")
                dup_result_count += 1
                reasons.append("duplicate_source_result")
                continue
            results_by_source[sid] = (r_obj, r_sealed)
            if not r_sealed:
                unsealed_record_count += 1
                reasons.append("unsealed_result_record")
            if plan_obj is not None and plan_obj["plan_seal"] is not None and r_obj["plan_seal"] != plan_obj["plan_seal"]:
                refusals.append("plan_seal_mismatch")
                contradictions.append(f"result_plan_seal_mismatch:{rid}:{sid}")

    # 4. Derive ordered planned source set (catching duplicates cleanly).
    planned_ids_ordered: list[str] = []
    planned_id_set: set[str] = set()
    if plan_obj is not None:
        for sid in plan_obj["source_ids"]:
            if sid in planned_id_set:
                dup_plan_source_count += 1
                reasons.append("duplicate_plan_source")
                continue
            planned_id_set.add(sid)
            planned_ids_ordered.append(sid)

    # Include any extra result sources not in plan so denominator NEVER drops them.
    extra_result_sources = sorted(set(results_by_source.keys()) - planned_id_set)
    audit_source_ids = sorted(set(planned_ids_ordered) | set(extra_result_sources))

    # 5. Per-source audit.
    source_audits: list[dict[str, Any]] = []
    ok_count = 0
    stale_count = 0
    unreachable_count = 0
    unknown_schema_count = 0
    unknown_count = 0
    unregistered_count = 0
    non_readonly_count = 0
    schema_drift_count = 0
    copied_snapshot_count = 0
    empty_failed_count = 0
    missing_result_count = 0
    row_cap_truncated_count = 0
    total_row_count = 0

    for sid in audit_source_ids:
        cat_entry = catalog_by_id.get(sid)
        res_entry = results_by_source.get(sid)
        in_plan = sid in planned_id_set
        flags: list[str] = []

        if not in_plan:
            flags.append("unplanned_result_source")
            reasons.append("unplanned_result_source")

        if cat_entry is None:
            unregistered_count += 1
            unknown_count += 1
            flags.append("unregistered_source")
            refusals.append("unregistered_source_refused")
            r_obj = res_entry[0] if res_entry is not None else None
            rc = r_obj["row_count"] if r_obj is not None else 0
            if rc == 0:
                empty_failed_count += 1
                flags.append("empty_result_from_non_ok_source_not_absence")
            total_row_count += rc
            source_audits.append(
                {
                    "source_id": sid,
                    "registered": False,
                    "in_plan": in_plan,
                    "kind": "unknown",
                    "read_only": False,
                    "execution_mode": r_obj["execution_mode"] if r_obj else "unknown",
                    "pushdown_capable": False,
                    "declared_schema_digest": None,
                    "observed_schema_digest": r_obj["observed_schema_digest"] if r_obj else None,
                    "schema_drift": False,
                    "observed_at_utc": r_obj["observed_at_utc"] if r_obj else None,
                    "row_cap": None,
                    "row_count": rc,
                    "truncated": bool(r_obj["truncated"]) if r_obj else False,
                    "materialized_copy": bool(r_obj["materialized_copy"]) if r_obj else False,
                    "derived_status": "unknown",
                    "source_sealed": False,
                    "result_sealed": bool(res_entry[1]) if res_entry is not None else False,
                    "empty_reads_as_absence": False,
                    "flags": sorted(set(flags)),
                    "absence_claimable": False,
                }
            )
            continue

        s_obj, s_sealed = cat_entry
        if not s_sealed:
            flags.append("unsealed_source")
        if s_obj["kind"] == "unknown":
            flags.append("unknown_source_kind")
            reasons.append("unknown_source_kind")
        if not _is_valid_connector_ref(s_obj["connector_ref"]):
            flags.append("unknown_connector_ref")
            reasons.append("unknown_connector_ref")
        if not s_obj["read_only"]:
            non_readonly_count += 1
            flags.append("non_readonly_source")
            refusals.append("non_readonly_source_refused")
        if _is_copy_mode(s_obj["execution_mode"]):
            copied_snapshot_count += 1
            flags.append("copied_snapshot_not_in_place")
            refusals.append("copied_snapshot_refused")
            if s_obj["declared_label"] and _norm_key(s_obj["declared_label"]) in ("inplace", "live", "fresh"):
                contradictions.append(f"copied_source_labelled_{_norm_key(s_obj['declared_label'])}:{sid}")
        elif not _is_in_place_mode(s_obj["execution_mode"]):
            flags.append("unknown_execution_mode")
            reasons.append("unknown_execution_mode")

        declared_cap: int | None = None
        if plan_obj is not None:
            declared_cap = plan_obj["row_caps"].get(sid)
            if declared_cap is None and in_plan:
                flags.append("missing_plan_row_cap")
                reasons.append("missing_plan_row_cap")
            elif declared_cap is not None:
                if declared_cap > eff_policy["max_rows_per_source"]:
                    flags.append("row_cap_exceeds_policy")
                    refusals.append("row_cap_exceeded")
                if declared_cap > s_obj["max_row_cap"]:
                    flags.append("row_cap_exceeds_source_bound")
                    refusals.append("row_cap_exceeded")

        # Determine source freshness limit.
        max_age = eff_policy["max_freshness_age_seconds"]
        if s_obj["max_freshness_age_seconds"] is not None:
            max_age = min(max_age, s_obj["max_freshness_age_seconds"])

        schema_drift = False
        derived_status = "unknown"
        rc = 0
        trunc = False
        mat_copy = False
        obs_digest: str | None = None
        obs_ts: str | None = None
        res_mode = s_obj["execution_mode"]
        res_sealed = False

        if res_entry is None:
            missing_result_count += 1
            flags.append("missing_source_result")
            reasons.append("missing_source_result")
            derived_status = "unknown"
        else:
            r_obj, res_sealed = res_entry
            if not res_sealed:
                flags.append("unsealed_result")
            rc = r_obj["row_count"]
            trunc = r_obj["truncated"]
            mat_copy = r_obj["materialized_copy"]
            obs_digest = r_obj["observed_schema_digest"]
            obs_ts = r_obj["observed_at_utc"]
            res_mode = r_obj["execution_mode"]
            derived_status = r_obj["observed_status"]

            if mat_copy or _is_copy_mode(res_mode):
                if "copied_snapshot_not_in_place" not in flags:
                    copied_snapshot_count += 1
                flags.append("copied_snapshot_not_in_place")
                refusals.append("copied_snapshot_refused")
                if r_obj["declared_label"] and _norm_key(r_obj["declared_label"]) in ("inplace", "live", "fresh"):
                    contradictions.append(f"copied_result_labelled_{_norm_key(r_obj['declared_label'])}:{sid}")
            elif not _is_in_place_mode(res_mode):
                res_mode = "unknown"
                flags.append("unknown_execution_mode")
                reasons.append("unknown_execution_mode")

            if declared_cap is not None and rc > declared_cap:
                flags.append("row_count_exceeds_cap")
                refusals.append("row_cap_exceeded")
            if trunc:
                row_cap_truncated_count += 1
                flags.append("row_cap_truncated")
                reasons.append("row_cap_truncated")

            if r_obj["failure_reason"] is not None and derived_status == "ok":
                flags.append("failure_reason_on_ok_source")
                refusals.append("failure_reason_contradiction")
                contradictions.append(f"failure_reason_on_ok_source:{sid}")
                derived_status = "unreachable"

            # Schema drift check (strict digest + exact column list; never coerced!).
            if s_obj["schema_digest"] is None or obs_digest is None:
                schema_drift = True
                schema_drift_count += 1
                flags.append("missing_schema_digest")
                derived_status = "unknown-schema"
                refusals.append("schema_drift_uncoerced")
            elif obs_digest != s_obj["schema_digest"]:
                schema_drift = True
                schema_drift_count += 1
                flags.append("schema_digest_mismatch")
                derived_status = "unknown-schema"
                refusals.append("schema_drift_uncoerced")
                contradictions.append(f"schema_drift_uncoerced:{sid}")
            if r_obj["observed_columns"] is not None and s_obj["columns"] and r_obj["observed_columns"] != s_obj["columns"]:
                if not schema_drift:
                    schema_drift_count += 1
                schema_drift = True
                flags.append("schema_columns_mismatch")
                derived_status = "unknown-schema"
                refusals.append("schema_drift_uncoerced")
                contradictions.append(f"schema_columns_drift:{sid}")

            # Freshness check.
            if obs_ts is None:
                flags.append("missing_observed_timestamp")
                if derived_status == "ok":
                    derived_status = "stale"
                    is_stale = True
            elif as_of_dt is not None:
                obs_dt = parse_iso_utc(obs_ts, f"result.{sid}.observed_at_utc")
                if (obs_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                    raise FederatedHubQueryFailure("future_timestamp", f"result for {sid!r} exceeds as_of_utc")
                if (as_of_dt - obs_dt).total_seconds() > max_age:
                    flags.append("stale_source_result")
                    is_stale = True
                    if derived_status == "ok":
                        derived_status = "stale"

            if r_obj["declared_label"] is not None:
                rl = _norm_key(r_obj["declared_label"])
                if rl in ("live", "fresh", "complete", "gold", "exactlyonce", "healthy") and derived_status != "ok":
                    contradictions.append(f"source_label_{rl}_contradicts_{derived_status}:{sid}")
            if derived_status == "stale" and r_obj["observed_status"] == "ok":
                contradictions.append(f"stale_source_claimed_ok:{sid}")

        # Check catalog observed_at_utc freshness too.
        if s_obj["observed_at_utc"] is None:
            flags.append("catalog_missing_observed_timestamp")
            if derived_status == "ok":
                derived_status = "stale"
                is_stale = True
        elif as_of_dt is not None:
            cat_dt = parse_iso_utc(s_obj["observed_at_utc"], f"catalog.{sid}.observed_at_utc")
            if (cat_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise FederatedHubQueryFailure("future_timestamp", f"catalog source {sid!r} exceeds as_of_utc")
            if (as_of_dt - cat_dt).total_seconds() > max_age:
                flags.append("stale_catalog_entry")
                is_stale = True
                if derived_status == "ok":
                    derived_status = "stale"

        if derived_status == "ok" and (
            s_obj["kind"] == "unknown"
            or not s_obj["read_only"]
            or not _is_valid_connector_ref(s_obj["connector_ref"])
            or "unknown_execution_mode" in flags
        ):
            derived_status = "unknown"
        if "unknown_execution_mode" in flags and not _is_copy_mode(res_mode):
            res_mode = "unknown"

        if derived_status == "ok":
            ok_count += 1
        elif derived_status == "stale":
            stale_count += 1
            reasons.append("stale_source_present")
        elif derived_status == "unreachable":
            unreachable_count += 1
            reasons.append("unreachable_source_present")
        elif derived_status == "unknown-schema":
            unknown_schema_count += 1
            reasons.append("unknown_schema_source_present")
        else:
            unknown_count += 1
            reasons.append("unknown_source_status")

        if derived_status != "ok" and rc == 0:
            empty_failed_count += 1
            flags.append("empty_result_from_non_ok_source_not_absence")

        total_row_count += rc

        if s_obj["declared_label"] is not None:
            sl = _norm_key(s_obj["declared_label"])
            if sl in ("live", "fresh", "complete", "gold", "exactlyonce", "healthy") and derived_status != "ok":
                contradictions.append(f"catalog_label_{sl}_contradicts_{derived_status}:{sid}")

        source_audits.append(
            {
                "source_id": sid,
                "registered": True,
                "in_plan": in_plan,
                "kind": s_obj["kind"],
                "read_only": s_obj["read_only"],
                "execution_mode": res_mode,
                "pushdown_capable": s_obj["pushdown_capable"],
                "declared_schema_digest": s_obj["schema_digest"],
                "observed_schema_digest": obs_digest,
                "schema_drift": schema_drift,
                "observed_at_utc": obs_ts,
                "row_cap": declared_cap,
                "row_count": rc,
                "truncated": trunc,
                "materialized_copy": mat_copy,
                "derived_status": derived_status,
                "source_sealed": s_sealed,
                "result_sealed": res_sealed,
                "empty_reads_as_absence": False,
                "flags": sorted(set(flags)),
                "absence_claimable": False,
            }
        )

    if total_row_count > eff_policy["max_total_rows"]:
        refusals.append("row_cap_exceeded")

    # 6. Join audits (exact declared join keys only; near-name coercion strictly refused).
    join_audits: list[dict[str, Any]] = []
    valid_join_count = 0
    invalid_join_count = 0
    undeclared_join_key_count = 0
    near_name_join_key_count = 0
    if plan_obj is not None:
        for idx, js in enumerate(plan_obj["join_specs"]):
            ls, lk = js["left_source_id"], js["left_key"]
            rs, rk = js["right_source_id"], js["right_key"]
            jflags: list[str] = []
            j_valid = True
            near_hint: str | None = None

            if ls not in planned_id_set or rs not in planned_id_set:
                j_valid = False
                jflags.append("join_source_not_in_plan")
                refusals.append("undeclared_join_key_refused")
            if js["join_type"] == "unknown":
                j_valid = False
                jflags.append("unknown_join_type")
                reasons.append("unknown_join_type")

            l_cat = catalog_by_id.get(ls)
            r_cat = catalog_by_id.get(rs)
            if l_cat is None or r_cat is None:
                j_valid = False
                jflags.append("join_source_unregistered")
                refusals.append("unregistered_source_refused")
            else:
                l_obj, r_obj = l_cat[0], r_cat[0]
                if lk not in l_obj["join_keys"]:
                    j_valid = False
                    undeclared_join_key_count += 1
                    jflags.append("left_key_not_declared")
                    refusals.append("undeclared_join_key_refused")
                    nn = _is_near_name(lk, l_obj["join_keys"])
                    if nn is not None:
                        near_name_join_key_count += 1
                        near_hint = f"left:{lk}~={nn}"
                        jflags.append("near_name_join_key_detected")
                        refusals.append("near_name_join_key_refused")
                        contradictions.append(f"near_name_join_key_refused:{ls}.{lk}~={nn}")
                if rk not in r_obj["join_keys"]:
                    j_valid = False
                    undeclared_join_key_count += 1
                    jflags.append("right_key_not_declared")
                    refusals.append("undeclared_join_key_refused")
                    nn = _is_near_name(rk, r_obj["join_keys"])
                    if nn is not None:
                        near_name_join_key_count += 1
                        near_hint = f"right:{rk}~={nn}" if near_hint is None else f"{near_hint};right:{rk}~={nn}"
                        jflags.append("near_name_join_key_detected")
                        refusals.append("near_name_join_key_refused")
                        contradictions.append(f"near_name_join_key_refused:{rs}.{rk}~={nn}")
                if l_obj["columns"] and lk not in l_obj["columns"]:
                    j_valid = False
                    jflags.append("left_key_not_in_columns")
                    refusals.append("undeclared_join_key_refused")
                if r_obj["columns"] and rk not in r_obj["columns"]:
                    j_valid = False
                    jflags.append("right_key_not_in_columns")
                    refusals.append("undeclared_join_key_refused")

            if j_valid:
                valid_join_count += 1
            else:
                invalid_join_count += 1
            join_audits.append(
                {
                    "join_index": idx,
                    "left_source_id": ls,
                    "left_key": lk,
                    "right_source_id": rs,
                    "right_key": rk,
                    "join_type": js["join_type"],
                    "valid": j_valid,
                    "near_name_hint": near_hint,
                    "flags": sorted(set(jflags)),
                    "absence_claimable": False,
                }
            )

    # 7. Filter pushdown vs local audits.
    filter_audits: list[dict[str, Any]] = []
    filter_pushed_count = 0
    filter_local_count = 0
    invalid_pushdown_count = 0
    invalid_filter_column_count = 0
    if plan_obj is not None:
        for placement, flist in (("pushed", plan_obj["filters_pushed"]), ("local", plan_obj["filters_local"])):
            for fs in flist:
                fsid, fcol = fs["source_id"], fs["column"]
                fflags: list[str] = []
                valid = True
                if placement == "pushed":
                    filter_pushed_count += 1
                else:
                    filter_local_count += 1
                if fs["op"] == "unknown":
                    valid = False
                    fflags.append("unknown_filter_op")
                    reasons.append("unknown_filter_op")
                if fsid not in planned_id_set:
                    valid = False
                    fflags.append("filter_source_not_in_plan")
                    refusals.append("invalid_filter_column_refused")
                cat_entry = catalog_by_id.get(fsid)
                if cat_entry is None:
                    valid = False
                    fflags.append("filter_source_unregistered")
                    refusals.append("unregistered_source_refused")
                else:
                    s_obj = cat_entry[0]
                    if placement == "pushed" and not s_obj["pushdown_capable"]:
                        valid = False
                        invalid_pushdown_count += 1
                        fflags.append("pushdown_on_non_pushdown_source")
                        refusals.append("pushdown_capability_violation")
                        contradictions.append(f"pushdown_claimed_on_non_pushdown_source:{fsid}.{fcol}")
                    if s_obj["columns"] and fcol not in s_obj["columns"]:
                        valid = False
                        invalid_filter_column_count += 1
                        fflags.append("filter_column_not_declared")
                        refusals.append("invalid_filter_column_refused")
                filter_audits.append(
                    {
                        "placement": placement,
                        "source_id": fsid,
                        "column": fcol,
                        "op": fs["op"],
                        "value_shape": fs["value_shape"],
                        "valid": valid,
                        "flags": sorted(set(fflags)),
                    }
                )

    # 8. Subset-of-catalogs presented as all sources check.
    total_known_catalog = len(catalog_by_id)
    if plan_obj is not None and plan_obj["catalog_total_count"] is not None:
        if plan_obj["catalog_total_count"] > total_known_catalog:
            reasons.append("catalog_subset_omits_declared_sources")
            if _is_all_sources_scope(eff_scope):
                contradictions.append("subset_catalog_presented_as_all_sources")
                refusals.append("subset_catalog_as_all_sources_refused")
        total_known_catalog = max(total_known_catalog, plan_obj["catalog_total_count"])
    all_catalog_sources_included = (
        len(catalog_by_id) > 0
        and len(planned_id_set & set(catalog_by_id.keys())) == len(catalog_by_id)
        and (plan_obj is None or plan_obj["catalog_total_count"] is None or plan_obj["catalog_total_count"] <= len(catalog_by_id))
    )
    if _is_all_sources_scope(eff_scope) and not all_catalog_sources_included:
        if "subset_catalog_presented_as_all_sources" not in contradictions:
            contradictions.append("subset_catalog_presented_as_all_sources")
        if "subset_catalog_as_all_sources_refused" not in refusals:
            refusals.append("subset_catalog_as_all_sources_refused")

    # 9. Freshness summary.
    if as_of_dt is None or not source_audits:
        freshness_status = "unknown"
    elif stale_count == 0 and not is_stale:
        freshness_status = "current"
    elif ok_count > 0:
        freshness_status = "mixed"
    else:
        freshness_status = "stale"

    refusals_sorted = sorted(set(refusals))
    missing_core = (
        eff_rid is None
        or eff_surf is None
        or eff_node is None
        or as_of_dt is None
        or catalog is None
        or plan_obj is None
        or results is None
        or len(catalog_by_id) == 0
        or len(planned_ids_ordered) == 0
        or len(source_audits) == 0
    )

    if refusals_sorted:
        verdict = "blocked_federation_violation"
        claim_blocked = True
        partial = True
    elif (
        missing_core
        or unknown_schema_count > 0
        or unknown_count > 0
        or missing_result_count > 0
        or unsealed_record_count > 0
        or dup_source_count > 0
        or dup_plan_source_count > 0
        or dup_result_count > 0
        or invalid_join_count > 0
        or invalid_pushdown_count > 0
        or invalid_filter_column_count > 0
        or "unknown_execution_mode" in reasons
        or "unknown_connector_ref" in reasons
        or "unknown_join_type" in reasons
        or "unknown_filter_op" in reasons
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
    elif stale_count > 0 or unreachable_count > 0 or row_cap_truncated_count > 0 or is_stale:
        verdict = "federated_partial_incomplete"
        claim_blocked = True
        partial = True
    else:
        _rbg_v, _rbg_fs, _rbg_lbl, _rbg_red = _rbg_guard_surface_complete(
            surface="federated_hub_query",
            candidate_verdict="federated_complete_verified",
            records={
                "catalog": catalog,
                "results": results,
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
        if _rbg_v != "federated_complete_verified":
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

    if eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS and verdict != "federated_complete_verified":
        contradictions.append(f"favourable_label_{_norm_key(eff_lbl)}_contradicts_{verdict}")
    if is_stale and eff_lbl is not None and _norm_key(eff_lbl) in ("live", "fresh", "current", "latest"):
        contradictions.append(f"stale_record_presented_{_norm_key(eff_lbl)}")

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveats_sorted = sorted(set(caveats + (["subset_of_catalog_queried"] if not all_catalog_sources_included and len(catalog_by_id) > 0 else [])))

    denom = {
        "catalog_source_count": len(catalog_by_id),
        "planned_source_count": len(planned_ids_ordered),
        "result_source_count": len(results_by_source),
        "ok_source_count": ok_count,
        "stale_source_count": stale_count,
        "unreachable_source_count": unreachable_count,
        "unknown_schema_source_count": unknown_schema_count,
        "unknown_source_count": unknown_count,
        "unregistered_source_count": unregistered_count,
        "non_readonly_source_count": non_readonly_count,
        "schema_drift_count": schema_drift_count,
        "copied_snapshot_count": copied_snapshot_count,
        "empty_failed_source_count": empty_failed_count,
        "missing_result_count": missing_result_count,
        "row_cap_truncated_count": row_cap_truncated_count,
        "total_row_count": total_row_count,
        "join_count": len(join_audits),
        "valid_join_count": valid_join_count,
        "invalid_join_count": invalid_join_count,
        "undeclared_join_key_count": undeclared_join_key_count,
        "near_name_join_key_count": near_name_join_key_count,
        "filter_pushed_count": filter_pushed_count,
        "filter_local_count": filter_local_count,
        "invalid_pushdown_count": invalid_pushdown_count,
        "invalid_filter_column_count": invalid_filter_column_count,
        "duplicate_source_count": dup_source_count,
        "duplicate_plan_source_count": dup_plan_source_count,
        "duplicate_result_count": dup_result_count,
        "unsealed_record_count": unsealed_record_count,
    }

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "unnamed-run",
        "surface": eff_surf or "unknown",
        "node_id": eff_node or "unknown",
        "as_of_utc": as_of_utc,
        "plan_id": plan_obj["plan_id"] if plan_obj is not None else None,
        "plan_seal": plan_obj["plan_seal"] if plan_obj is not None else None,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "freshness_status": freshness_status,
        "is_stale": is_stale,
        "all_catalog_sources_included": all_catalog_sources_included,
        "fleet_wide_verified": False,
        "source_audits": source_audits,
        "join_audits": join_audits,
        "filter_audits": filter_audits,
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
        "limitations": list(FEDERATED_HUB_QUERY_LIMITATIONS),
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
        raise FederatedHubQueryFailure("type_error", "report must be a mapping")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise FederatedHubQueryFailure("unknown_key", f"Unknown key(s) in report: {unknown}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise FederatedHubQueryFailure("missing_report_fields", f"Evaluation report missing field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise FederatedHubQueryFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "fleet_wide_verified", "live_connectors_executed"):
        if report[must_false] is not False:
            raise FederatedHubQueryFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "offline_records_only",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise FederatedHubQueryFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise FederatedHubQueryFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise FederatedHubQueryFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise FederatedHubQueryFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise FederatedHubQueryFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise FederatedHubQueryFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise FederatedHubQueryFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise FederatedHubQueryFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise FederatedHubQueryFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise FederatedHubQueryFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    if report["freshness_status"] not in FRESHNESS_STATES:
        raise FederatedHubQueryFailure("rederivation_mismatch", "invalid freshness_status")
    for bf in ("claim_blocked", "partial", "is_stale", "all_catalog_sources_included", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise FederatedHubQueryFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise FederatedHubQueryFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES:
        if report["surface"] != "unknown" or verdict == "federated_complete_verified" or "missing_surface" not in report["reasons"]:
            raise FederatedHubQueryFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise FederatedHubQueryFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise FederatedHubQueryFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)

    s_audits = report["source_audits"]
    j_audits = report["join_audits"]
    f_audits = report["filter_audits"]

    d_ok = d_stale = d_unr = d_usch = d_unk = d_unreg = d_nonro = d_drift = d_copy = d_empf = d_trunc = d_rows = 0
    for sa in s_audits:
        if sa.get("absence_claimable") is not False or sa.get("empty_reads_as_absence") is not False:
            raise FederatedHubQueryFailure("invariant_violation", "source audit absence flags must be false")
        st = sa.get("derived_status")
        if st == "ok":
            d_ok += 1
        elif st == "stale":
            d_stale += 1
        elif st == "unreachable":
            d_unr += 1
        elif st == "unknown-schema":
            d_usch += 1
        elif st == "unknown":
            d_unk += 1
        else:
            raise FederatedHubQueryFailure("rederivation_mismatch", f"invalid source derived_status: {st!r}")
        if sa.get("registered") is False:
            d_unreg += 1
        elif sa.get("read_only") is False:
            d_nonro += 1
        if sa.get("schema_drift") is True:
            d_drift += 1
        if "copied_snapshot_not_in_place" in (sa.get("flags") or ()):
            d_copy += 1
        if st != "ok" and sa.get("row_count") == 0:
            d_empf += 1
        if sa.get("truncated") is True:
            d_trunc += 1
        d_rows += _require_strict_int(sa.get("row_count"), "source_audit.row_count", lo=0)

    if (
        d_ok != denom["ok_source_count"]
        or d_stale != denom["stale_source_count"]
        or d_unr != denom["unreachable_source_count"]
        or d_usch != denom["unknown_schema_source_count"]
        or d_unk != denom["unknown_source_count"]
        or d_unreg != denom["unregistered_source_count"]
        or d_nonro != denom["non_readonly_source_count"]
        or d_drift != denom["schema_drift_count"]
        or d_copy != denom["copied_snapshot_count"]
        or d_empf != denom["empty_failed_source_count"]
        or d_trunc != denom["row_cap_truncated_count"]
        or d_rows != denom["total_row_count"]
    ):
        raise FederatedHubQueryFailure("rederivation_mismatch", "source audit counts disagree with denominator")

    jv = sum(1 for ja in j_audits if ja.get("valid") is True)
    ji = sum(1 for ja in j_audits if ja.get("valid") is False)
    if len(j_audits) != denom["join_count"] or jv != denom["valid_join_count"] or ji != denom["invalid_join_count"]:
        raise FederatedHubQueryFailure("rederivation_mismatch", "join audit counts disagree with denominator")
    for ja in j_audits:
        if ja.get("absence_claimable") is not False:
            raise FederatedHubQueryFailure("invariant_violation", "join audit absence_claimable must be false")

    fp_c = sum(1 for fa in f_audits if fa.get("placement") == "pushed")
    fl_c = sum(1 for fa in f_audits if fa.get("placement") == "local")
    if fp_c != denom["filter_pushed_count"] or fl_c != denom["filter_local_count"]:
        raise FederatedHubQueryFailure("rederivation_mismatch", "filter audit counts disagree with denominator")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise FederatedHubQueryFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    decl_lbl = report["declared_label"]
    if isinstance(decl_lbl, str) and _norm_key(decl_lbl) in FAVOURABLE_LABELS and verdict != "federated_complete_verified":
        exp_c = f"favourable_label_{_norm_key(decl_lbl)}_contradicts_{verdict}"
        if exp_c not in report["contradictions"]:
            raise FederatedHubQueryFailure("rederivation_mismatch", f"dropped label contradiction {exp_c!r}")
    if _is_all_sources_scope(report["declared_scope"]) and report["all_catalog_sources_included"] is False:
        if "subset_catalog_presented_as_all_sources" not in report["contradictions"]:
            raise FederatedHubQueryFailure("rederivation_mismatch", "dropped subset_catalog_presented_as_all_sources contradiction")

    if verdict == "federated_complete_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["refusals"]
            or report["is_stale"] is not False
            or denom["catalog_source_count"] == 0
            or denom["planned_source_count"] == 0
            or denom["ok_source_count"] == 0
            or denom["stale_source_count"] > 0
            or denom["unreachable_source_count"] > 0
            or denom["unknown_schema_source_count"] > 0
            or denom["unknown_source_count"] > 0
            or denom["unregistered_source_count"] > 0
            or denom["non_readonly_source_count"] > 0
            or denom["schema_drift_count"] > 0
            or denom["copied_snapshot_count"] > 0
            or denom["missing_result_count"] > 0
            or denom["row_cap_truncated_count"] > 0
            or denom["invalid_join_count"] > 0
            or denom["invalid_pushdown_count"] > 0
            or denom["invalid_filter_column_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["duplicate_source_count"] > 0
            or denom["duplicate_plan_source_count"] > 0
            or denom["duplicate_result_count"] > 0
            or "unknown_execution_mode" in report["reasons"]
            or "unknown_connector_ref" in report["reasons"]
            or "unknown_join_type" in report["reasons"]
            or "unknown_filter_op" in report["reasons"]
            or any(sa.get("execution_mode") not in IN_PLACE_EXECUTION_MODES for sa in s_audits)
            or any("unknown_execution_mode" in (sa.get("flags") or ()) for sa in s_audits)
            or any("unknown_connector_ref" in (sa.get("flags") or ()) for sa in s_audits)
        ):
            raise FederatedHubQueryFailure("rederivation_mismatch", "federated_complete_verified invariants violated")
    elif report["claim_blocked"] is not True or report["partial"] is not True:
        raise FederatedHubQueryFailure("rederivation_mismatch", f"verdict {verdict!r} must set claim_blocked=true and partial=true")


def verify_federated_hub_query(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    catalog: Sequence[Mapping[str, Any]] | None = None,
    plan: Mapping[str, Any] | None = None,
    results: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    expected_plan_seal: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source cross-checks, replay bindings, and source re-derivation."""
    _verify_report_internal_consistency(report)
    if expected_plan_seal is not None and report["plan_seal"] != expected_plan_seal:
        raise FederatedHubQueryFailure("replay_mismatch", f"plan_seal mismatch: {report['plan_seal']!r} != {expected_plan_seal!r}")
    source_supplied = catalog is not None or plan is not None or results is not None
    if not source_supplied:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise FederatedHubQueryFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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
    expected = evaluate_federated_hub_query(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        catalog=catalog,
        plan=plan,
        results=results,
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise FederatedHubQueryFailure(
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
            raise FederatedHubQueryFailure("type_error", "verify_source must be a mapping")
        v = verify_federated_hub_query(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_federated_hub_query_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"federated_hub_query:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "fhq_run_id", str(report["run_id"]))
    _add(subj, "fhq_surface", str(report["surface"]))
    _add(subj, "fhq_verdict", str(report["verdict"]))
    _add(subj, "fhq_freshness_status", str(report["freshness_status"]))
    _add(subj, "fhq_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "fhq_partial", str(bool(report["partial"])).lower())
    _add(subj, "fhq_all_catalog_sources_included", str(bool(report["all_catalog_sources_included"])).lower())
    _add(subj, "fhq_live_connectors_executed", "false")
    _add(subj, "fhq_fleet_wide_verified", "false")
    if report["plan_seal"] is not None:
        _add(subj, "fhq_plan_seal", str(report["plan_seal"]))
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"fhq_{k}", str(d[k]))
    for sa in report["source_audits"]:
        ssubj = f"{subj}:source:{sa['source_id']}"
        _add(ssubj, "fhq_source_kind", str(sa["kind"]))
        _add(ssubj, "fhq_derived_status", str(sa["derived_status"]))
        _add(ssubj, "fhq_registered", str(bool(sa["registered"])).lower())
        _add(ssubj, "fhq_schema_drift", str(bool(sa["schema_drift"])).lower())
        _add(ssubj, "fhq_row_count", str(sa["row_count"]))
        _add(ssubj, "fhq_empty_reads_as_absence", "false")
        _add(ssubj, "fhq_absence_claimable", "false")
    for ja in report["join_audits"]:
        jsubj = f"{subj}:join:{ja['join_index']}"
        _add(jsubj, "fhq_join_valid", str(bool(ja["valid"])).lower())
        _add(jsubj, "fhq_join_left", f"{ja['left_source_id']}.{ja['left_key']}")
        _add(jsubj, "fhq_join_right", f"{ja['right_source_id']}.{ja['right_key']}")
        _add(jsubj, "fhq_absence_claimable", "false")
    for fa in report["filter_audits"]:
        _add(subj, f"fhq_filter_{fa['placement']}", f"{fa['source_id']}.{fa['column']}:{fa['op']}")
    for r in report["refusals"]:
        _add(subj, "fhq_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "fhq_contradiction", str(c))
    for cv in report["caveats"]:
        _add(subj, "fhq_caveat", str(cv))
    _add(subj, "fhq_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "fhq_export_verification", export_verification)
    _add(subj, "fhq_absence_claimable", "false")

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
        "plan_seal": report["plan_seal"],
        "verdict": report["verdict"],
        "claim_blocked": report["claim_blocked"],
        "partial": report["partial"],
        "freshness_status": report["freshness_status"],
        "all_catalog_sources_included": report["all_catalog_sources_included"],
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
    proj["non_ok_source_ids"] = [sa["source_id"] for sa in report["source_audits"] if sa["derived_status"] != "ok"]
    proj["schema_drift_source_ids"] = [sa["source_id"] for sa in report["source_audits"] if sa["schema_drift"]]
    proj["unregistered_source_ids"] = [sa["source_id"] for sa in report["source_audits"] if not sa["registered"]]
    proj["empty_failed_source_ids"] = [
        sa["source_id"] for sa in report["source_audits"] if sa["derived_status"] != "ok" and sa["row_count"] == 0
    ]
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="model_gateway", verify_source=verify_source)
    proj["context_safe_for_whole_answer"] = report["verdict"] == "federated_complete_verified" and not report["claim_blocked"]
    proj["needs_human_or_partial_disclaimer"] = bool(report["claim_blocked"] or report["partial"])
    proj["copied_snapshot_count"] = report["denominator"]["copied_snapshot_count"]
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["non_readonly_source_count"] = report["denominator"]["non_readonly_source_count"]
    proj["unregistered_source_count"] = report["denominator"]["unregistered_source_count"]
    proj["invalid_join_count"] = report["denominator"]["invalid_join_count"]
    proj["invalid_pushdown_count"] = report["denominator"]["invalid_pushdown_count"]
    return proj
