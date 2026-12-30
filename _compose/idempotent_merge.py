"""Pure-stdlib idempotent merge with change-hash evaluator (Medallion #4 — safe re-run).

Original pure-stdlib implementation inspired by the *concept* of Silver
``MERGE INTO`` filtered by business-key + ``_row_hash`` anti-join
(``medallion-mining-2026-12-27.md`` #4 — no code copied, no
Spark/Presto/Kafka/Iceberg/watsonx stack adopted, no live connectors or streams
executed; manifests parsed strictly as inert JSON data and never executed):

- **Declared business-key + change-hash scope**: every merge declares
  ``key_columns``, ``hash_columns`` (business columns only), and
  ``hash_algorithm`` (strictly ``"sha256"``; weak hashes such as md5/sha1/crc32
  are refused). Row hashes are re-derived from canonical business columns —
  caller-supplied hashes are cross-checked and never trusted blindly.
- **Change detection != identity proof**: both ``business_key`` AND ``row_hash``
  must match to classify a row as ``unchanged``. Two distinct keys sharing an
  identical ``row_hash`` are NEVER treated as unchanged (Caveated honestly as
  ``hash_match_different_key_not_unchanged``). If a batch row changes any
  payload column present outside ``hash_columns`` while sharing the key and
  hash, the merge is refused (``hash_scope_omits_changed_column_refused``).
- **Safe replay & conflict refusal**: re-applying a ``batch_id`` already in
  ``prior_batches`` with an identical canonical payload digest yields
  ``inserted=0``, ``updated=0``, ``deleted=0``, identical before/after target
  digest, ``no_new_snapshot=True``, and verdict ``merge_no_op_verified``.
  Re-applying the same ``batch_id`` with a mutated payload is refused
  (``mutated_replay_conflict_refused``) and never applied.
- **Explicit tombstones only**: target rows absent from a partial batch are
  NEVER deleted (``omitted_target_keys_preserved_count``). Deletion requires
  ``op="delete"`` with ``tombstone=True``. Implicit delete-from-absence flags
  and subset batches presented as full refresh are refused.
- **Policy floors & strict types**: unknown keys at every level block
  fail-closed; ``null`` policy resolves strictly to bounded ``DEFAULT_POLICY``
  (never weaker); strict types reject string-bools, bool-as-int, floats,
  NaN/Infinity, negative/zero/huge ints (``10**400``), and invalid timestamps.
- **Unkeyed SHA-256 seals** (``idmpl:`` / ``idmrw:`` / ``idmtg:`` / ``idmbc:`` /
  ``idmev:``) are tamper-evident checksums, not keyed cryptographic signatures.
  Verifier, KG export, and surface projections re-derive verdicts and counts
  from source records when supplied, and cross-check summaries against per-row
  ``row_audits`` when no source is supplied (explicitly labeled
  ``seal_and_shape_only_not_source_rederived``).
- ``absence_claimable`` is strictly ``False`` on every verdict, record, row
  audit, projection, and KG triple. Unknown is never safe, absent,
  unrestricted, complete, or no-op.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import math
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "idempotent_merge.policy/1"
TARGET_SCHEMA = "idempotent_merge.target/1"
BATCH_SCHEMA = "idempotent_merge.batch/1"
PRIOR_BATCH_SCHEMA = "idempotent_merge.prior_batch/1"
EVALUATION_SCHEMA = "idempotent_merge.evaluation/1"
KG_TRIPLES_SCHEMA = "idempotent_merge.kg_triples/1"

POLICY_SEAL_PREFIX = "idmpl:"
TARGET_SEAL_PREFIX = "idmtg:"
BATCH_SEAL_PREFIX = "idmbc:"
PRIOR_SEAL_PREFIX = "idmpb:"
EVAL_SEAL_PREFIX = "idmev:"
ROW_HASH_PREFIX = "sha256:"

WIRED_SURFACES: tuple[str, ...] = (
    "portal_hub",
    "model_gateway",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_delta_lake_merge",
    "live_iceberg_merge_into",
    "live_kafka_idempotent_sink",
    "live_cdc_debezium_connector",
    "live_spark_merge_job",
)

SUPPORTED_HASH_ALGORITHMS: frozenset[str] = frozenset({"sha256"})
ROW_OPS: frozenset[str] = frozenset({"upsert", "delete"})
REFRESH_MODES: frozenset[str] = frozenset({"incremental", "partial", "full", "unknown"})
ROW_ACTIONS: frozenset[str] = frozenset(
    {
        "inserted",
        "updated",
        "unchanged",
        "deleted",
        "tombstone_noop",
        "preserved_omitted",
        "refused_conflict",
        "unknown",
    }
)
VERDICTS: frozenset[str] = frozenset(
    {
        "merge_applied_verified",
        "merge_no_op_verified",
        "merge_partial_incomplete",
        "unknown_incomplete",
        "blocked_merge_violation",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "live",
        "gold",
        "exactlyonce",
        "complete",
        "fresh",
        "current",
        "latest",
        "verified",
        "clean",
        "safe",
        "healthy",
        "noop",
        "unchanged",
        "idempotent",
        "full",
        "fullrefresh",
        "whole",
        "fleet",
        "all",
        "allkeys",
        "absent",
        "zero",
    }
)

FULL_SCOPE_TOKENS: frozenset[str] = frozenset(
    {
        "all",
        "allkeys",
        "allrows",
        "allrecords",
        "alldatasets",
        "allsources",
        "full",
        "fullrefresh",
        "complete",
        "completerefresh",
        "entiretable",
        "entiredataset",
        "wholetable",
        "wholedataset",
        "wholesystem",
        "fleet",
        "fleetwide",
        "tablewide",
        "snapshot",
        "replace",
        "replaceall",
        "fullreplace",
        "fullsync",
        "entire",
        "everything",
        "overwrite",
        "overwriteall",
        "unfiltered",
        "mirror",
    }
)

IDEMPOTENT_MERGE_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (idmpl:/idmtg:/idmbc:/idmpb:/idmev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Target snapshots, incoming merge batches, prior batch histories, row hashes, and timestamps are offline provenance claims, not live storage-engine or stream attestation (records_are_claims_not_attestation=true).",
    "Row hashes are change-detection digests over declared business columns only, never identity proof (hash_is_change_detection_not_identity_proof=true); both business_key and row_hash must match for unchanged classification.",
    "absence_claimable is strictly false on every verdict, row audit, projection, and KG triple; omitted keys in a partial batch never prove deletion, and unknown never reads safe, absent, unrestricted, complete, or no_op.",
    "Pure-stdlib offline evaluator only (manifests parsed as inert JSON data, never executed); live_delta_lake_merge, live_iceberg_merge_into, live_kafka_idempotent_sink, live_cdc_debezium_connector, and live_spark_merge_job are de-scoped pending a separate bounds decision.",
    "No Spark, Presto/Trino, Kafka, Iceberg, Flink, Delta Lake, or watsonx dependency or code is adopted; MERGE INTO semantics are verified purely as deterministic offline receipts.",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived.",
    "max_target_rows and max_batch_rows are bounded to [1, 100000], max_prior_batches to [1, 1024], max_columns to [1, 128], max_record_age_seconds to [60, 604800]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
    "Identifier-shaped business keys (emails, user@host, hostnames/FQDNs including extended TLDs, /home/<user>/, /Users/<user>/, Windows user paths, URLs, MACs, UUIDs, SSNs, phones, IPs) are refused (identifier_shaped_business_key_refused) and redacted in row_audits.key_token and contradictions on every surface.",
)

_IDM_OWN_SEAL_RX = re.compile(r"^(?:idmpl|idmtg|idmbc|idmpb|idmev|sha256):[0-9a-f]{64}$")
_MASKED_ID_TAG_RX = re.compile(r"^\[MASKED_IDENTIFIER:[a-z0-9_]+\]$")
_IDM_IDENTIFIER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("url_authority", re.compile(r"https?://[^\s/\"'<>]+")),
    ("email", re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9])")),
    ("user_at_host", re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z][A-Za-z0-9-]{1,62}(?:\.[A-Za-z0-9-]{1,63})*(?![A-Za-z0-9._-])")),
    (
        "hostname",
        re.compile(
            r"(?<![A-Za-z0-9._-])[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
            r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
            r"\.(?:corp\.local|home\.arpa|local|internal|lan|corp|arpa|com|net|org|io|dev|co|gov|edu|cloud|svc|cluster|k8s"
            r"|xyz|app|me|info|biz|site|online|tech|prod|staging|test|box|host|node|vm|srv|home|lab|edge|int|priv|mgmt"
            r"|systems|network|services|digital|space|live|run|top|club|pro|vip|shop|store|blog|news|link|work|team|plus|one|zone|domain)"
            r"(?![A-Za-z0-9.-])",
            re.IGNORECASE,
        ),
    ),
    ("posix_user_path", re.compile(r"(?:/home/|/Users/)[^/\s\"']+(?:/[^\s\"']*)?")),
    ("win_user_path", re.compile(r"[A-Za-z]:[\\/]Users[\\/][^\\/\s\"']+(?:[\\/][^\s\"']*)?")),
    ("mac", re.compile(r"(?<![A-Fa-f0-9])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![A-Fa-f0-9])")),
    ("uuid", re.compile(r"(?<![A-Fa-f0-9])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![A-Fa-f0-9])")),
    ("ssn", re.compile(r"(?<![0-9-])\d{3}-\d{2}-\d{4}(?![0-9-])")),
    ("phone", re.compile(r"(?<![0-9-])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{3}\)[\s.-]?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?![0-9-])")),
    ("ipv4", re.compile(r"(?<![0-9.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?![0-9.])")),
    ("ipv6", re.compile(r"(?<![A-Za-z0-9:])(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}(?![A-Za-z0-9:])")),
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_SAFE_COL_RX = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_SHA256_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^idmpl:[0-9a-f]{64}$")
_TARGET_SEAL_RX = re.compile(r"^idmtg:[0-9a-f]{64}$")
_BATCH_SEAL_RX = re.compile(r"^idmbc:[0-9a-f]{64}$")
_PRIOR_SEAL_RX = re.compile(r"^idmpb:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^idmev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_ROWS_FLOOR = 1
MAX_ROWS_CEILING = 100_000
MAX_PRIOR_BATCHES_FLOOR = 1
MAX_PRIOR_BATCHES_CEILING = 1_024
MAX_COLUMNS_FLOOR = 1
MAX_COLUMNS_CEILING = 128
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 604_800
MAX_SCALAR_INT_ABS = 10**15

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_implicit_delete",
    "allow_mutated_replay",
    "allow_duplicate_batch_key",
    "allow_hash_only_identity",
    "allow_subset_as_full_refresh",
    "allow_weak_hash_algorithm",
    "allow_omitted_changed_column",
    "allow_unsealed_record",
    "skip_row_hash",
    "skip_record_seal",
    "skip_verification",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_implicit_delete": False,
    "allow_mutated_replay": False,
    "allow_duplicate_batch_key": False,
    "allow_hash_only_identity": False,
    "allow_subset_as_full_refresh": False,
    "allow_weak_hash_algorithm": False,
    "allow_omitted_changed_column": False,
    "allow_unsealed_record": False,
    "skip_row_hash": False,
    "skip_record_seal": False,
    "skip_verification": False,
    "trust_label": False,
    "max_target_rows": 10_000,
    "max_batch_rows": 10_000,
    "max_prior_batches": 256,
    "max_columns": 64,
    "max_record_age_seconds": 3600,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_TARGET_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "dataset_id",
        "key_columns",
        "hash_columns",
        "hash_algorithm",
        "rows",
        "recorded_at_utc",
        "target_digest",
        "target_seal",
    }
)
ALLOWED_TARGET_KEYS: frozenset[str] = REQUIRED_TARGET_KEYS | frozenset({"declared_label"})

REQUIRED_TARGET_ROW_KEYS: frozenset[str] = frozenset({"key", "values"})
ALLOWED_TARGET_ROW_KEYS: frozenset[str] = REQUIRED_TARGET_ROW_KEYS | frozenset({"row_hash"})

REQUIRED_BATCH_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "dataset_id",
        "batch_id",
        "key_columns",
        "hash_columns",
        "hash_algorithm",
        "refresh_mode",
        "rows",
        "recorded_at_utc",
        "payload_digest",
        "batch_seal",
    }
)
ALLOWED_BATCH_KEYS: frozenset[str] = REQUIRED_BATCH_KEYS | frozenset(
    {
        "infer_deletes_from_absence",
        "declared_total_keys",
        "declared_inserted",
        "declared_updated",
        "declared_unchanged",
        "declared_deleted",
        "declared_label",
        "declared_scope",
    }
)

REQUIRED_BATCH_ROW_KEYS: frozenset[str] = frozenset({"key", "values", "op", "tombstone"})
ALLOWED_BATCH_ROW_KEYS: frozenset[str] = REQUIRED_BATCH_ROW_KEYS | frozenset({"row_hash"})

REQUIRED_PRIOR_BATCH_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "dataset_id",
        "batch_id",
        "payload_digest",
        "target_digest_before",
        "target_digest_after",
        "applied_at_utc",
        "prior_seal",
    }
)
ALLOWED_PRIOR_BATCH_KEYS: frozenset[str] = REQUIRED_PRIOR_BATCH_KEYS

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "target_before_count",
        "target_after_count",
        "batch_row_count",
        "inserted_count",
        "updated_count",
        "unchanged_count",
        "deleted_count",
        "tombstone_count",
        "tombstone_noop_count",
        "omitted_target_keys_preserved_count",
        "duplicate_batch_key_count",
        "conflict_count",
        "hash_match_different_key_count",
        "omitted_changed_column_count",
        "unsealed_record_count",
        "missing_gate_count",
        "supplied_count_mismatch_count",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "dataset_id",
        "batch_id",
        "as_of_utc",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "is_stale",
        "replay_detected",
        "no_new_snapshot",
        "partial_batch",
        "key_columns",
        "hash_columns",
        "hash_algorithm",
        "hash_scope_declared",
        "refresh_mode",
        "target_digest_before",
        "target_digest_after",
        "batch_payload_digest",
        "row_audits",
        "denominator",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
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
        "hash_is_change_detection_not_identity_proof",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)


class IdempotentMergeFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def digest_text(obj: Any) -> str:
    """Compute a deterministic ``sha256:<hex>`` digest for inert JSON data."""
    return ROW_HASH_PREFIX + _sha256_hex(canonical_json(obj))


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise IdempotentMergeFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_nonfinite(token: str) -> Any:
    raise IdempotentMergeFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw: str) -> Any:
    if not isinstance(raw, str):
        raise IdempotentMergeFailure("type_error", "JSON input must be a str")
    if len(raw.encode("utf-8")) > MAX_JSON_BYTES:
        raise IdempotentMergeFailure("out_of_bounds", f"JSON exceeds {MAX_JSON_BYTES} bytes")
    try:
        return json.loads(raw, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_nonfinite)
    except IdempotentMergeFailure:
        raise
    except (ValueError, RecursionError) as exc:
        raise IdempotentMergeFailure("invalid_json", f"Invalid JSON payload: {exc}") from exc


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def _is_full_scope(scope: str | None) -> bool:
    if scope is None:
        return False
    return _norm_key(scope) in FULL_SCOPE_TOKENS or is_fleet_whole_scope(scope)


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise IdempotentMergeFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int | None = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        if isinstance(val, float) and not math.isfinite(val):
            raise IdempotentMergeFailure("non_finite_constant", f"{field} must be finite strict int")
        raise IdempotentMergeFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise IdempotentMergeFailure("out_of_bounds", f"{field}={val} below floor {lo}")
    if hi is not None and val > hi:
        raise IdempotentMergeFailure("out_of_bounds", f"{field}={val} exceeds ceiling {hi}")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise IdempotentMergeFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if not _SAFE_ID_RX.match(val):
        raise IdempotentMergeFailure("invalid_id", f"{field} failed clean ASCII id check: {val!r}")
    return val


def _check_opt_text(val: Any, field: str, *, max_len: int = 128) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise IdempotentMergeFailure("type_error", f"{field} must be str or null")
    if len(val) > max_len or not val.strip() or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise IdempotentMergeFailure("invalid_text", f"{field} must be bounded printable ASCII")
    return val.strip()


def _check_opt_sha256(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise IdempotentMergeFailure("type_error", f"{field} must be str or null")
    if not _SHA256_DIGEST_RX.match(val):
        raise IdempotentMergeFailure("invalid_digest", f"{field} must match sha256:<64 hex>")
    return val


def _check_scalar_value(val: Any, field: str) -> Any:
    """Validate inert JSON cell value (strictly finite, bounded, no nested code/NaN)."""
    if val is None or isinstance(val, bool):
        return val
    if isinstance(val, int):
        if abs(val) > MAX_SCALAR_INT_ABS:
            raise IdempotentMergeFailure("out_of_bounds", f"{field} integer exceeds safe bound")
        return val
    if isinstance(val, float):
        if not math.isfinite(val):
            raise IdempotentMergeFailure("non_finite_constant", f"{field} must be finite")
        return val
    if isinstance(val, str):
        if len(val) > 512 or any(ord(ch) < 32 and ch not in ("\t", "\n", "\r") for ch in val):
            raise IdempotentMergeFailure("invalid_text", f"{field} string invalid or too long")
        return val
    raise IdempotentMergeFailure("type_error", f"{field} must be JSON scalar (str/int/float/bool/null)")


def _check_scalar_map(val: Any, field: str, *, max_cols: int) -> dict[str, Any]:
    if not isinstance(val, Mapping):
        raise IdempotentMergeFailure("type_error", f"{field} must be a mapping")
    if len(val) > max_cols:
        raise IdempotentMergeFailure("out_of_bounds", f"{field} exceeds max_columns={max_cols}")
    out: dict[str, Any] = {}
    for k, v in sorted(val.items()):
        if not isinstance(k, str) or not _SAFE_COL_RX.match(k):
            raise IdempotentMergeFailure("invalid_column", f"{field} invalid column name: {k!r}")
        out[k] = _check_scalar_value(v, f"{field}.{k}")
    return out


def _check_col_list(val: Any, field: str, *, max_cols: int, allow_empty: bool = False) -> list[str]:
    if val is None:
        if allow_empty:
            return []
        raise IdempotentMergeFailure("type_error", f"{field} must be a list of column names")
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise IdempotentMergeFailure("type_error", f"{field} must be a sequence of column names")
    if len(val) > max_cols:
        raise IdempotentMergeFailure("out_of_bounds", f"{field} exceeds max_columns={max_cols}")
    out: list[str] = []
    seen: set[str] = set()
    for i, item in enumerate(val):
        if not isinstance(item, str) or not _SAFE_COL_RX.match(item):
            raise IdempotentMergeFailure("invalid_column", f"{field}[{i}] invalid column name: {item!r}")
        if item in seen:
            raise IdempotentMergeFailure("duplicate_column", f"Duplicate column {item!r} in {field}")
        seen.add(item)
        out.append(item)
    return sorted(out)


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise IdempotentMergeFailure("invalid_timestamp", f"{field} must match YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise IdempotentMergeFailure("invalid_timestamp", f"{field} invalid calendar timestamp: {val!r}") from exc


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize policy; ``None`` resolves strictly to bounded ``DEFAULT_POLICY``."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise IdempotentMergeFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise IdempotentMergeFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise IdempotentMergeFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise IdempotentMergeFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
    for fk in POLICY_FLOOR_FLAG_KEYS:
        if fk in policy:
            if policy[fk] is None:
                raise IdempotentMergeFailure("null_policy_field", f"policy.{fk} cannot be null")
            bv = _require_strict_bool(policy[fk], f"policy.{fk}")
            if bv is not False:
                raise IdempotentMergeFailure("policy_floor_violation", f"policy.{fk} cannot be weakened to true")
            out[fk] = False
    bounds_spec = (
        ("max_target_rows", MAX_ROWS_FLOOR, MAX_ROWS_CEILING),
        ("max_batch_rows", MAX_ROWS_FLOOR, MAX_ROWS_CEILING),
        ("max_prior_batches", MAX_PRIOR_BATCHES_FLOOR, MAX_PRIOR_BATCHES_CEILING),
        ("max_columns", MAX_COLUMNS_FLOOR, MAX_COLUMNS_CEILING),
        ("max_record_age_seconds", MAX_RECORD_AGE_FLOOR, MAX_RECORD_AGE_CEILING),
    )
    for key, lo, hi in bounds_spec:
        if key in policy:
            if policy[key] is None:
                raise IdempotentMergeFailure("null_policy_field", f"policy.{key} cannot be null")
            out[key] = _require_strict_int(policy[key], f"policy.{key}", lo=lo, hi=hi)
    return out


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def _is_valid_ipv6_token(token: str) -> bool:
    if ":" not in token or len(token) < 2 or re.fullmatch(r"\d{2}:\d{2}:\d{2}", token):
        return False
    try:
        return isinstance(ipaddress.ip_address(token), ipaddress.IPv6Address)
    except ValueError:
        return False


def redact_identifiers(text: str) -> tuple[str, list[str]]:
    """Mask identifier shapes in a string; returns ``(redacted_text, matched_kinds)``."""
    if not isinstance(text, str) or not text:
        return text, []
    stripped = text.strip()
    if _IDM_OWN_SEAL_RX.match(stripped) or _MASKED_ID_TAG_RX.match(stripped):
        return text, []
    out = text
    hits: list[str] = []
    for kind, rx in _IDM_IDENTIFIER_PATTERNS:
        if kind == "ipv6":
            found_v6 = False

            def _sub_v6(m: re.Match[str]) -> str:
                nonlocal found_v6
                tok = m.group(0)
                if _is_valid_ipv6_token(tok):
                    found_v6 = True
                    return "[MASKED_IDENTIFIER:ipv6]"
                return tok

            out = rx.sub(_sub_v6, out)
            if found_v6:
                hits.append("ipv6")
            continue
        if rx.search(out):
            hits.append(kind)
            out = rx.sub(f"[MASKED_IDENTIFIER:{kind}]", out)
    return out, sorted(set(hits))


def _scan_report_for_unmasked_identifiers(report: Mapping[str, Any]) -> list[str]:
    leaks: list[str] = []
    for idx, ra in enumerate(report.get("row_audits") or ()):
        if isinstance(ra, Mapping):
            kt = ra.get("key_token")
            if isinstance(kt, str):
                _, hits = redact_identifiers(kt)
                if hits:
                    leaks.append(f"row_audits[{idx}].key_token:{','.join(hits)}")
    for idx, c in enumerate(report.get("contradictions") or ()):
        if isinstance(c, str):
            _, hits = redact_identifiers(c)
            if hits:
                leaks.append(f"contradictions[{idx}]:{','.join(hits)}")
    return leaks


def _has_complete_hash_values(values: Mapping[str, Any], hash_columns: Sequence[str]) -> bool:
    return bool(hash_columns) and all(c in values and values[c] is not None for c in hash_columns)


def compute_row_hash(values: Mapping[str, Any], hash_columns: Sequence[str]) -> str:
    """Compute SHA-256 change-hash over declared business columns only (sorted)."""
    cols = sorted(hash_columns)
    projected = {col: values.get(col) for col in cols}
    return ROW_HASH_PREFIX + _sha256_hex(canonical_json(projected))


def _canonical_key_token(key_map: Mapping[str, Any], key_columns: Sequence[str]) -> str:
    return canonical_json({col: key_map.get(col) for col in sorted(key_columns)})


def compute_target_digest(
    rows_by_key: Mapping[str, tuple[dict[str, Any], dict[str, Any]]],
    *,
    key_columns: Sequence[str],
    hash_columns: Sequence[str],
) -> str:
    """Deterministic SHA-256 digest of a target snapshot's canonical rows and schema scope."""
    canonical_rows = [
        {
            "key": rows_by_key[k][0],
            "row_hash": compute_row_hash(rows_by_key[k][1], hash_columns) if hash_columns else None,
            "values": rows_by_key[k][1],
        }
        for k in sorted(rows_by_key.keys())
    ]
    payload = {
        "key_columns": sorted(key_columns),
        "hash_columns": sorted(hash_columns),
        "rows": canonical_rows,
    }
    return ROW_HASH_PREFIX + _sha256_hex(canonical_json(payload))


def compute_batch_payload_digest(
    *,
    dataset_id: str,
    batch_id: str,
    key_columns: Sequence[str],
    hash_columns: Sequence[str],
    hash_algorithm: str | None,
    refresh_mode: str,
    rows: Sequence[Mapping[str, Any]],
    infer_deletes_from_absence: bool = False,
    declared_total_keys: int | None = None,
    declared_scope: str | None = None,
    declared_label: str | None = None,
) -> str:
    """Canonical digest of a batch's ops, payloads, and binding metadata (independent of input row ordering)."""
    norm_rows = sorted(
        (
            {
                "key": dict(sorted(r["key"].items())),
                "op": r["op"],
                "tombstone": r["tombstone"],
                "values": dict(sorted(r["values"].items())),
            }
            for r in rows
        ),
        key=lambda x: (canonical_json(x["key"]), x["op"], x["tombstone"], canonical_json(x["values"])),
    )
    payload = {
        "dataset_id": dataset_id,
        "batch_id": batch_id,
        "key_columns": sorted(key_columns),
        "hash_columns": sorted(hash_columns),
        "hash_algorithm": hash_algorithm,
        "refresh_mode": refresh_mode,
        "infer_deletes_from_absence": infer_deletes_from_absence,
        "declared_total_keys": declared_total_keys,
        "declared_scope": declared_scope,
        "declared_label": declared_label,
        "rows": norm_rows,
    }
    return ROW_HASH_PREFIX + _sha256_hex(canonical_json(payload))


def compute_target_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "target_seal"}
    return TARGET_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_batch_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "batch_seal"}
    return BATCH_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_prior_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "prior_seal"}
    return PRIOR_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_evaluation_seal(rep: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rep.items() if k != "evaluation_seal"}
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def build_target_snapshot(
    *,
    dataset_id: str,
    key_columns: Sequence[str],
    hash_columns: Sequence[str],
    rows: Sequence[Mapping[str, Any]],
    recorded_at_utc: str,
    hash_algorithm: str = "sha256",
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Build and seal an offline target snapshot with deterministic target_digest."""
    parse_iso_utc(recorded_at_utc, "target.recorded_at_utc")
    dsid = _check_clean_id(dataset_id, "target.dataset_id")
    kcols = _check_col_list(key_columns, "target.key_columns", max_cols=MAX_COLUMNS_CEILING)
    hcols = _check_col_list(hash_columns, "target.hash_columns", max_cols=MAX_COLUMNS_CEILING, allow_empty=True)
    if not kcols:
        raise IdempotentMergeFailure("missing_field", "target.key_columns cannot be empty")
    alg = _check_opt_text(hash_algorithm, "target.hash_algorithm", max_len=32)
    norm_rows: list[dict[str, Any]] = []
    rows_by_key: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for idx, r in enumerate(rows):
        if not isinstance(r, Mapping):
            raise IdempotentMergeFailure("type_error", f"target.rows[{idx}] must be a mapping")
        unk = sorted(set(r.keys()) - ALLOWED_TARGET_ROW_KEYS)
        if unk:
            raise IdempotentMergeFailure("unknown_key", f"Unknown key(s) in target.rows[{idx}]: {unk}")
        miss = sorted(REQUIRED_TARGET_ROW_KEYS - set(r.keys()))
        if miss:
            raise IdempotentMergeFailure("missing_field", f"Missing key(s) in target.rows[{idx}]: {miss}")
        km = _check_scalar_map(r["key"], f"target.rows[{idx}].key", max_cols=MAX_COLUMNS_CEILING)
        vm = _check_scalar_map(r["values"], f"target.rows[{idx}].values", max_cols=MAX_COLUMNS_CEILING)
        if set(km.keys()) != set(kcols):
            raise IdempotentMergeFailure("key_column_mismatch", f"target.rows[{idx}].key columns must match key_columns")
        kt = _canonical_key_token(km, kcols)
        if kt in rows_by_key:
            raise IdempotentMergeFailure("duplicate_target_key", f"Duplicate target key at index {idx}")
        rows_by_key[kt] = (km, vm)
        rh = compute_row_hash(vm, hcols) if _has_complete_hash_values(vm, hcols) else None
        norm_rows.append({"key": km, "values": vm, "row_hash": rh})
    norm_rows.sort(key=lambda x: _canonical_key_token(x["key"], kcols))
    t_dig = compute_target_digest(rows_by_key, key_columns=kcols, hash_columns=hcols)
    rec: dict[str, Any] = {
        "schema": TARGET_SCHEMA,
        "dataset_id": dsid,
        "key_columns": kcols,
        "hash_columns": hcols,
        "hash_algorithm": alg.lower() if alg is not None else None,
        "rows": norm_rows,
        "recorded_at_utc": recorded_at_utc,
        "target_digest": t_dig,
        "declared_label": _check_opt_text(declared_label, "target.declared_label", max_len=128),
    }
    rec["target_seal"] = compute_target_seal(rec)
    return rec


def build_merge_batch(
    *,
    dataset_id: str,
    batch_id: str,
    key_columns: Sequence[str],
    hash_columns: Sequence[str],
    rows: Sequence[Mapping[str, Any]],
    recorded_at_utc: str,
    refresh_mode: str = "incremental",
    hash_algorithm: str = "sha256",
    infer_deletes_from_absence: bool = False,
    declared_total_keys: int | None = None,
    declared_inserted: int | None = None,
    declared_updated: int | None = None,
    declared_unchanged: int | None = None,
    declared_deleted: int | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Build and seal an offline merge batch record with canonical payload digest."""
    parse_iso_utc(recorded_at_utc, "batch.recorded_at_utc")
    dsid = _check_clean_id(dataset_id, "batch.dataset_id")
    bid = _check_clean_id(batch_id, "batch.batch_id")
    kcols = _check_col_list(key_columns, "batch.key_columns", max_cols=MAX_COLUMNS_CEILING)
    hcols = _check_col_list(hash_columns, "batch.hash_columns", max_cols=MAX_COLUMNS_CEILING, allow_empty=True)
    if not kcols:
        raise IdempotentMergeFailure("missing_field", "batch.key_columns cannot be empty")
    alg = _check_opt_text(hash_algorithm, "batch.hash_algorithm", max_len=32)
    alg_norm = alg.lower() if alg is not None else None
    rm_raw = _check_opt_text(refresh_mode, "batch.refresh_mode", max_len=32)
    rm_norm = rm_raw.lower() if rm_raw is not None and rm_raw.lower() in REFRESH_MODES else "unknown"
    norm_rows: list[dict[str, Any]] = []
    for idx, r in enumerate(rows):
        if not isinstance(r, Mapping):
            raise IdempotentMergeFailure("type_error", f"batch.rows[{idx}] must be a mapping")
        unk = sorted(set(r.keys()) - ALLOWED_BATCH_ROW_KEYS)
        if unk:
            raise IdempotentMergeFailure("unknown_key", f"Unknown key(s) in batch.rows[{idx}]: {unk}")
        miss = sorted(REQUIRED_BATCH_ROW_KEYS - set(r.keys()))
        if miss:
            raise IdempotentMergeFailure("missing_field", f"Missing key(s) in batch.rows[{idx}]: {miss}")
        km = _check_scalar_map(r["key"], f"batch.rows[{idx}].key", max_cols=MAX_COLUMNS_CEILING)
        vm = _check_scalar_map(r["values"], f"batch.rows[{idx}].values", max_cols=MAX_COLUMNS_CEILING)
        if set(km.keys()) != set(kcols):
            raise IdempotentMergeFailure("key_column_mismatch", f"batch.rows[{idx}].key columns must match key_columns")
        op = _check_opt_text(r["op"], f"batch.rows[{idx}].op", max_len=32)
        op_norm = op.lower() if op is not None else "unknown"
        tomb = _require_strict_bool(r["tombstone"], f"batch.rows[{idx}].tombstone")
        rh = _check_opt_sha256(r.get("row_hash"), f"batch.rows[{idx}].row_hash") if "row_hash" in r else (
            compute_row_hash(vm, hcols) if (op_norm == "upsert" and _has_complete_hash_values(vm, hcols)) else None
        )
        norm_rows.append({"key": km, "values": vm, "op": op_norm, "tombstone": tomb, "row_hash": rh})
    norm_rows.sort(
        key=lambda x: (_canonical_key_token(x["key"], kcols), x["op"], x["tombstone"], canonical_json(x["values"]))
    )
    eff_infer_del = _require_strict_bool(infer_deletes_from_absence, "batch.infer_deletes_from_absence")
    eff_decl_total = (
        _require_strict_int(declared_total_keys, "batch.declared_total_keys", lo=0, hi=MAX_ROWS_CEILING)
        if declared_total_keys is not None
        else None
    )
    eff_decl_lbl = _check_opt_text(declared_label, "batch.declared_label", max_len=128)
    eff_decl_scope = _check_opt_text(declared_scope, "batch.declared_scope", max_len=128)
    p_dig = compute_batch_payload_digest(
        dataset_id=dsid,
        batch_id=bid,
        key_columns=kcols,
        hash_columns=hcols,
        hash_algorithm=alg_norm,
        refresh_mode=rm_norm,
        rows=norm_rows,
        infer_deletes_from_absence=eff_infer_del,
        declared_total_keys=eff_decl_total,
        declared_scope=eff_decl_scope,
        declared_label=eff_decl_lbl,
    )
    rec: dict[str, Any] = {
        "schema": BATCH_SCHEMA,
        "dataset_id": dsid,
        "batch_id": bid,
        "key_columns": kcols,
        "hash_columns": hcols,
        "hash_algorithm": alg_norm,
        "refresh_mode": rm_norm,
        "rows": norm_rows,
        "recorded_at_utc": recorded_at_utc,
        "payload_digest": p_dig,
        "infer_deletes_from_absence": eff_infer_del,
        "declared_total_keys": eff_decl_total,
        "declared_inserted": (
            _require_strict_int(declared_inserted, "batch.declared_inserted", lo=0, hi=MAX_ROWS_CEILING)
            if declared_inserted is not None
            else None
        ),
        "declared_updated": (
            _require_strict_int(declared_updated, "batch.declared_updated", lo=0, hi=MAX_ROWS_CEILING)
            if declared_updated is not None
            else None
        ),
        "declared_unchanged": (
            _require_strict_int(declared_unchanged, "batch.declared_unchanged", lo=0, hi=MAX_ROWS_CEILING)
            if declared_unchanged is not None
            else None
        ),
        "declared_deleted": (
            _require_strict_int(declared_deleted, "batch.declared_deleted", lo=0, hi=MAX_ROWS_CEILING)
            if declared_deleted is not None
            else None
        ),
        "declared_label": eff_decl_lbl,
        "declared_scope": eff_decl_scope,
    }
    rec["batch_seal"] = compute_batch_seal(rec)
    return rec


def build_prior_batch_record(
    *,
    dataset_id: str,
    batch_id: str,
    payload_digest: str,
    target_digest_before: str,
    target_digest_after: str,
    applied_at_utc: str,
) -> dict[str, Any]:
    """Build and seal a previously applied batch history record for replay/mutation checks."""
    parse_iso_utc(applied_at_utc, "prior.applied_at_utc")
    p_dig = _check_opt_sha256(payload_digest, "prior.payload_digest")
    t_bef = _check_opt_sha256(target_digest_before, "prior.target_digest_before")
    t_aft = _check_opt_sha256(target_digest_after, "prior.target_digest_after")
    if p_dig is None or t_bef is None or t_aft is None:
        raise IdempotentMergeFailure("invalid_digest", "prior batch digests cannot be null")
    rec: dict[str, Any] = {
        "schema": PRIOR_BATCH_SCHEMA,
        "dataset_id": _check_clean_id(dataset_id, "prior.dataset_id"),
        "batch_id": _check_clean_id(batch_id, "prior.batch_id"),
        "payload_digest": p_dig,
        "target_digest_before": t_bef,
        "target_digest_after": t_aft,
        "applied_at_utc": applied_at_utc,
    }
    rec["prior_seal"] = compute_prior_seal(rec)
    return rec


def _normalize_target(raw: Mapping[str, Any], max_rows: int, max_cols: int) -> tuple[dict[str, Any], bool, dict[str, tuple[dict[str, Any], dict[str, Any]]]]:
    if not isinstance(raw, Mapping):
        raise IdempotentMergeFailure("type_error", "target must be a mapping or null")
    unknown = sorted(set(raw.keys()) - ALLOWED_TARGET_KEYS)
    if unknown:
        raise IdempotentMergeFailure("unknown_key", f"Unknown key(s) in target: {unknown}")
    missing = sorted(REQUIRED_TARGET_KEYS - set(raw.keys()))
    if missing:
        raise IdempotentMergeFailure("missing_field", f"Missing key(s) in target: {missing}")
    if raw["schema"] != TARGET_SCHEMA:
        raise IdempotentMergeFailure("invalid_schema", f"target.schema must be {TARGET_SCHEMA!r}")
    dsid = _check_clean_id(raw["dataset_id"], "target.dataset_id")
    kcols = _check_col_list(raw["key_columns"], "target.key_columns", max_cols=max_cols)
    if not kcols:
        raise IdempotentMergeFailure("missing_field", "target.key_columns cannot be empty")
    hcols = _check_col_list(raw["hash_columns"], "target.hash_columns", max_cols=max_cols, allow_empty=True)
    alg = _check_opt_text(raw["hash_algorithm"], "target.hash_algorithm", max_len=32)
    alg_norm = alg.lower() if alg is not None else None
    rec_ts = raw["recorded_at_utc"]
    if rec_ts is not None:
        parse_iso_utc(rec_ts, "target.recorded_at_utc")
    raw_rows = raw["rows"]
    if isinstance(raw_rows, (str, bytes)) or not isinstance(raw_rows, Sequence):
        raise IdempotentMergeFailure("type_error", "target.rows must be a sequence")
    if len(raw_rows) > max_rows:
        raise IdempotentMergeFailure("out_of_bounds", f"target.rows exceeds max_target_rows={max_rows}")

    rows_by_key: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    norm_rows: list[dict[str, Any]] = []
    for idx, r in enumerate(raw_rows):
        if not isinstance(r, Mapping):
            raise IdempotentMergeFailure("type_error", f"target.rows[{idx}] must be a mapping")
        unk_r = sorted(set(r.keys()) - ALLOWED_TARGET_ROW_KEYS)
        if unk_r:
            raise IdempotentMergeFailure("unknown_key", f"Unknown key(s) in target.rows[{idx}]: {unk_r}")
        miss_r = sorted(REQUIRED_TARGET_ROW_KEYS - set(r.keys()))
        if miss_r:
            raise IdempotentMergeFailure("missing_field", f"Missing key(s) in target.rows[{idx}]: {miss_r}")
        km = _check_scalar_map(r["key"], f"target.rows[{idx}].key", max_cols=max_cols)
        vm = _check_scalar_map(r["values"], f"target.rows[{idx}].values", max_cols=max_cols)
        if set(km.keys()) != set(kcols):
            raise IdempotentMergeFailure("key_column_mismatch", f"target.rows[{idx}].key columns must match key_columns")
        kt = _canonical_key_token(km, kcols)
        if kt in rows_by_key:
            raise IdempotentMergeFailure("duplicate_target_key", f"Duplicate key in target snapshot at index {idx}")
        sup_rh = _check_opt_sha256(r.get("row_hash"), f"target.rows[{idx}].row_hash") if "row_hash" in r else None
        if sup_rh is not None and hcols:
            exp_rh = compute_row_hash(vm, hcols)
            if sup_rh != exp_rh:
                raise IdempotentMergeFailure("forged_row_hash", f"target.rows[{idx}].row_hash disagrees with business columns")
        rows_by_key[kt] = (km, vm)
        norm_rows.append({"key": km, "values": vm, "row_hash": sup_rh})

    supplied_td = _check_opt_sha256(raw["target_digest"], "target.target_digest")
    seal = raw["target_seal"]
    sealed_ok = False
    if seal is not None:
        if not isinstance(seal, str) or not _TARGET_SEAL_RX.match(seal):
            raise IdempotentMergeFailure("invalid_target_seal", "target.target_seal must match idmtg:<64 hex>")
        if compute_target_seal(raw) != seal:
            raise IdempotentMergeFailure("forged_target_seal", "target.target_seal mismatch against canonical body")
        sealed_ok = True

    return (
        {
            "dataset_id": dsid,
            "key_columns": kcols,
            "hash_columns": hcols,
            "hash_algorithm": alg_norm,
            "rows": norm_rows,
            "recorded_at_utc": rec_ts,
            "target_digest": supplied_td,
            "declared_label": _check_opt_text(raw.get("declared_label"), "target.declared_label", max_len=128),
            "target_seal": seal,
        },
        sealed_ok,
        rows_by_key,
    )


def _normalize_batch(raw: Mapping[str, Any], max_rows: int, max_cols: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise IdempotentMergeFailure("type_error", "batch must be a mapping or null")
    unknown = sorted(set(raw.keys()) - ALLOWED_BATCH_KEYS)
    if unknown:
        raise IdempotentMergeFailure("unknown_key", f"Unknown key(s) in batch: {unknown}")
    missing = sorted(REQUIRED_BATCH_KEYS - set(raw.keys()))
    if missing:
        raise IdempotentMergeFailure("missing_field", f"Missing key(s) in batch: {missing}")
    if raw["schema"] != BATCH_SCHEMA:
        raise IdempotentMergeFailure("invalid_schema", f"batch.schema must be {BATCH_SCHEMA!r}")
    dsid = _check_clean_id(raw["dataset_id"], "batch.dataset_id")
    bid = _check_clean_id(raw["batch_id"], "batch.batch_id")
    kcols = _check_col_list(raw["key_columns"], "batch.key_columns", max_cols=max_cols)
    if not kcols:
        raise IdempotentMergeFailure("missing_field", "batch.key_columns cannot be empty")
    hcols = _check_col_list(raw["hash_columns"], "batch.hash_columns", max_cols=max_cols, allow_empty=True)
    alg = _check_opt_text(raw["hash_algorithm"], "batch.hash_algorithm", max_len=32)
    alg_norm = alg.lower() if alg is not None else None
    rm_raw = _check_opt_text(raw["refresh_mode"], "batch.refresh_mode", max_len=32)
    rm_norm = rm_raw.lower() if rm_raw is not None and rm_raw.lower() in REFRESH_MODES else "unknown"
    rec_ts = raw["recorded_at_utc"]
    if rec_ts is not None:
        parse_iso_utc(rec_ts, "batch.recorded_at_utc")
    raw_rows = raw["rows"]
    if isinstance(raw_rows, (str, bytes)) or not isinstance(raw_rows, Sequence):
        raise IdempotentMergeFailure("type_error", "batch.rows must be a sequence")
    if len(raw_rows) > max_rows:
        raise IdempotentMergeFailure("out_of_bounds", f"batch.rows exceeds max_batch_rows={max_rows}")

    norm_rows: list[dict[str, Any]] = []
    for idx, r in enumerate(raw_rows):
        if not isinstance(r, Mapping):
            raise IdempotentMergeFailure("type_error", f"batch.rows[{idx}] must be a mapping")
        unk_r = sorted(set(r.keys()) - ALLOWED_BATCH_ROW_KEYS)
        if unk_r:
            raise IdempotentMergeFailure("unknown_key", f"Unknown key(s) in batch.rows[{idx}]: {unk_r}")
        miss_r = sorted(REQUIRED_BATCH_ROW_KEYS - set(r.keys()))
        if miss_r:
            raise IdempotentMergeFailure("missing_field", f"Missing key(s) in batch.rows[{idx}]: {miss_r}")
        km = _check_scalar_map(r["key"], f"batch.rows[{idx}].key", max_cols=max_cols)
        vm = _check_scalar_map(r["values"], f"batch.rows[{idx}].values", max_cols=max_cols)
        if set(km.keys()) != set(kcols):
            raise IdempotentMergeFailure("key_column_mismatch", f"batch.rows[{idx}].key columns must match key_columns")
        op = _check_opt_text(r["op"], f"batch.rows[{idx}].op", max_len=32)
        op_norm = op.lower() if op is not None else "unknown"
        tomb = _require_strict_bool(r["tombstone"], f"batch.rows[{idx}].tombstone")
        sup_rh = _check_opt_sha256(r.get("row_hash"), f"batch.rows[{idx}].row_hash") if "row_hash" in r else None
        norm_rows.append({"key": km, "values": vm, "op": op_norm, "tombstone": tomb, "row_hash": sup_rh})

    supplied_pd = _check_opt_sha256(raw["payload_digest"], "batch.payload_digest")
    seal = raw["batch_seal"]
    sealed_ok = False
    if seal is not None:
        if not isinstance(seal, str) or not _BATCH_SEAL_RX.match(seal):
            raise IdempotentMergeFailure("invalid_batch_seal", "batch.batch_seal must match idmbc:<64 hex>")
        if compute_batch_seal(raw) != seal:
            raise IdempotentMergeFailure("forged_batch_seal", "batch.batch_seal mismatch against canonical body")
        sealed_ok = True

    return (
        {
            "dataset_id": dsid,
            "batch_id": bid,
            "key_columns": kcols,
            "hash_columns": hcols,
            "hash_algorithm": alg_norm,
            "refresh_mode": rm_norm,
            "rows": norm_rows,
            "recorded_at_utc": rec_ts,
            "payload_digest": supplied_pd,
            "infer_deletes_from_absence": (
                _require_strict_bool(raw["infer_deletes_from_absence"], "batch.infer_deletes_from_absence")
                if "infer_deletes_from_absence" in raw
                else False
            ),
            "declared_total_keys": (
                _require_strict_int(raw["declared_total_keys"], "batch.declared_total_keys", lo=0, hi=MAX_ROWS_CEILING)
                if raw.get("declared_total_keys") is not None
                else None
            ),
            "declared_inserted": (
                _require_strict_int(raw["declared_inserted"], "batch.declared_inserted", lo=0, hi=MAX_ROWS_CEILING)
                if raw.get("declared_inserted") is not None
                else None
            ),
            "declared_updated": (
                _require_strict_int(raw["declared_updated"], "batch.declared_updated", lo=0, hi=MAX_ROWS_CEILING)
                if raw.get("declared_updated") is not None
                else None
            ),
            "declared_unchanged": (
                _require_strict_int(raw["declared_unchanged"], "batch.declared_unchanged", lo=0, hi=MAX_ROWS_CEILING)
                if raw.get("declared_unchanged") is not None
                else None
            ),
            "declared_deleted": (
                _require_strict_int(raw["declared_deleted"], "batch.declared_deleted", lo=0, hi=MAX_ROWS_CEILING)
                if raw.get("declared_deleted") is not None
                else None
            ),
            "declared_label": _check_opt_text(raw.get("declared_label"), "batch.declared_label", max_len=128),
            "declared_scope": _check_opt_text(raw.get("declared_scope"), "batch.declared_scope", max_len=128),
            "batch_seal": seal,
        },
        sealed_ok,
    )


def _normalize_prior_batches(raw_list: Sequence[Mapping[str, Any]] | None, max_prior: int) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise IdempotentMergeFailure("type_error", "prior_batches must be a sequence or null")
    if len(raw_list) > max_prior:
        raise IdempotentMergeFailure("out_of_bounds", f"prior_batches exceeds max_prior_batches={max_prior}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    seen: dict[tuple[str, str], str] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise IdempotentMergeFailure("type_error", f"prior_batches[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_PRIOR_BATCH_KEYS)
        if unk:
            raise IdempotentMergeFailure("unknown_key", f"Unknown key(s) in prior_batches[{idx}]: {unk}")
        miss = sorted(REQUIRED_PRIOR_BATCH_KEYS - set(raw.keys()))
        if miss:
            raise IdempotentMergeFailure("missing_field", f"Missing key(s) in prior_batches[{idx}]: {miss}")
        if raw["schema"] != PRIOR_BATCH_SCHEMA:
            raise IdempotentMergeFailure("invalid_schema", f"prior_batches[{idx}].schema must be {PRIOR_BATCH_SCHEMA!r}")
        dsid = _check_clean_id(raw["dataset_id"], f"prior_batches[{idx}].dataset_id")
        bid = _check_clean_id(raw["batch_id"], f"prior_batches[{idx}].batch_id")
        p_dig = _check_opt_sha256(raw["payload_digest"], f"prior_batches[{idx}].payload_digest")
        t_bef = _check_opt_sha256(raw["target_digest_before"], f"prior_batches[{idx}].target_digest_before")
        t_aft = _check_opt_sha256(raw["target_digest_after"], f"prior_batches[{idx}].target_digest_after")
        if p_dig is None or t_bef is None or t_aft is None:
            raise IdempotentMergeFailure("invalid_digest", f"prior_batches[{idx}] digests cannot be null")
        app_ts = raw["applied_at_utc"]
        if app_ts is not None:
            parse_iso_utc(app_ts, f"prior_batches[{idx}].applied_at_utc")
        seal = raw["prior_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _PRIOR_SEAL_RX.match(seal):
                raise IdempotentMergeFailure("invalid_prior_seal", f"prior_batches[{idx}].prior_seal malformed")
            if compute_prior_seal(raw) != seal:
                raise IdempotentMergeFailure("forged_prior_seal", f"prior_batches[{idx}].prior_seal mismatch")
        pk = (dsid, bid)
        if pk in seen and seen[pk] != p_dig:
            raise IdempotentMergeFailure("conflicting_prior_batch", f"Conflicting prior_batches entry for {dsid}/{bid}")
        seen[pk] = p_dig
        out.append(
            {
                "dataset_id": dsid,
                "batch_id": bid,
                "payload_digest": p_dig,
                "target_digest_before": t_bef,
                "target_digest_after": t_aft,
                "applied_at_utc": app_ts,
                "prior_seal": seal,
            }
        )
    out.sort(key=lambda x: (x["dataset_id"], x["batch_id"], x["applied_at_utc"] or ""))
    return out, unsealed


def evaluate_idempotent_merge(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    target: Mapping[str, Any] | None = None,
    batch: Mapping[str, Any] | None = None,
    prior_batches: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate an offline idempotent merge with change-hash, replay, and tombstone checks."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_node = _check_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _check_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _check_opt_text(declared_scope, "declared_scope", max_len=128)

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
            raise IdempotentMergeFailure("unsupported_surface", f"Surface {s_clean!r} is de-scoped (offline records only)")
        if s_clean not in VALID_SURFACES:
            raise IdempotentMergeFailure("unsupported_surface", f"Unknown surface {s_clean!r}")
        eff_surf = s_clean

    as_of_dt: datetime | None = None
    if as_of_utc is None:
        reasons.append("missing_as_of_utc")
    else:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise IdempotentMergeFailure("future_timestamp", "as_of_utc exceeds current UTC time beyond allowed skew")

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_node is None:
        reasons.append("missing_node_id")

    unsealed_record_count = 0
    missing_gate_count = 0
    supplied_count_mismatch_count = 0
    duplicate_batch_key_count = 0
    conflict_count = 0
    hash_match_different_key_count = 0
    omitted_changed_column_count = 0
    is_stale = False
    replay_detected = False
    no_new_snapshot = False
    partial_batch = False

    norm_priors, prior_unsealed = _normalize_prior_batches(prior_batches, eff_policy["max_prior_batches"])
    unsealed_record_count += prior_unsealed
    if prior_unsealed:
        reasons.append("unsealed_prior_batch")

    t_obj: dict[str, Any] | None = None
    t_sealed = False
    t_rows_before: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    if target is None:
        reasons.append("missing_target")
    else:
        t_obj, t_sealed, t_rows_before = _normalize_target(
            target, eff_policy["max_target_rows"], eff_policy["max_columns"]
        )
        if not t_sealed:
            unsealed_record_count += 1
            reasons.append("unsealed_target")
        if t_obj["recorded_at_utc"] is None:
            is_stale = True
            missing_gate_count += 1
            reasons.append("missing_target_timestamp")
        elif as_of_dt is not None:
            t_dt = parse_iso_utc(t_obj["recorded_at_utc"], "target.recorded_at_utc")
            if (t_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise IdempotentMergeFailure("future_timestamp", "target.recorded_at_utc exceeds as_of_utc")
            if (as_of_dt - t_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                reasons.append("stale_target_snapshot")

    b_obj: dict[str, Any] | None = None
    b_sealed = False
    if batch is None:
        reasons.append("missing_batch")
    else:
        b_obj, b_sealed = _normalize_batch(
            batch, eff_policy["max_batch_rows"], eff_policy["max_columns"]
        )
        if not b_sealed:
            unsealed_record_count += 1
            reasons.append("unsealed_batch")
        if b_obj["recorded_at_utc"] is None:
            is_stale = True
            missing_gate_count += 1
            reasons.append("missing_batch_timestamp")
        elif as_of_dt is not None:
            b_dt = parse_iso_utc(b_obj["recorded_at_utc"], "batch.recorded_at_utc")
            if (b_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise IdempotentMergeFailure("future_timestamp", "batch.recorded_at_utc exceeds as_of_utc")
            if (as_of_dt - b_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                reasons.append("stale_batch_record")

    # Resolve combined label/scope without trusting favourable strings.
    eff_declared_label = eff_lbl if eff_lbl is not None else (b_obj["declared_label"] if b_obj is not None else None)
    eff_declared_scope = eff_scope if eff_scope is not None else (b_obj["declared_scope"] if b_obj is not None else None)

    row_audits: list[dict[str, Any]] = []
    inserted = updated = unchanged = deleted = tombstone_count = tombstone_noop_count = 0
    omitted_preserved = 0
    target_digest_before: str | None = None
    target_digest_after: str | None = None
    batch_payload_digest: str | None = None
    dataset_id = (b_obj["dataset_id"] if b_obj is not None else (t_obj["dataset_id"] if t_obj is not None else "unknown"))
    batch_id = (b_obj["batch_id"] if b_obj is not None else "unknown")
    key_columns: list[str] = []
    hash_columns: list[str] = []
    hash_algorithm = "unknown"
    refresh_mode = b_obj["refresh_mode"] if b_obj is not None else "unknown"
    hash_scope_declared = False

    if t_obj is not None and b_obj is not None:
        key_columns = list(b_obj["key_columns"])
        hash_columns = list(b_obj["hash_columns"])
        hash_algorithm = b_obj["hash_algorithm"] or "unknown"

        # Dataset & schema alignment checks.
        if t_obj["dataset_id"] != b_obj["dataset_id"]:
            refusals.append("cross_dataset_merge_refused")
            contradictions.append(f"dataset_mismatch:{t_obj['dataset_id']}!={b_obj['dataset_id']}")
        if t_obj["key_columns"] != b_obj["key_columns"]:
            refusals.append("key_schema_mismatch_refused")
            contradictions.append("key_columns_mismatch_between_target_and_batch")
        if t_obj["hash_columns"] != b_obj["hash_columns"]:
            refusals.append("hash_scope_mismatch_refused")
            contradictions.append("hash_columns_mismatch_between_target_and_batch")

        # Hash scope & weak-hash checks.
        if not hash_columns:
            missing_gate_count += 1
            reasons.append("missing_hash_scope")
        else:
            hash_scope_declared = True
        if t_obj["hash_algorithm"] not in SUPPORTED_HASH_ALGORITHMS or b_obj["hash_algorithm"] not in SUPPORTED_HASH_ALGORITHMS:
            refusals.append("weak_hash_algorithm_refused")
            contradictions.append(f"unsupported_or_weak_hash_algorithm:{b_obj['hash_algorithm']}")

        # Re-derive target_digest_before and batch_payload_digest.
        computed_t_before = compute_target_digest(
            t_rows_before, key_columns=t_obj["key_columns"], hash_columns=t_obj["hash_columns"]
        )
        target_digest_before = computed_t_before
        if t_obj["target_digest"] is None:
            missing_gate_count += 1
            reasons.append("missing_target_digest")
        elif t_obj["target_digest"] != computed_t_before:
            refusals.append("target_digest_mismatch_refused")
            contradictions.append("supplied_target_digest_disagrees_with_rows")

        computed_p_dig = compute_batch_payload_digest(
            dataset_id=b_obj["dataset_id"],
            batch_id=b_obj["batch_id"],
            key_columns=b_obj["key_columns"],
            hash_columns=b_obj["hash_columns"],
            hash_algorithm=b_obj["hash_algorithm"],
            refresh_mode=b_obj["refresh_mode"],
            rows=b_obj["rows"],
            infer_deletes_from_absence=b_obj["infer_deletes_from_absence"],
            declared_total_keys=b_obj["declared_total_keys"],
            declared_scope=b_obj["declared_scope"],
            declared_label=b_obj["declared_label"],
        )
        batch_payload_digest = computed_p_dig
        if b_obj["payload_digest"] is None:
            missing_gate_count += 1
            reasons.append("missing_batch_payload_digest")
        elif b_obj["payload_digest"] != computed_p_dig:
            refusals.append("batch_payload_digest_mismatch_refused")
            contradictions.append("supplied_batch_payload_digest_disagrees_with_rows")

        # Implicit delete-from-absence refused outright.
        if b_obj["infer_deletes_from_absence"]:
            refusals.append("implicit_delete_from_absence_refused")
            contradictions.append("infer_deletes_from_absence_forbidden")

        # Replay check against prior_batches for same (dataset_id, batch_id).
        prior_matches = [p for p in norm_priors if p["dataset_id"] == dataset_id and p["batch_id"] == batch_id]
        mutated_replay = False
        exact_replay = False
        if prior_matches:
            replay_detected = True
            for p in prior_matches:
                if p["applied_at_utc"] is None:
                    missing_gate_count += 1
                    reasons.append("missing_prior_applied_at_utc")
                    contradictions.append(f"replay_missing_applied_at_utc:{batch_id}")
                elif as_of_dt is not None:
                    p_dt = parse_iso_utc(p["applied_at_utc"], "prior.applied_at_utc")
                    if (p_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                        conflict_count += 1
                        refusals.append("replay_applied_at_future_refused")
                        contradictions.append(f"prior_applied_at_future:{batch_id}")
            if any(p["payload_digest"] != computed_p_dig for p in prior_matches):
                mutated_replay = True
                conflict_count += 1
                refusals.append("mutated_replay_conflict_refused")
                contradictions.append(f"mutated_replay_under_batch_id:{batch_id}")
            else:
                if any(p["target_digest_after"] != computed_t_before for p in prior_matches):
                    conflict_count += 1
                    refusals.append("replay_state_divergence_refused")
                    contradictions.append(f"replay_target_digest_after_mismatch:{batch_id}")
                exact_replay = True

        # Empty batch check.
        if len(b_obj["rows"]) == 0 and not mutated_replay:
            missing_gate_count += 1
            reasons.append("empty_batch_rows")

        # Build target row-hash index to catch hash-only match with different key!
        target_hashes_to_keys: dict[str, set[str]] = {}
        if hash_columns:
            for kt, (_, tv) in t_rows_before.items():
                if _has_complete_hash_values(tv, hash_columns):
                    th = compute_row_hash(tv, hash_columns)
                    target_hashes_to_keys.setdefault(th, set()).add(kt)
                else:
                    missing_gate_count += 1
                    reasons.append("missing_or_null_hash_column_value")
                    miss_tc = sorted(c for c in hash_columns if c not in tv)
                    null_tc = sorted(c for c in hash_columns if c in tv and tv[c] is None)
                    if miss_tc:
                        contradictions.append(f"target_missing_hash_column_value:{','.join(miss_tc)}")
                    if null_tc:
                        contradictions.append(f"target_null_hash_column_value:{','.join(null_tc)}")

        # Evaluate batch rows in deterministic canonical order.
        t_rows_after: dict[str, tuple[dict[str, Any], dict[str, Any]]] = dict(t_rows_before)
        batch_rows_sorted = sorted(
            b_obj["rows"],
            key=lambda x: (_canonical_key_token(x["key"], key_columns), x["op"], x["tombstone"], canonical_json(x["values"])),
        )
        seen_batch_keys: dict[str, int] = {}
        for r in batch_rows_sorted:
            kt = _canonical_key_token(r["key"], key_columns)
            seen_batch_keys[kt] = seen_batch_keys.get(kt, 0) + 1

        duplicate_keys = {kt for kt, cnt in seen_batch_keys.items() if cnt > 1}
        if duplicate_keys:
            duplicate_batch_key_count = len(duplicate_keys)
            conflict_count += len(duplicate_keys)
            refusals.append("duplicate_batch_key_refused")
            contradictions.append(f"duplicate_keys_in_batch:{len(duplicate_keys)}")

        for r in batch_rows_sorted:
            kt = _canonical_key_token(r["key"], key_columns)
            kt_display, kt_id_hits = redact_identifiers(kt)
            r_op = r["op"]
            r_tomb = r["tombstone"]
            r_flags: list[str] = []
            if kt_id_hits:
                refusals.append("identifier_shaped_business_key_refused")
                r_flags.append("identifier_shaped_business_key")
                contradictions.append(f"identifier_shaped_business_key:{','.join(kt_id_hits)}")
            missing_hash_cols = sorted(c for c in hash_columns if c not in r["values"]) if (hash_columns and r_op == "upsert") else []
            null_hash_cols = sorted(c for c in hash_columns if c in r["values"] and r["values"][c] is None) if (hash_columns and r_op == "upsert") else []
            has_incomplete_hash_vals = bool(missing_hash_cols or null_hash_cols)
            r_hash = (
                compute_row_hash(r["values"], hash_columns)
                if (hash_columns and r_op == "upsert" and not has_incomplete_hash_vals)
                else None
            )
            before_entry = t_rows_before.get(kt)
            before_hash = (
                compute_row_hash(before_entry[1], hash_columns)
                if (hash_columns and before_entry is not None and _has_complete_hash_values(before_entry[1], hash_columns))
                else None
            )

            # Cross-check caller-supplied row_hash against recomputed business-column hash.
            if r["row_hash"] is not None and r_hash is not None and r["row_hash"] != r_hash:
                refusals.append("supplied_row_hash_mismatch_refused")
                r_flags.append("supplied_row_hash_mismatch")
                contradictions.append(f"supplied_row_hash_mismatch:{kt_display}")

            # Weak-hash / shared-hash-different-key honesty: NEVER unchanged on hash alone!
            if r_hash is not None:
                matching_keys = target_hashes_to_keys.get(r_hash, set())
                other_keys = {ok for ok in matching_keys if ok != kt}
                if other_keys:
                    hash_match_different_key_count += 1
                    r_flags.append("hash_match_different_key_not_unchanged")
                    caveats.append("hash_match_different_key_not_unchanged")

            if kt_id_hits:
                action = "refused_conflict"
            elif mutated_replay:
                action = "refused_conflict"
                r_flags.append("mutated_replay_never_applied")
            elif kt in duplicate_keys:
                action = "refused_conflict"
                r_flags.append("duplicate_key_in_batch")
            elif r_op == "delete":
                tombstone_count += 1
                if not r_tomb:
                    action = "refused_conflict"
                    conflict_count += 1
                    refusals.append("invalid_tombstone_refused")
                    r_flags.append("delete_without_explicit_tombstone")
                    contradictions.append(f"delete_without_tombstone:{kt_display}")
                elif exact_replay:
                    # On exact replay, target must already reflect deleted state (unchanged).
                    if kt in t_rows_before:
                        action = "refused_conflict"
                        conflict_count += 1
                        refusals.append("replay_state_divergence_refused")
                        r_flags.append("exact_replay_target_still_has_deleted_key")
                        contradictions.append(f"exact_replay_target_divergence:{kt_display}")
                    else:
                        action = "tombstone_noop"
                        tombstone_noop_count += 1
                        r_flags.append("replayed_tombstone_noop")
                elif kt in t_rows_after:
                    del t_rows_after[kt]
                    deleted += 1
                    action = "deleted"
                else:
                    tombstone_noop_count += 1
                    action = "tombstone_noop"
                    r_flags.append("tombstone_key_not_in_target")
            elif r_op == "upsert":
                if r_tomb:
                    action = "refused_conflict"
                    conflict_count += 1
                    refusals.append("invalid_tombstone_refused")
                    r_flags.append("upsert_with_tombstone_true")
                    contradictions.append(f"upsert_with_tombstone_true:{kt_display}")
                elif not hash_columns:
                    action = "unknown"
                    r_flags.append("missing_hash_scope")
                elif has_incomplete_hash_vals:
                    action = "unknown"
                    missing_gate_count += 1
                    reasons.append("missing_or_null_hash_column_value")
                    if missing_hash_cols:
                        r_flags.append("missing_hash_column_value")
                        contradictions.append(f"missing_hash_column_value:{','.join(missing_hash_cols)}")
                    if null_hash_cols:
                        r_flags.append("null_hash_column_value")
                        contradictions.append(f"null_hash_column_value:{','.join(null_hash_cols)}")
                elif before_entry is None:
                    if exact_replay:
                        action = "refused_conflict"
                        conflict_count += 1
                        refusals.append("replay_state_divergence_refused")
                        r_flags.append("exact_replay_missing_prior_insert")
                        contradictions.append(f"exact_replay_target_divergence:{kt_display}")
                    else:
                        t_rows_after[kt] = (r["key"], r["values"])
                        inserted += 1
                        action = "inserted"
                elif before_hash is None:
                    action = "unknown"
                    r_flags.append("target_incomplete_hash_column_value")
                else:
                    assert r_hash is not None
                    if r_hash == before_hash:
                        # Check for changed payload columns omitted from hash_columns!
                        all_cols = set(before_entry[1].keys()) | set(r["values"].keys())
                        omitted_changed = sorted(
                            col for col in (all_cols - set(hash_columns))
                            if before_entry[1].get(col) != r["values"].get(col)
                            or (col in before_entry[1]) != (col in r["values"])
                        )
                        if omitted_changed:
                            omitted_changed_column_count += 1
                            conflict_count += 1
                            refusals.append("hash_scope_omits_changed_column_refused")
                            r_flags.append("hash_scope_omits_changed_column")
                            contradictions.append(f"hash_scope_omits_changed_column:{','.join(omitted_changed)}")
                            action = "refused_conflict"
                        else:
                            unchanged += 1
                            action = "unchanged"
                    else:
                        if exact_replay:
                            action = "refused_conflict"
                            conflict_count += 1
                            refusals.append("replay_state_divergence_refused")
                            r_flags.append("exact_replay_target_differs")
                            contradictions.append(f"exact_replay_target_divergence:{kt_display}")
                        else:
                            t_rows_after[kt] = (r["key"], r["values"])
                            updated += 1
                            action = "updated"
            else:
                action = "refused_conflict"
                conflict_count += 1
                refusals.append("invalid_row_op_refused")
                r_flags.append("unknown_row_op")
                contradictions.append(f"invalid_row_op:{r_op}")

            row_audits.append(
                {
                    "key_token": kt_display,
                    "op": r_op,
                    "tombstone": r_tomb,
                    "action": action,
                    "before_row_hash": before_hash,
                    "after_row_hash": r_hash if action in ("inserted", "updated", "unchanged") else None,
                    "flags": sorted(set(r_flags)),
                    "absence_claimable": False,
                }
            )

        # Target rows absent from batch are NEVER deleted — preserve explicitly!
        batch_key_set = set(seen_batch_keys.keys())
        omitted_keys = sorted(set(t_rows_before.keys()) - batch_key_set)
        omitted_preserved = len(omitted_keys)
        for okt in omitted_keys:
            okt_display, okt_id_hits = redact_identifiers(okt)
            om_flags = ["preserved_absent_from_batch"]
            if okt_id_hits:
                refusals.append("identifier_shaped_business_key_refused")
                om_flags.append("identifier_shaped_business_key")
                contradictions.append(f"identifier_shaped_business_key:{','.join(okt_id_hits)}")
            oh = (
                compute_row_hash(t_rows_before[okt][1], hash_columns)
                if _has_complete_hash_values(t_rows_before[okt][1], hash_columns)
                else None
            )
            row_audits.append(
                {
                    "key_token": okt_display,
                    "op": "omitted",
                    "tombstone": False,
                    "action": "preserved_omitted",
                    "before_row_hash": oh,
                    "after_row_hash": oh,
                    "flags": sorted(set(om_flags)),
                    "absence_claimable": False,
                }
            )

        # If any refusal fired during evaluation, target snapshot is NOT mutated.
        if refusals:
            t_rows_after = dict(t_rows_before)
            target_digest_after = target_digest_before
            no_new_snapshot = True
        else:
            target_digest_after = compute_target_digest(
                t_rows_after, key_columns=t_obj["key_columns"], hash_columns=t_obj["hash_columns"]
            )
            no_new_snapshot = (inserted == 0 and updated == 0 and deleted == 0 and target_digest_after == target_digest_before)

        # Subset / partial batch / full-refresh honesty checks.
        decl_total_keys = b_obj["declared_total_keys"]
        decl_total_zero = bool(decl_total_keys == 0)
        decl_total_mismatch = bool(
            decl_total_keys is not None and decl_total_keys != 0 and decl_total_keys != len(batch_key_set)
        )
        has_omitted = omitted_preserved > 0
        is_partial_shape = has_omitted or decl_total_mismatch or refresh_mode == "partial"
        if decl_total_zero:
            reasons.append("declared_total_keys_zero")
            contradictions.append("declared_total_keys_zero_contradicts_completeness")
        if decl_total_mismatch:
            reasons.append("declared_total_keys_mismatch")
        if has_omitted:
            partial_batch = True
            caveats.append("omitted_target_keys_preserved_not_deleted")
        elif refresh_mode == "partial" or decl_total_mismatch:
            partial_batch = True

        claims_full_refresh = refresh_mode == "full" or _is_full_scope(eff_declared_scope)
        if claims_full_refresh and (has_omitted or (decl_total_keys is not None and decl_total_keys != len(batch_key_set))):
            refusals.append("subset_as_full_refresh_refused")
            contradictions.append("subset_batch_presented_as_full_refresh")
        if claims_full_refresh and decl_total_keys is None and not has_omitted:
            # Whole-scope claim (mode or scope label) with no declared denominator cannot claim complete.
            reasons.append("whole_scope_missing_denominator")
            contradictions.append("whole_scope_missing_denominator")

        # Cross-check caller-supplied counts against derived counts (never trusted!).
        for field, actual in (
            ("declared_inserted", inserted),
            ("declared_updated", updated),
            ("declared_unchanged", unchanged),
            ("declared_deleted", deleted),
        ):
            sup = b_obj[field]
            if sup is not None and sup != actual:
                supplied_count_mismatch_count += 1
                refusals.append("supplied_count_disagrees_with_derived")
                contradictions.append(f"supplied_{field}_mismatch:{sup}!={actual}")

    else:
        t_rows_after = dict(t_rows_before)

    # Sort row_audits canonically for order-independent determinism.
    row_audits.sort(key=lambda ra: (ra["key_token"], ra["op"], ra["action"]))

    # Final verdict derivation (shape ALWAYS governs).
    refusals_sorted = sorted(set(refusals))
    missing_core = (
        eff_rid is None
        or eff_surf is None
        or eff_node is None
        or as_of_dt is None
        or t_obj is None
        or b_obj is None
    )
    decl_total_zero_final = bool(b_obj is not None and b_obj["declared_total_keys"] == 0)
    missing_whole_denom = "whole_scope_missing_denominator" in reasons
    batch_empty = bool(b_obj is not None and len(b_obj["rows"]) == 0)
    has_unknown_op = any(ra["action"] == "unknown" for ra in row_audits)

    if refusals_sorted:
        verdict = "blocked_merge_violation"
        claim_blocked = True
        partial = True
        no_new_snapshot = True
        target_digest_after = target_digest_before
        if inserted or updated or deleted:
            # Never report mutated counts when the merge is refused!
            inserted = updated = deleted = 0
    elif (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or decl_total_zero_final
        or missing_whole_denom
        or batch_empty
        or has_unknown_op
        or refresh_mode == "unknown"
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
    elif is_partial_shape:
        verdict = "merge_partial_incomplete"
        claim_blocked = True
        partial = True
    elif inserted == 0 and updated == 0 and deleted == 0 and target_digest_after == target_digest_before:
        verdict = "merge_no_op_verified"
        claim_blocked = False
        partial = False
        no_new_snapshot = True
    else:
        verdict = "merge_applied_verified"
        claim_blocked = False
        partial = False

    if eff_declared_label is not None:
        nl = _norm_key(eff_declared_label)
        if nl in FAVOURABLE_LABELS and verdict not in ("merge_applied_verified", "merge_no_op_verified"):
            contradictions.append(f"favourable_label_{nl}_contradicts_{verdict}")
        if is_stale and nl in ("live", "fresh", "current", "latest", "complete"):
            contradictions.append(f"stale_record_presented_{nl}")

    target_before_count = len(t_rows_before)
    target_after_count = target_before_count if refusals_sorted else len(t_rows_after)
    batch_row_count = len(b_obj["rows"]) if b_obj is not None else 0

    denom = {
        "target_before_count": target_before_count,
        "target_after_count": target_after_count,
        "batch_row_count": batch_row_count,
        "inserted_count": inserted,
        "updated_count": updated,
        "unchanged_count": unchanged,
        "deleted_count": deleted,
        "tombstone_count": tombstone_count,
        "tombstone_noop_count": tombstone_noop_count,
        "omitted_target_keys_preserved_count": omitted_preserved,
        "duplicate_batch_key_count": duplicate_batch_key_count,
        "conflict_count": conflict_count,
        "hash_match_different_key_count": hash_match_different_key_count,
        "omitted_changed_column_count": omitted_changed_column_count,
        "unsealed_record_count": unsealed_record_count,
        "missing_gate_count": missing_gate_count,
        "supplied_count_mismatch_count": supplied_count_mismatch_count,
    }

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveats_sorted = sorted(set(caveats))

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="idempotent_merge",
        candidate_verdict=verdict,
        records={"target": target, "batch": batch, "prior_batches": prior_batches},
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
        "node_id": eff_node or "unknown",
        "dataset_id": dataset_id,
        "batch_id": batch_id,
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "is_stale": is_stale,
        "replay_detected": replay_detected,
        "no_new_snapshot": no_new_snapshot,
        "partial_batch": partial_batch,
        "key_columns": key_columns,
        "hash_columns": hash_columns,
        "hash_algorithm": hash_algorithm,
        "hash_scope_declared": hash_scope_declared,
        "refresh_mode": refresh_mode,
        "target_digest_before": target_digest_before,
        "target_digest_after": target_digest_after,
        "batch_payload_digest": batch_payload_digest,
        "row_audits": row_audits,
        "denominator": denom,
        "declared_label": eff_declared_label,
        "declared_scope": eff_declared_scope,
        "fleet_wide_verified": False,
        "refusals": refusals_sorted,
        "reasons": reasons_sorted,
        "contradictions": contradictions_sorted,
        "caveats": caveats_sorted,
        "label_contradicts_shape": bool(contradictions_sorted),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(IDEMPOTENT_MERGE_LIMITATIONS),
        "offline_records_only": True,
        "manifest_parsed_never_executed": True,
        "live_connectors_executed": False,
        "hash_is_change_detection_not_identity_proof": True,
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise IdempotentMergeFailure("type_error", "report must be a mapping")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise IdempotentMergeFailure("unknown_key", f"Unknown key(s) in report: {unknown}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise IdempotentMergeFailure("missing_report_fields", f"Evaluation report missing field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise IdempotentMergeFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "fleet_wide_verified", "live_connectors_executed"):
        if report[must_false] is not False:
            raise IdempotentMergeFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "offline_records_only",
        "manifest_parsed_never_executed",
        "hash_is_change_detection_not_identity_proof",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise IdempotentMergeFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise IdempotentMergeFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise IdempotentMergeFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise IdempotentMergeFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise IdempotentMergeFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise IdempotentMergeFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise IdempotentMergeFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise IdempotentMergeFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise IdempotentMergeFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise IdempotentMergeFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    for bf in ("claim_blocked", "partial", "is_stale", "replay_detected", "no_new_snapshot", "partial_batch", "hash_scope_declared", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise IdempotentMergeFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise IdempotentMergeFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES and report["surface"] != "unknown":
        raise IdempotentMergeFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise IdempotentMergeFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise IdempotentMergeFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)

    # Cross-check summary counts against per-row audits.
    ra_list = report["row_audits"]
    if not isinstance(ra_list, list):
        raise IdempotentMergeFailure("type_error", "report.row_audits must be a list")
    c_ins = c_upd = c_unc = c_del = c_tomb = c_tnoop = c_omit = c_batch = 0
    for ra in ra_list:
        if not isinstance(ra, Mapping):
            raise IdempotentMergeFailure("type_error", "row_audit must be a mapping")
        if ra.get("absence_claimable") is not False:
            raise IdempotentMergeFailure("invariant_violation", "row_audit.absence_claimable must be false")
        act = ra.get("action")
        if act not in ROW_ACTIONS:
            raise IdempotentMergeFailure("rederivation_mismatch", f"invalid row_audit action: {act!r}")
        if ra.get("op") == "omitted":
            c_omit += 1
        else:
            c_batch += 1
        if ra.get("op") == "delete":
            c_tomb += 1
        if act == "inserted":
            c_ins += 1
        elif act == "updated":
            c_upd += 1
        elif act == "unchanged":
            c_unc += 1
        elif act == "deleted":
            c_del += 1
        elif act == "tombstone_noop":
            c_tnoop += 1

    if (
        c_batch != denom["batch_row_count"]
        or c_omit != denom["omitted_target_keys_preserved_count"]
        or c_tomb != denom["tombstone_count"]
        or c_tnoop != denom["tombstone_noop_count"]
        or c_unc != denom["unchanged_count"]
    ):
        raise IdempotentMergeFailure("rederivation_mismatch", "row_audits disagree with denominator")

    if verdict != "blocked_merge_violation":
        if c_ins != denom["inserted_count"] or c_upd != denom["updated_count"] or c_del != denom["deleted_count"]:
            raise IdempotentMergeFailure("rederivation_mismatch", "row_audits mutation counts disagree with denominator")
        if denom["target_after_count"] != denom["target_before_count"] + denom["inserted_count"] - denom["deleted_count"]:
            raise IdempotentMergeFailure("rederivation_mismatch", "target_after_count does not reconcile with inserted/deleted")
    else:
        if (
            denom["inserted_count"] != 0
            or denom["updated_count"] != 0
            or denom["deleted_count"] != 0
            or report["no_new_snapshot"] is not True
            or report["target_digest_after"] != report["target_digest_before"]
        ):
            raise IdempotentMergeFailure("rederivation_mismatch", "blocked merge must not mutate target or emit new snapshot")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise IdempotentMergeFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    id_leaks = _scan_report_for_unmasked_identifiers(report)
    if id_leaks:
        raise IdempotentMergeFailure("unmasked_identifier_leak", f"Unmasked identifier(s) in report: {id_leaks}")

    if verdict == "merge_no_op_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["partial_batch"] is not False
            or report["no_new_snapshot"] is not True
            or report["refresh_mode"] == "partial"
            or report["target_digest_before"] is None
            or report["target_digest_after"] != report["target_digest_before"]
            or denom["omitted_target_keys_preserved_count"] != 0
            or "declared_total_keys_mismatch" in report["reasons"]
            or denom["inserted_count"] != 0
            or denom["updated_count"] != 0
            or denom["deleted_count"] != 0
            or report["refusals"]
        ):
            raise IdempotentMergeFailure("rederivation_mismatch", "merge_no_op_verified invariants violated")
    elif verdict == "merge_applied_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["is_stale"] is not False
            or report["hash_scope_declared"] is not True
            or report["refusals"]
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["duplicate_batch_key_count"] > 0
            or denom["conflict_count"] > 0
            or denom["omitted_changed_column_count"] > 0
            or denom["supplied_count_mismatch_count"] > 0
        ):
            raise IdempotentMergeFailure("rederivation_mismatch", "merge_applied_verified invariants violated")
    elif report["claim_blocked"] is not True or report["partial"] is not True:
        raise IdempotentMergeFailure("rederivation_mismatch", f"verdict {verdict!r} must set claim_blocked=true and partial=true")


def verify_idempotent_merge(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    target: Mapping[str, Any] | None = None,
    batch: Mapping[str, Any] | None = None,
    prior_batches: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, cross-checks, replay bindings, and source re-derivation when source records are supplied."""
    _verify_report_internal_consistency(report)
    if target is None and batch is None:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise IdempotentMergeFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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
    expected = evaluate_idempotent_merge(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        target=target,
        batch=batch,
        prior_batches=prior_batches,
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise IdempotentMergeFailure(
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
            raise IdempotentMergeFailure("type_error", "verify_source must be a mapping")
        v = verify_idempotent_merge(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_idempotent_merge_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"idempotent_merge:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "idm_run_id", str(report["run_id"]))
    _add(subj, "idm_surface", str(report["surface"]))
    _add(subj, "idm_dataset_id", str(report["dataset_id"]))
    _add(subj, "idm_batch_id", str(report["batch_id"]))
    _add(subj, "idm_verdict", str(report["verdict"]))
    _add(subj, "idm_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "idm_partial", str(bool(report["partial"])).lower())
    _add(subj, "idm_replay_detected", str(bool(report["replay_detected"])).lower())
    _add(subj, "idm_no_new_snapshot", str(bool(report["no_new_snapshot"])).lower())
    _add(subj, "idm_hash_algorithm", str(report["hash_algorithm"]))
    _add(subj, "idm_target_digest_before", str(report["target_digest_before"] or "unknown"))
    _add(subj, "idm_target_digest_after", str(report["target_digest_after"] or "unknown"))
    _add(subj, "idm_hash_is_change_detection_not_identity_proof", "true")
    _add(subj, "idm_live_connectors_executed", "false")
    _add(subj, "idm_fleet_wide_verified", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"idm_{k}", str(d[k]))
    for r in report["refusals"]:
        _add(subj, "idm_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "idm_contradiction", str(c))
    for cv in report["caveats"]:
        _add(subj, "idm_caveat", str(cv))
    _add(subj, "idm_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "idm_export_verification", export_verification)
    _add(subj, "idm_absence_claimable", "false")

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
        "dataset_id": report["dataset_id"],
        "batch_id": report["batch_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "claim_blocked": report["claim_blocked"],
        "partial": report["partial"],
        "is_stale": report["is_stale"],
        "replay_detected": report["replay_detected"],
        "no_new_snapshot": report["no_new_snapshot"],
        "target_digest_before": report["target_digest_before"],
        "target_digest_after": report["target_digest_after"],
        "denominator": dict(report["denominator"]),
        "refusals": list(report["refusals"]),
        "contradictions": list(report["contradictions"]),
        "caveats": list(report["caveats"]),
        "export_verification": export_verification,
        "source_binding_verified": export_verification == "source_rederived",
        "hash_is_change_detection_not_identity_proof": True,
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
    proj["snapshot_committed"] = (
        report["verdict"] == "merge_applied_verified" and not report["no_new_snapshot"] and not report["claim_blocked"]
    )
    proj["safe_noop_replay"] = report["verdict"] == "merge_no_op_verified" and report["no_new_snapshot"]
    proj["omitted_keys_preserved"] = report["denominator"]["omitted_target_keys_preserved_count"]
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="model_gateway", verify_source=verify_source)
    proj["context_safe_for_merged_answer"] = (
        report["verdict"] in ("merge_applied_verified", "merge_no_op_verified") and not report["claim_blocked"]
    )
    proj["needs_merge_caveat"] = bool(report["claim_blocked"] or report["partial"] or report["caveats"])
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["duplicate_batch_key_count"] = report["denominator"]["duplicate_batch_key_count"]
    proj["conflict_count"] = report["denominator"]["conflict_count"]
    proj["omitted_changed_column_count"] = report["denominator"]["omitted_changed_column_count"]
    proj["hash_match_different_key_count"] = report["denominator"]["hash_match_different_key_count"]
    return proj
