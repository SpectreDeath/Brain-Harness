"""Pure-stdlib trust-tier promotion contract evaluator (Medallion #3 — bronze/silver/gold for hub data).

Original pure-stdlib implementation inspired by the *concept* of Bronze/Silver/Gold
medallion promotion contracts (``medallion-mining-2026-12-27.md`` #3 — no code
copied, no Spark/Presto/Kafka/Iceberg/watsonx stack adopted, no live connectors
or CDC streams executed; manifests parsed strictly as inert JSON data and never
executed):

- **Shape-derived tiers** (``raw`` / ``validated`` / ``consumption``, with
  bronze/silver/gold recognized strictly as aliases for contradiction detection,
  NEVER to grant tier):
  - ``raw`` (Bronze): requires ``source_digest``, ``source_file``,
    ``ingested_at_utc``, ``batch_id``, ``transform_id`` + ``transform_version``,
    ``primitives_as_strings=True`` (so bad data cannot fail or mutate ingest),
    and reconciling counts ``rows_in == rows_out + rows_quarantined +
    rows_deduped`` with ``rows_in > 0``.
  - ``validated`` (Silver): requires valid non-stale ``raw`` parent (matching
    ``parent_record_seal``, ``dataset_id``, ``source_digest``, and
    ``rows_in == parent.rows_out``), ``schema_typed=True``, ``schema_digest``,
    non-empty ``dedupe_rule``, ``quarantine_accounted=True``,
    ``transform_id`` + ``transform_version``, reconciling counts, and no
    duplicate inflation (``unique_key_count >= rows_out`` when declared,
    ``rows_out <= parent.rows_out``).
  - ``consumption`` (Gold): requires valid non-stale ``validated`` parent
    (matching ``parent_record_seal``, ``dataset_id``, ``source_digest``, and
    ``rows_in == parent.rows_out``), non-empty declared ``grain_keys``,
    non-empty ``metric_definitions`` (``metric_id`` + ``definition_digest``),
    ``transform_id`` + ``transform_version``, reconciling counts, and no
    dropped quarantine. Cumulative upstream quarantined rows remain visible in
    ``lineage_quarantined_total`` and are never silently dropped into the
    consumption denominator.
- **No tier skipping**: consumption/gold claims over raw-only or unvalidated
  lineage are refused (``tier_skip_refused``) and block the claim.
- **Re-promotion on source change**: when ``current_source_digests`` declares a
  different ``sha256:`` digest for a dataset, downstream tiers invalidate to
  ``stale`` until re-validated/re-promoted (live CDC / ``derived_recompute``
  execution is de-scoped in writing).
- **Policy floors**: unknown keys at every level block fail-closed; ``null``
  policy resolves strictly to bounded ``DEFAULT_POLICY`` (never weaker);
  strict types reject string-bools, bool-as-int, floats/NaN/Infinity,
  negative/zero/huge ints (``10**400``), and wrong-type timestamps/ids.
- **Unkeyed SHA-256 seals** (``ttppl:`` / ``ttprc:`` / ``ttpev:``) are
  tamper-evident checksums, not keyed cryptographic signatures. Verifier and
  KG export/projections re-derive verdicts and counts when source records are
  supplied and cross-check summaries against per-item audits when no source is
  supplied (honestly labeled ``seal_and_shape_only_not_source_rederived``).
- ``absence_claimable`` is strictly ``False`` on every verdict, audit, record,
  projection, and KG triple. Unknown is never safe, absent, unrestricted,
  complete, or consumption-ready.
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

POLICY_SCHEMA = "trust_tier_promotion.policy/1"
RECORD_SCHEMA = "trust_tier_promotion.record/1"
EVALUATION_SCHEMA = "trust_tier_promotion.evaluation/1"
KG_TRIPLES_SCHEMA = "trust_tier_promotion.kg_triples/1"

POLICY_SEAL_PREFIX = "ttppl:"
RECORD_SEAL_PREFIX = "ttprc:"
EVAL_SEAL_PREFIX = "ttpev:"

WIRED_SURFACES: tuple[str, ...] = (
    "portal_hub",
    "model_gateway",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_lakehouse_catalog_sync",
    "live_cdc_debezium_connector",
    "live_spark_etl_pipeline",
    "live_iceberg_table_commit",
    "live_derived_recompute_executor",
)

CANONICAL_TIERS: tuple[str, ...] = ("raw", "validated", "consumption")
TIER_ALIASES: dict[str, str] = {
    "raw": "raw",
    "bronze": "raw",
    "validated": "validated",
    "silver": "validated",
    "consumption": "consumption",
    "gold": "consumption",
}
TIER_RANK: dict[str, int] = {"raw": 1, "validated": 2, "consumption": 3}

DERIVED_TIER_VALUES: frozenset[str] = frozenset({"raw", "validated", "consumption", "stale", "unknown"})
CHAIN_STATUSES: frozenset[str] = frozenset(
    {
        "consumption_verified",
        "validated_only",
        "raw_only",
        "stale_needs_repromotion",
        "unknown_incomplete",
        "blocked_violation",
    }
)
VERDICTS: frozenset[str] = frozenset(
    {
        "tier_promotion_complete_verified",
        "tier_promotion_partial_incomplete",
        "unknown_incomplete",
        "blocked_tier_promotion_violation",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "gold",
        "consumption",
        "consumptionready",
        "live",
        "fresh",
        "current",
        "latest",
        "complete",
        "verified",
        "clean",
        "safe",
        "healthy",
        "certified",
        "production",
        "prod",
        "trusted",
        "authoritative",
        "exactlyonce",
        "ok",
        "pass",
        "allsources",
        "alldatasets",
        "whole",
        "fleet",
        "absent",
        "zero",
    }
)

ALL_DATASETS_SCOPE_TOKENS: frozenset[str] = frozenset(
    {
        "all",
        "allsources",
        "alldatasets",
        "alltables",
        "alltiers",
        "entiredataset",
        "entirecatalog",
        "wholedataset",
        "wholesystem",
        "every",
        "everydataset",
        "fleet",
        "fleetwide",
        "catalogwide",
        "lakewide",
        "hubwide",
    }
)

TRUST_TIER_PROMOTION_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (ttppl:/ttprc:/ttpev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Tier lineage records, schema digests, row counts, grain keys, metric definitions, and current source digests are offline provenance claims, not live catalog or broker attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, dataset audit, record audit, projection, and KG triple; unknown or missing gate evidence never proves absence, safety, completeness, or consumption readiness.",
    "Pure-stdlib offline evaluator only (manifests parsed as inert JSON data, never executed); live_lakehouse_catalog_sync, live_cdc_debezium_connector, live_spark_etl_pipeline, live_iceberg_table_commit, and live_derived_recompute_executor are de-scoped pending a separate bounds decision.",
    "No Spark, Presto/Trino, Kafka, Iceberg, Flink, or watsonx dependency or code is adopted; bronze/silver/gold are evaluated strictly as shape-derived promotion gates (raw/validated/consumption).",
    "Re-promotion invalidation operates on declared current_source_digests and parent lineage digest matching offline; live CDC streaming and automatic incremental recompute execution are de-scoped.",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived; a consistently re-sealed no-source scope relabel (e.g. declared_scope changed without source inputs) remains an unkeyed-seal residual (source re-derivation rejects it when source inputs are supplied).",
    "max_datasets is bounded to [1, 256], max_records to [1, 1024], max_rows_per_record to [1, 10000000], max_chain_depth to [1, 16], max_record_age_seconds to [60, 604800]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_NOOP_DEDUPE_TOKENS: frozenset[str] = frozenset(
    {
        "none",
        "skip",
        "skipped",
        "todo",
        "tbd",
        "fixme",
        "na",
        "null",
        "nil",
        "noop",
        "disabled",
        "off",
        "false",
        "unknown",
        "placeholder",
        "pending",
        "pass",
        "passthrough",
        "identity",
        "ignore",
        "ignored",
        "bypass",
        "nodedupe",
        "nodedup",
        "noneneeded",
    }
)
_NOOP_DEDUPE_WORD_TOKENS: frozenset[str] = frozenset({"todo", "tbd", "fixme", "placeholder", "noop"})
_TIER_NOISE_SUFFIXES: tuple[str, ...] = (
    "ready",
    "verified",
    "certified",
    "grade",
    "layer",
    "level",
    "stage",
    "zone",
    "table",
    "dataset",
    "data",
    "tier",
)
_TIER_NOISE_PREFIXES: tuple[str, ...] = ("tier", "stage", "layer", "zone")
_TTP_IDENTIFIER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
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
    ("ipv4", re.compile(r"(?<![0-9.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?![0-9.])")),
    ("ssn", re.compile(r"(?<![0-9-])\d{3}-\d{2}-\d{4}(?![0-9-])")),
)
_SHA256_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^ttppl:[0-9a-f]{64}$")
_RECORD_SEAL_RX = re.compile(r"^ttprc:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^ttpev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_DATASETS_FLOOR = 1
MAX_DATASETS_CEILING = 256
MAX_RECORDS_FLOOR = 1
MAX_RECORDS_CEILING = 1024
MAX_ROWS_PER_RECORD_FLOOR = 1
MAX_ROWS_PER_RECORD_CEILING = 10_000_000
MAX_CHAIN_DEPTH_FLOOR = 1
MAX_CHAIN_DEPTH_CEILING = 16
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 604_800
MAX_ROW_CEILING = 10**12

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_tier_skip",
    "allow_label_promotion",
    "allow_missing_gate_promotion",
    "allow_stale_upstream_consumption",
    "allow_unreconciled_counts",
    "allow_dropped_quarantine",
    "allow_duplicate_inflation",
    "allow_missing_grain",
    "allow_missing_transform_version",
    "allow_unsealed_record",
    "allow_subset_as_all_sources",
    "skip_record_seal",
    "skip_verification",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_tier_skip": False,
    "allow_label_promotion": False,
    "allow_missing_gate_promotion": False,
    "allow_stale_upstream_consumption": False,
    "allow_unreconciled_counts": False,
    "allow_dropped_quarantine": False,
    "allow_duplicate_inflation": False,
    "allow_missing_grain": False,
    "allow_missing_transform_version": False,
    "allow_unsealed_record": False,
    "allow_subset_as_all_sources": False,
    "skip_record_seal": False,
    "skip_verification": False,
    "trust_label": False,
    "max_datasets": 64,
    "max_records": 256,
    "max_rows_per_record": 1_000_000,
    "max_chain_depth": 8,
    "max_record_age_seconds": 3600,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_RECORD_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "record_id",
        "dataset_id",
        "declared_tier",
        "source_digest",
        "batch_id",
        "transform_id",
        "transform_version",
        "recorded_at_utc",
        "parent_record_seal",
        "rows_in",
        "rows_out",
        "rows_quarantined",
        "rows_deduped",
        "record_seal",
    }
)
OPTIONAL_RECORD_KEYS: frozenset[str] = frozenset(
    {
        "source_file",
        "ingested_at_utc",
        "primitives_as_strings",
        "schema_typed",
        "schema_digest",
        "dedupe_rule",
        "quarantine_accounted",
        "unique_key_count",
        "grain_keys",
        "metric_definitions",
        "quarantine_dropped",
        "consumption_denominator_includes_quarantined",
        "claimed_tier",
        "declared_label",
        "declared_rows_total",
    }
)
ALLOWED_RECORD_INPUT_KEYS: frozenset[str] = REQUIRED_RECORD_KEYS | OPTIONAL_RECORD_KEYS
ALLOWED_METRIC_DEF_KEYS: frozenset[str] = frozenset({"metric_id", "definition_digest"})

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "dataset_count",
        "record_count",
        "consumption_dataset_count",
        "validated_only_dataset_count",
        "raw_only_dataset_count",
        "stale_dataset_count",
        "unknown_dataset_count",
        "blocked_dataset_count",
        "total_rows_in",
        "total_rows_out",
        "total_rows_quarantined",
        "total_rows_deduped",
        "tier_skip_count",
        "unreconciled_count",
        "quarantine_dropped_count",
        "duplicate_inflation_count",
        "stale_upstream_count",
        "missing_gate_count",
        "unsealed_record_count",
        "duplicate_record_count",
        "supplied_count_mismatch_count",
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
        "all_declared_datasets_included",
        "fleet_wide_verified",
        "dataset_audits",
        "record_audits",
        "current_source_digests",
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


class TrustTierPromotionFailure(ValueError):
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
    return "sha256:" + _sha256_hex(canonical_json(obj))


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise TrustTierPromotionFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_nonfinite(token: str) -> Any:
    raise TrustTierPromotionFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw: str) -> Any:
    if not isinstance(raw, str):
        raise TrustTierPromotionFailure("type_error", "JSON input must be a str")
    if len(raw.encode("utf-8")) > MAX_JSON_BYTES:
        raise TrustTierPromotionFailure("out_of_bounds", f"JSON exceeds {MAX_JSON_BYTES} bytes")
    try:
        return json.loads(raw, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_nonfinite)
    except TrustTierPromotionFailure:
        raise
    except (ValueError, RecursionError) as exc:
        raise TrustTierPromotionFailure("invalid_json", f"Invalid JSON payload: {exc}") from exc


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def _is_all_datasets_scope(scope: str | None) -> bool:
    if scope is None:
        return False
    return _norm_key(scope) in ALL_DATASETS_SCOPE_TOKENS or is_fleet_whole_scope(scope)


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise TrustTierPromotionFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int | None = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        if isinstance(val, float) and not math.isfinite(val):
            raise TrustTierPromotionFailure("non_finite_constant", f"{field} must be finite strict int")
        raise TrustTierPromotionFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise TrustTierPromotionFailure("out_of_bounds", f"{field}={val} below floor {lo}")
    if hi is not None and val > hi:
        raise TrustTierPromotionFailure("out_of_bounds", f"{field}={val} exceeds ceiling {hi}")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise TrustTierPromotionFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if not _SAFE_ID_RX.match(val):
        raise TrustTierPromotionFailure("invalid_id", f"{field} failed clean ASCII id check: {val!r}")
    return val


def _check_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _check_clean_id(val, field)


def _check_opt_text(val: Any, field: str, *, max_len: int = 256) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise TrustTierPromotionFailure("type_error", f"{field} must be str or null")
    if len(val) > max_len or not val.strip() or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise TrustTierPromotionFailure("invalid_text", f"{field} must be bounded printable ASCII")
    return val


def _check_opt_sha256(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise TrustTierPromotionFailure("type_error", f"{field} must be str or null")
    if not _SHA256_DIGEST_RX.match(val):
        raise TrustTierPromotionFailure("invalid_digest", f"{field} must match sha256:<64 hex>")
    return val


def _check_opt_parent_seal(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise TrustTierPromotionFailure("type_error", f"{field} must be str or null")
    if not _RECORD_SEAL_RX.match(val):
        raise TrustTierPromotionFailure("invalid_record_seal", f"{field} must match ttprc:<64 hex>")
    return val


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise TrustTierPromotionFailure("invalid_timestamp", f"{field} must match YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise TrustTierPromotionFailure("invalid_timestamp", f"{field} invalid calendar timestamp: {val!r}") from exc


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize policy; ``None`` resolves strictly to bounded ``DEFAULT_POLICY``."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise TrustTierPromotionFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise TrustTierPromotionFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise TrustTierPromotionFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise TrustTierPromotionFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
    for fk in POLICY_FLOOR_FLAG_KEYS:
        if fk in policy:
            if policy[fk] is None:
                raise TrustTierPromotionFailure("null_policy_field", f"policy.{fk} cannot be null")
            bv = _require_strict_bool(policy[fk], f"policy.{fk}")
            if bv is not False:
                raise TrustTierPromotionFailure("policy_floor_violation", f"policy.{fk} cannot be weakened to true")
            out[fk] = False
    bounds_spec = (
        ("max_datasets", MAX_DATASETS_FLOOR, MAX_DATASETS_CEILING),
        ("max_records", MAX_RECORDS_FLOOR, MAX_RECORDS_CEILING),
        ("max_rows_per_record", MAX_ROWS_PER_RECORD_FLOOR, MAX_ROWS_PER_RECORD_CEILING),
        ("max_chain_depth", MAX_CHAIN_DEPTH_FLOOR, MAX_CHAIN_DEPTH_CEILING),
        ("max_record_age_seconds", MAX_RECORD_AGE_FLOOR, MAX_RECORD_AGE_CEILING),
    )
    for key, lo, hi in bounds_spec:
        if key in policy:
            if policy[key] is None:
                raise TrustTierPromotionFailure("null_policy_field", f"policy.{key} cannot be null")
            out[key] = _require_strict_int(policy[key], f"policy.{key}", lo=lo, hi=hi)
    return out


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def _record_seal_body(rec: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in rec.items() if k != "record_seal"}


def compute_record_seal(rec: Mapping[str, Any]) -> str:
    return RECORD_SEAL_PREFIX + _sha256_hex(canonical_json(_record_seal_body(rec)))


def _eval_seal_body(rep: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in rep.items() if k != "evaluation_seal"}


def compute_evaluation_seal(rep: Mapping[str, Any]) -> str:
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(_eval_seal_body(rep)))


def _norm_grain_keys(val: Any, field: str) -> list[str] | None:
    if val is None:
        return None
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise TrustTierPromotionFailure("type_error", f"{field} must be a sequence or null")
    if len(val) > 64:
        raise TrustTierPromotionFailure("out_of_bounds", f"{field} exceeds 64 keys")
    out: list[str] = []
    seen: set[str] = set()
    for i, item in enumerate(val):
        ck = _check_clean_id(item, f"{field}[{i}]")
        if ck in seen:
            raise TrustTierPromotionFailure("duplicate_grain_key", f"Duplicate grain key {ck!r} in {field}")
        seen.add(ck)
        out.append(ck)
    return sorted(out)


def _norm_metric_defs(val: Any, field: str) -> list[dict[str, str]] | None:
    if val is None:
        return None
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise TrustTierPromotionFailure("type_error", f"{field} must be a sequence or null")
    if len(val) > 128:
        raise TrustTierPromotionFailure("out_of_bounds", f"{field} exceeds 128 definitions")
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for i, item in enumerate(val):
        if not isinstance(item, Mapping):
            raise TrustTierPromotionFailure("type_error", f"{field}[{i}] must be a mapping")
        unk = sorted(set(item.keys()) - ALLOWED_METRIC_DEF_KEYS)
        if unk:
            raise TrustTierPromotionFailure("unknown_key", f"Unknown key(s) in {field}[{i}]: {unk}")
        miss = sorted(ALLOWED_METRIC_DEF_KEYS - set(item.keys()))
        if miss:
            raise TrustTierPromotionFailure("missing_field", f"Missing key(s) in {field}[{i}]: {miss}")
        mid = _check_clean_id(item["metric_id"], f"{field}[{i}].metric_id")
        mdig = _check_opt_sha256(item["definition_digest"], f"{field}[{i}].definition_digest")
        if mdig is None:
            raise TrustTierPromotionFailure("invalid_digest", f"{field}[{i}].definition_digest cannot be null")
        if mid in seen:
            raise TrustTierPromotionFailure("duplicate_metric_id", f"Duplicate metric_id {mid!r} in {field}")
        seen.add(mid)
        out.append({"metric_id": mid, "definition_digest": mdig})
    out.sort(key=lambda m: m["metric_id"])
    return out


def _is_noop_dedupe_rule(rule: str) -> bool:
    norm = _norm_key(rule)
    if norm in _NOOP_DEDUPE_TOKENS:
        return True
    if any(norm.startswith(p) for p in ("skip", "none", "disable", "bypass", "nodedup")):
        return True
    words = re.findall(r"[a-z0-9]+", rule.lower())
    return any(w in _NOOP_DEDUPE_WORD_TOKENS for w in words)


def _find_identifier_kinds(text: str) -> list[str]:
    hits: list[str] = []
    for kind, rx in _TTP_IDENTIFIER_PATTERNS:
        if rx.search(text):
            hits.append(kind)
    return sorted(set(hits))


def _canonicalize_tier_alias(raw: str) -> str:
    norm = _norm_key(raw)
    if norm in TIER_ALIASES:
        return TIER_ALIASES[norm]
    cur = norm
    changed = True
    while changed and cur:
        changed = False
        for suf in _TIER_NOISE_SUFFIXES:
            if cur.endswith(suf) and len(cur) > len(suf):
                cur = cur[: -len(suf)]
                changed = True
                if cur in TIER_ALIASES:
                    return TIER_ALIASES[cur]
                break
        if changed:
            continue
        for pre in _TIER_NOISE_PREFIXES:
            if cur.startswith(pre) and len(cur) > len(pre):
                cur = cur[len(pre) :]
                changed = True
                if cur in TIER_ALIASES:
                    return TIER_ALIASES[cur]
                break
    return "unknown"


def _normalize_tier_value(val: Any, field: str) -> tuple[str | None, str]:
    """Return ``(raw_str_or_none, canonical_tier_or_unknown)`` without ever promoting unknown."""
    if val is None:
        return None, "unknown"
    if not isinstance(val, str):
        raise TrustTierPromotionFailure("type_error", f"{field} must be str or null")
    if not val.strip() or len(val) > 64 or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise TrustTierPromotionFailure("invalid_tier", f"{field} invalid tier text: {val!r}")
    raw = val.strip()
    return raw, _canonicalize_tier_alias(raw)


def build_tier_record(
    *,
    record_id: str,
    dataset_id: str,
    declared_tier: str | None,
    source_digest: str | None,
    batch_id: str | None,
    transform_id: str | None,
    transform_version: str | None,
    recorded_at_utc: str | None,
    parent_record_seal: str | None,
    rows_in: int | None,
    rows_out: int | None,
    rows_quarantined: int | None,
    rows_deduped: int | None,
    source_file: str | None = None,
    ingested_at_utc: str | None = None,
    primitives_as_strings: bool | None = None,
    schema_typed: bool | None = None,
    schema_digest: str | None = None,
    dedupe_rule: str | None = None,
    quarantine_accounted: bool | None = None,
    unique_key_count: int | None = None,
    grain_keys: Sequence[str] | None = None,
    metric_definitions: Sequence[Mapping[str, Any]] | None = None,
    quarantine_dropped: bool = False,
    consumption_denominator_includes_quarantined: bool = False,
    claimed_tier: str | None = None,
    declared_label: str | None = None,
    declared_rows_total: int | None = None,
) -> dict[str, Any]:
    """Construct and seal a strict offline tier-promotion record (unkeyed tamper-evidence)."""
    raw_decl, _ = _normalize_tier_value(declared_tier, "record.declared_tier")
    raw_claim, _ = _normalize_tier_value(claimed_tier, "record.claimed_tier")
    if recorded_at_utc is not None:
        parse_iso_utc(recorded_at_utc, "record.recorded_at_utc")
    if ingested_at_utc is not None:
        parse_iso_utc(ingested_at_utc, "record.ingested_at_utc")
    rec: dict[str, Any] = {
        "schema": RECORD_SCHEMA,
        "record_id": _check_clean_id(record_id, "record.record_id"),
        "dataset_id": _check_clean_id(dataset_id, "record.dataset_id"),
        "declared_tier": raw_decl,
        "source_digest": _check_opt_sha256(source_digest, "record.source_digest"),
        "batch_id": _check_opt_clean_id(batch_id, "record.batch_id"),
        "transform_id": _check_opt_clean_id(transform_id, "record.transform_id"),
        "transform_version": _check_opt_clean_id(transform_version, "record.transform_version"),
        "recorded_at_utc": recorded_at_utc,
        "parent_record_seal": _check_opt_parent_seal(parent_record_seal, "record.parent_record_seal"),
        "rows_in": _require_strict_int(rows_in, "record.rows_in", lo=0, hi=MAX_ROW_CEILING) if rows_in is not None else None,
        "rows_out": _require_strict_int(rows_out, "record.rows_out", lo=0, hi=MAX_ROW_CEILING) if rows_out is not None else None,
        "rows_quarantined": (
            _require_strict_int(rows_quarantined, "record.rows_quarantined", lo=0, hi=MAX_ROW_CEILING)
            if rows_quarantined is not None
            else None
        ),
        "rows_deduped": (
            _require_strict_int(rows_deduped, "record.rows_deduped", lo=0, hi=MAX_ROW_CEILING)
            if rows_deduped is not None
            else None
        ),
        "source_file": _check_opt_text(source_file, "record.source_file", max_len=256),
        "ingested_at_utc": ingested_at_utc,
        "primitives_as_strings": (
            _require_strict_bool(primitives_as_strings, "record.primitives_as_strings")
            if primitives_as_strings is not None
            else None
        ),
        "schema_typed": _require_strict_bool(schema_typed, "record.schema_typed") if schema_typed is not None else None,
        "schema_digest": _check_opt_sha256(schema_digest, "record.schema_digest"),
        "dedupe_rule": _check_opt_text(dedupe_rule, "record.dedupe_rule", max_len=128),
        "quarantine_accounted": (
            _require_strict_bool(quarantine_accounted, "record.quarantine_accounted")
            if quarantine_accounted is not None
            else None
        ),
        "unique_key_count": (
            _require_strict_int(unique_key_count, "record.unique_key_count", lo=0, hi=MAX_ROW_CEILING)
            if unique_key_count is not None
            else None
        ),
        "grain_keys": _norm_grain_keys(grain_keys, "record.grain_keys"),
        "metric_definitions": _norm_metric_defs(metric_definitions, "record.metric_definitions"),
        "quarantine_dropped": _require_strict_bool(quarantine_dropped, "record.quarantine_dropped"),
        "consumption_denominator_includes_quarantined": _require_strict_bool(
            consumption_denominator_includes_quarantined,
            "record.consumption_denominator_includes_quarantined",
        ),
        "claimed_tier": raw_claim,
        "declared_label": _check_opt_text(declared_label, "record.declared_label", max_len=128),
        "declared_rows_total": (
            _require_strict_int(declared_rows_total, "record.declared_rows_total", lo=0, hi=MAX_ROW_CEILING)
            if declared_rows_total is not None
            else None
        ),
    }
    rec["record_seal"] = compute_record_seal(rec)
    return rec


def _normalize_record(raw: Any, idx: int) -> tuple[dict[str, Any], bool, str, str]:
    """Validate record schema/types/seal; return ``(norm_obj, sealed_ok, decl_canon, claim_canon)``."""
    prefix = f"records[{idx}]"
    if not isinstance(raw, Mapping):
        raise TrustTierPromotionFailure("type_error", f"{prefix} must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_RECORD_INPUT_KEYS)
    if unknown:
        raise TrustTierPromotionFailure("unknown_key", f"Unknown key(s) in {prefix}: {unknown}")
    missing = sorted(REQUIRED_RECORD_KEYS - set(raw.keys()))
    if missing:
        raise TrustTierPromotionFailure("missing_field", f"Missing key(s) in {prefix}: {missing}")
    if raw["schema"] != RECORD_SCHEMA:
        raise TrustTierPromotionFailure("invalid_schema", f"{prefix}.schema must be {RECORD_SCHEMA!r}")

    raw_decl, decl_canon = _normalize_tier_value(raw["declared_tier"], f"{prefix}.declared_tier")
    raw_claim, claim_canon = _normalize_tier_value(raw.get("claimed_tier"), f"{prefix}.claimed_tier")

    rec_ts = raw["recorded_at_utc"]
    if rec_ts is not None:
        parse_iso_utc(rec_ts, f"{prefix}.recorded_at_utc")
    ing_ts = raw.get("ingested_at_utc")
    if ing_ts is not None:
        parse_iso_utc(ing_ts, f"{prefix}.ingested_at_utc")

    norm: dict[str, Any] = {
        "schema": RECORD_SCHEMA,
        "record_id": _check_clean_id(raw["record_id"], f"{prefix}.record_id"),
        "dataset_id": _check_clean_id(raw["dataset_id"], f"{prefix}.dataset_id"),
        "declared_tier": raw_decl,
        "source_digest": _check_opt_sha256(raw["source_digest"], f"{prefix}.source_digest"),
        "batch_id": _check_opt_clean_id(raw["batch_id"], f"{prefix}.batch_id"),
        "transform_id": _check_opt_clean_id(raw["transform_id"], f"{prefix}.transform_id"),
        "transform_version": _check_opt_clean_id(raw["transform_version"], f"{prefix}.transform_version"),
        "recorded_at_utc": rec_ts,
        "parent_record_seal": _check_opt_parent_seal(raw["parent_record_seal"], f"{prefix}.parent_record_seal"),
        "rows_in": (
            _require_strict_int(raw["rows_in"], f"{prefix}.rows_in", lo=0, hi=MAX_ROW_CEILING)
            if raw["rows_in"] is not None
            else None
        ),
        "rows_out": (
            _require_strict_int(raw["rows_out"], f"{prefix}.rows_out", lo=0, hi=MAX_ROW_CEILING)
            if raw["rows_out"] is not None
            else None
        ),
        "rows_quarantined": (
            _require_strict_int(raw["rows_quarantined"], f"{prefix}.rows_quarantined", lo=0, hi=MAX_ROW_CEILING)
            if raw["rows_quarantined"] is not None
            else None
        ),
        "rows_deduped": (
            _require_strict_int(raw["rows_deduped"], f"{prefix}.rows_deduped", lo=0, hi=MAX_ROW_CEILING)
            if raw["rows_deduped"] is not None
            else None
        ),
        "source_file": _check_opt_text(raw.get("source_file"), f"{prefix}.source_file", max_len=256),
        "ingested_at_utc": ing_ts,
        "primitives_as_strings": (
            _require_strict_bool(raw["primitives_as_strings"], f"{prefix}.primitives_as_strings")
            if raw.get("primitives_as_strings") is not None
            else None
        ),
        "schema_typed": (
            _require_strict_bool(raw["schema_typed"], f"{prefix}.schema_typed")
            if raw.get("schema_typed") is not None
            else None
        ),
        "schema_digest": _check_opt_sha256(raw.get("schema_digest"), f"{prefix}.schema_digest"),
        "dedupe_rule": _check_opt_text(raw.get("dedupe_rule"), f"{prefix}.dedupe_rule", max_len=128),
        "quarantine_accounted": (
            _require_strict_bool(raw["quarantine_accounted"], f"{prefix}.quarantine_accounted")
            if raw.get("quarantine_accounted") is not None
            else None
        ),
        "unique_key_count": (
            _require_strict_int(raw["unique_key_count"], f"{prefix}.unique_key_count", lo=0, hi=MAX_ROW_CEILING)
            if raw.get("unique_key_count") is not None
            else None
        ),
        "grain_keys": _norm_grain_keys(raw.get("grain_keys"), f"{prefix}.grain_keys"),
        "metric_definitions": _norm_metric_defs(raw.get("metric_definitions"), f"{prefix}.metric_definitions"),
        "quarantine_dropped": (
            _require_strict_bool(raw["quarantine_dropped"], f"{prefix}.quarantine_dropped")
            if "quarantine_dropped" in raw
            else False
        ),
        "consumption_denominator_includes_quarantined": (
            _require_strict_bool(
                raw["consumption_denominator_includes_quarantined"],
                f"{prefix}.consumption_denominator_includes_quarantined",
            )
            if "consumption_denominator_includes_quarantined" in raw
            else False
        ),
        "claimed_tier": raw_claim,
        "declared_label": _check_opt_text(raw.get("declared_label"), f"{prefix}.declared_label", max_len=128),
        "declared_rows_total": (
            _require_strict_int(raw["declared_rows_total"], f"{prefix}.declared_rows_total", lo=0, hi=MAX_ROW_CEILING)
            if raw.get("declared_rows_total") is not None
            else None
        ),
    }

    supplied_seal = raw["record_seal"]
    if supplied_seal is None:
        norm["record_seal"] = None
        return norm, False, decl_canon, claim_canon
    if not isinstance(supplied_seal, str) or not _RECORD_SEAL_RX.match(supplied_seal):
        raise TrustTierPromotionFailure("invalid_record_seal", f"{prefix}.record_seal must match ttprc:<64 hex>")
    expected_seal = compute_record_seal(norm)
    if supplied_seal != expected_seal:
        raise TrustTierPromotionFailure("forged_record_seal", f"{prefix}.record_seal mismatch against canonical body")
    norm["record_seal"] = supplied_seal
    return norm, True, decl_canon, claim_canon


def _record_payload_key(rec: Mapping[str, Any]) -> str:
    return canonical_json(dict(rec))


def _normalize_current_digests(current_source_digests: Mapping[str, Any] | None) -> dict[str, str | None]:
    if current_source_digests is None:
        return {}
    if not isinstance(current_source_digests, Mapping):
        raise TrustTierPromotionFailure("type_error", "current_source_digests must be a mapping or null")
    out: dict[str, str | None] = {}
    for k, v in sorted(current_source_digests.items()):
        ck = _check_clean_id(k, "current_source_digests.key")
        out[ck] = _check_opt_sha256(v, f"current_source_digests[{ck!r}]")
    return out


def evaluate_trust_tier_promotion(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    records: Sequence[Mapping[str, Any]] | None = None,
    current_source_digests: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_total_datasets: int | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate trust-tier promotion contracts (raw -> validated -> consumption) over offline records."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_node = _check_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _check_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _check_opt_text(declared_scope, "declared_scope", max_len=128)
    decl_total = (
        _require_strict_int(declared_total_datasets, "declared_total_datasets", lo=0, hi=MAX_DATASETS_CEILING)
        if declared_total_datasets is not None
        else None
    )
    cur_digests = _normalize_current_digests(current_source_digests)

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
            raise TrustTierPromotionFailure("unsupported_surface", f"Surface {s_clean!r} is de-scoped (offline records only)")
        if s_clean not in VALID_SURFACES:
            raise TrustTierPromotionFailure("unsupported_surface", f"Unknown surface {s_clean!r}")
        eff_surf = s_clean

    as_of_dt: datetime | None = None
    if as_of_utc is None:
        reasons.append("missing_as_of_utc")
    else:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise TrustTierPromotionFailure("future_timestamp", "as_of_utc exceeds current UTC time beyond allowed skew")

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_node is None:
        reasons.append("missing_node_id")

    unsealed_record_count = 0
    duplicate_record_count = 0
    tier_skip_count = 0
    unreconciled_count = 0
    quarantine_dropped_count = 0
    duplicate_inflation_count = 0
    stale_upstream_count = 0
    missing_gate_count = 0
    supplied_count_mismatch_count = 0
    is_stale = False

    norm_records: list[tuple[dict[str, Any], bool, str, str]] = []
    seen_ids: dict[str, str] = {}
    seal_to_idx: dict[str, int] = {}
    all_datasets: set[str] = set()

    if records is None:
        reasons.append("missing_records")
    else:
        if isinstance(records, (str, bytes)) or not isinstance(records, Sequence):
            raise TrustTierPromotionFailure("type_error", "records must be a sequence")
        if len(records) > eff_policy["max_records"]:
            raise TrustTierPromotionFailure("out_of_bounds", f"records exceeds max_records={eff_policy['max_records']}")
        for idx, raw_r in enumerate(records):
            r_obj, r_sealed, decl_canon, claim_canon = _normalize_record(raw_r, idx)
            rid = r_obj["record_id"]
            pk = _record_payload_key(r_obj)
            if rid in seen_ids:
                if seen_ids[rid] != pk:
                    raise TrustTierPromotionFailure("conflicting_duplicate_record", f"Conflicting duplicate record_id {rid!r}")
                duplicate_record_count += 1
                reasons.append("duplicate_record")
                continue
            seen_ids[rid] = pk
            for cf in ("rows_in", "rows_out", "rows_quarantined", "rows_deduped"):
                if r_obj[cf] is not None and r_obj[cf] > eff_policy["max_rows_per_record"]:
                    raise TrustTierPromotionFailure(
                        "out_of_bounds", f"record {rid!r} {cf}={r_obj[cf]} exceeds max_rows_per_record"
                    )
            if r_obj["recorded_at_utc"] is not None and as_of_dt is not None:
                rec_dt = parse_iso_utc(r_obj["recorded_at_utc"], f"record.{rid}.recorded_at_utc")
                if (rec_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                    raise TrustTierPromotionFailure("future_timestamp", f"record {rid!r} recorded_at_utc exceeds as_of_utc")
            if r_obj["ingested_at_utc"] is not None and as_of_dt is not None:
                ing_dt = parse_iso_utc(r_obj["ingested_at_utc"], f"record.{rid}.ingested_at_utc")
                if (ing_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                    raise TrustTierPromotionFailure("future_timestamp", f"record {rid!r} ingested_at_utc exceeds as_of_utc")
            if not r_sealed:
                unsealed_record_count += 1
                reasons.append("unsealed_record")
            if r_obj["record_seal"] is not None:
                if r_obj["record_seal"] in seal_to_idx:
                    duplicate_record_count += 1
                    reasons.append("duplicate_record")
                    continue
                seal_to_idx[r_obj["record_seal"]] = len(norm_records)
            all_datasets.add(r_obj["dataset_id"])
            norm_records.append((r_obj, r_sealed, decl_canon, claim_canon))

    if len(all_datasets) > eff_policy["max_datasets"]:
        raise TrustTierPromotionFailure("out_of_bounds", f"distinct datasets exceed max_datasets={eff_policy['max_datasets']}")

    # Evaluate records in deterministic topological order (parent before child).
    # Cycle detection prevents infinite recursion and refuses cyclic lineage.
    rec_audit_by_idx: dict[int, dict[str, Any]] = {}
    visiting: set[int] = set()
    # Deterministic index ordering by (dataset_id, record_id)
    ordered_indices = sorted(range(len(norm_records)), key=lambda i: (norm_records[i][0]["dataset_id"], norm_records[i][0]["record_id"]))

    def _eval_record(i: int, depth: int) -> dict[str, Any]:
        nonlocal tier_skip_count, unreconciled_count, quarantine_dropped_count
        nonlocal duplicate_inflation_count, stale_upstream_count, missing_gate_count
        nonlocal supplied_count_mismatch_count, is_stale

        if i in rec_audit_by_idx:
            return rec_audit_by_idx[i]

        r_obj, r_sealed, decl_canon, claim_canon = norm_records[i]
        rid = r_obj["record_id"]
        dsid = r_obj["dataset_id"]
        r_flags: list[str] = []
        r_refusals: list[str] = []
        r_missing_gates: list[str] = []
        r_stale = False
        parent_audit: dict[str, Any] | None = None
        parent_obj: dict[str, Any] | None = None
        lineage_quarantined_total = r_obj["rows_quarantined"] if r_obj["rows_quarantined"] is not None else 0

        if i in visiting:
            r_refusals.append("lineage_cycle_refused")
            refusals.append("lineage_cycle_refused")
            audit_cyc = {
                "record_id": rid,
                "dataset_id": dsid,
                "record_seal": r_obj["record_seal"],
                "parent_record_seal": r_obj["parent_record_seal"],
                "declared_tier": r_obj["declared_tier"],
                "claimed_tier": r_obj["claimed_tier"],
                "derived_tier": "unknown",
                "source_digest": r_obj["source_digest"],
                "batch_id": r_obj["batch_id"],
                "transform_id": r_obj["transform_id"],
                "transform_version": r_obj["transform_version"],
                "rows_in": r_obj["rows_in"] if r_obj["rows_in"] is not None else 0,
                "rows_out": r_obj["rows_out"] if r_obj["rows_out"] is not None else 0,
                "rows_quarantined": r_obj["rows_quarantined"] if r_obj["rows_quarantined"] is not None else 0,
                "rows_deduped": r_obj["rows_deduped"] if r_obj["rows_deduped"] is not None else 0,
                "lineage_quarantined_total": lineage_quarantined_total,
                "counts_reconciled": False,
                "sealed": r_sealed,
                "is_stale": False,
                "missing_gates": [],
                "refusals": ["lineage_cycle_refused"],
                "flags": ["lineage_cycle"],
                "absence_claimable": False,
            }
            rec_audit_by_idx[i] = audit_cyc
            return audit_cyc

        if depth > eff_policy["max_chain_depth"]:
            raise TrustTierPromotionFailure("out_of_bounds", f"lineage chain depth exceeds max_chain_depth={eff_policy['max_chain_depth']}")

        visiting.add(i)
        p_seal = r_obj["parent_record_seal"]
        if p_seal is not None:
            p_idx = seal_to_idx.get(p_seal)
            if p_idx is None:
                r_refusals.append("parent_record_missing_refused")
                refusals.append("parent_record_missing_refused")
                r_flags.append("parent_record_missing")
            elif p_idx == i:
                r_refusals.append("lineage_cycle_refused")
                refusals.append("lineage_cycle_refused")
                r_flags.append("self_parent_cycle")
            else:
                parent_obj = norm_records[p_idx][0]
                if parent_obj["dataset_id"] != dsid:
                    r_refusals.append("cross_dataset_parent_refused")
                    refusals.append("cross_dataset_parent_refused")
                    r_flags.append("cross_dataset_parent")
                else:
                    parent_audit = _eval_record(p_idx, depth + 1)
                    lineage_quarantined_total += parent_audit["lineage_quarantined_total"]
        visiting.discard(i)

        # Common lineage fields.
        if not r_sealed:
            r_flags.append("unsealed_record")
        if r_obj["source_digest"] is None:
            r_missing_gates.append("source_digest")
        if r_obj["batch_id"] is None:
            r_missing_gates.append("batch_id")
        if r_obj["transform_id"] is None:
            r_missing_gates.append("transform_id")
        if r_obj["transform_version"] is None:
            r_missing_gates.append("transform_version")
            if decl_canon in ("validated", "consumption") or claim_canon in ("validated", "consumption"):
                r_refusals.append("missing_transform_version_refused")
                refusals.append("missing_transform_version_refused")

        # Staleness: age check + current_source_digests check + parent propagation.
        if r_obj["recorded_at_utc"] is None:
            r_missing_gates.append("recorded_at_utc")
            r_stale = True
            is_stale = True
            r_flags.append("missing_recorded_timestamp")
            reasons.append("missing_record_timestamp")
        elif as_of_dt is not None:
            rec_dt = parse_iso_utc(r_obj["recorded_at_utc"], f"record.{rid}.recorded_at_utc")
            if (as_of_dt - rec_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                r_stale = True
                is_stale = True
                r_flags.append("record_age_stale")
                reasons.append("stale_record")

        if dsid in cur_digests:
            cur_d = cur_digests[dsid]
            if cur_d is None:
                r_missing_gates.append("current_source_digest")
                r_flags.append("current_source_digest_unknown")
            elif r_obj["source_digest"] is not None and cur_d != r_obj["source_digest"]:
                r_stale = True
                is_stale = True
                stale_upstream_count += 1
                r_flags.append("upstream_source_digest_changed")
                reasons.append("upstream_source_digest_changed")
                reasons.append("repromotion_required")

        if parent_audit is not None:
            if parent_obj is not None and parent_obj["source_digest"] != r_obj["source_digest"]:
                r_stale = True
                is_stale = True
                stale_upstream_count += 1
                r_flags.append("parent_source_digest_changed")
                reasons.append("upstream_source_digest_changed")
                reasons.append("repromotion_required")
            if (
                parent_obj is not None
                and parent_obj["batch_id"] is not None
                and r_obj["batch_id"] is not None
                and parent_obj["batch_id"] != r_obj["batch_id"]
            ):
                r_refusals.append("lineage_batch_mismatch_refused")
                refusals.append("lineage_batch_mismatch_refused")
                r_flags.append("parent_batch_id_mismatch")
                contradictions.append(
                    f"lineage_batch_mismatch:{dsid}:{rid}:{r_obj['batch_id']}!={parent_obj['batch_id']}"
                )
            if (
                parent_obj is not None
                and parent_obj["recorded_at_utc"] is not None
                and r_obj["recorded_at_utc"] is not None
            ):
                p_rec_dt = parse_iso_utc(parent_obj["recorded_at_utc"], f"record.{parent_obj['record_id']}.recorded_at_utc")
                c_rec_dt = parse_iso_utc(r_obj["recorded_at_utc"], f"record.{rid}.recorded_at_utc")
                if c_rec_dt < p_rec_dt:
                    r_refusals.append("lineage_timestamp_order_refused")
                    refusals.append("lineage_timestamp_order_refused")
                    r_flags.append("child_precedes_parent")
                    contradictions.append(
                        f"child_recorded_before_parent:{dsid}:{rid}:{r_obj['recorded_at_utc']}<{parent_obj['recorded_at_utc']}"
                    )
            if parent_audit["is_stale"] or parent_audit["derived_tier"] == "stale":
                r_stale = True
                is_stale = True
                stale_upstream_count += 1
                r_flags.append("upstream_tier_stale")
                reasons.append("stale_upstream_tier")
                reasons.append("repromotion_required")

        # Ingested-before-recorded ordering on any record that supplies both timestamps.
        if r_obj["ingested_at_utc"] is not None and r_obj["recorded_at_utc"] is not None:
            ing_dt_ord = parse_iso_utc(r_obj["ingested_at_utc"], f"record.{rid}.ingested_at_utc")
            rec_dt_ord = parse_iso_utc(r_obj["recorded_at_utc"], f"record.{rid}.recorded_at_utc")
            if rec_dt_ord < ing_dt_ord:
                r_refusals.append("lineage_timestamp_order_refused")
                refusals.append("lineage_timestamp_order_refused")
                r_flags.append("recorded_precedes_ingested")
                contradictions.append(
                    f"recorded_before_ingested:{dsid}:{rid}:{r_obj['recorded_at_utc']}<{r_obj['ingested_at_utc']}"
                )

        # Identifier shapes in source_file are refused without leaking the raw value.
        if r_obj["source_file"] is not None and _find_identifier_kinds(r_obj["source_file"]):
            r_refusals.append("identifier_leak_refused")
            refusals.append("identifier_leak_refused")
            r_flags.append("identifier_in_source_file")

        # Row counts & denominator reconciliation.
        c_in = r_obj["rows_in"]
        c_out = r_obj["rows_out"]
        c_q = r_obj["rows_quarantined"]
        c_d = r_obj["rows_deduped"]
        counts_present = c_in is not None and c_out is not None and c_q is not None and c_d is not None
        counts_reconciled = False
        if not counts_present:
            r_missing_gates.append("row_counts")
            r_flags.append("missing_row_counts")
        else:
            assert c_in is not None and c_out is not None and c_q is not None and c_d is not None
            if c_in == c_out + c_q + c_d:
                counts_reconciled = True
            else:
                unreconciled_count += 1
                r_refusals.append("denominator_reconciliation_refused")
                refusals.append("denominator_reconciliation_refused")
                r_flags.append("row_counts_unreconciled")
                contradictions.append(
                    f"row_counts_unreconciled:{dsid}:{rid}:{c_in}!={c_out}+{c_q}+{c_d}"
                )
            if c_in == 0:
                r_missing_gates.append("non_empty_rows")
                r_flags.append("empty_row_count")

        if r_obj["declared_rows_total"] is not None and c_in is not None and r_obj["declared_rows_total"] != c_in:
            supplied_count_mismatch_count += 1
            r_refusals.append("supplied_count_disagrees_with_rows")
            refusals.append("supplied_count_disagrees_with_rows")
            r_flags.append("supplied_count_mismatch")
            contradictions.append(f"supplied_rows_mismatch:{dsid}:{rid}:{r_obj['declared_rows_total']}!={c_in}")

        if r_obj["quarantine_dropped"] or r_obj["consumption_denominator_includes_quarantined"]:
            quarantine_dropped_count += 1
            r_refusals.append("quarantine_dropped_refused")
            refusals.append("quarantine_dropped_refused")
            r_flags.append("quarantine_dropped_from_denominator")
            contradictions.append(f"quarantine_dropped:{dsid}:{rid}")

        # Shape-derived promotion gate evaluation.
        if p_seal is None:
            # Root record -> can ONLY derive "raw" (never skip to validated/consumption!).
            if r_obj["source_file"] is None:
                r_missing_gates.append("source_file")
            if r_obj["ingested_at_utc"] is None:
                r_missing_gates.append("ingested_at_utc")
            if r_obj["primitives_as_strings"] is not True:
                r_missing_gates.append("primitives_as_strings")
            if decl_canon in ("validated", "consumption") or claim_canon in ("validated", "consumption"):
                tier_skip_count += 1
                r_refusals.append("tier_skip_refused")
                refusals.append("tier_skip_refused")
                r_flags.append("tier_skip_from_root")
                contradictions.append(f"tier_skip_on_raw_lineage:{dsid}:{rid}:claimed={claim_canon if claim_canon != 'unknown' else decl_canon}")
            if r_refusals:
                derived_tier = "unknown"
            elif r_stale and (r_flags and any(f in r_flags for f in ("upstream_source_digest_changed", "parent_source_digest_changed", "upstream_tier_stale", "record_age_stale"))):
                derived_tier = "stale"
            elif not r_missing_gates and counts_reconciled and r_sealed:
                derived_tier = "raw"
            else:
                derived_tier = "unknown"
        elif parent_audit is None:
            # Missing / cross-dataset / cyclic parent -> cannot promote!
            derived_tier = "unknown"
            if decl_canon == "consumption" or claim_canon == "consumption":
                tier_skip_count += 1
                r_refusals.append("tier_skip_refused")
                refusals.append("tier_skip_refused")
                r_flags.append("missing_parent_for_consumption")
        else:
            p_tier = parent_audit["derived_tier"]
            # No silent row drop or inflation between parent and child.
            if counts_present and c_in is not None and c_in != parent_audit["rows_out"]:
                if c_in < parent_audit["rows_out"] and parent_audit["rows_quarantined"] >= 0:
                    quarantine_dropped_count += 1
                    r_refusals.append("quarantine_dropped_refused")
                    refusals.append("quarantine_dropped_refused")
                    r_flags.append("upstream_rows_dropped")
                else:
                    unreconciled_count += 1
                    r_refusals.append("denominator_reconciliation_refused")
                    refusals.append("denominator_reconciliation_refused")
                    r_flags.append("parent_rows_out_mismatch")
                contradictions.append(f"parent_rows_mismatch:{dsid}:{rid}:{c_in}!={parent_audit['rows_out']}")
            if counts_present and c_out is not None and c_out > parent_audit["rows_out"]:
                duplicate_inflation_count += 1
                r_refusals.append("duplicate_inflation_refused")
                refusals.append("duplicate_inflation_refused")
                r_flags.append("rows_out_exceeds_parent")
                contradictions.append(f"duplicate_inflation:{dsid}:{rid}:{c_out}>{parent_audit['rows_out']}")

            if p_tier == "raw":
                # Child of raw -> can ONLY derive "validated"!
                if r_obj["schema_typed"] is not True:
                    r_missing_gates.append("schema_typed")
                if r_obj["schema_digest"] is None:
                    r_missing_gates.append("schema_digest")
                if r_obj["dedupe_rule"] is None:
                    r_missing_gates.append("dedupe_rule")
                elif _is_noop_dedupe_rule(r_obj["dedupe_rule"]):
                    r_missing_gates.append("dedupe_rule")
                    r_flags.append("noop_dedupe_rule")
                    contradictions.append(f"noop_dedupe_rule:{dsid}:{rid}")
                if r_obj["quarantine_accounted"] is not True:
                    r_missing_gates.append("quarantine_accounted")
                if r_obj["unique_key_count"] is None:
                    r_missing_gates.append("unique_key_count")
                    r_flags.append("missing_unique_key_count")
                elif c_out is not None and (
                    r_obj["unique_key_count"] < c_out
                    or (c_out > 0 and r_obj["unique_key_count"] <= 0)
                    or (c_out > 1 and r_obj["unique_key_count"] == 1)
                ):
                    duplicate_inflation_count += 1
                    r_refusals.append("duplicate_inflation_refused")
                    refusals.append("duplicate_inflation_refused")
                    r_flags.append("duplicate_rows_inflate_validated")
                    contradictions.append(f"duplicate_rows_inflate_validated:{dsid}:{rid}:{r_obj['unique_key_count']}<{c_out}")
                if decl_canon == "consumption" or claim_canon == "consumption":
                    tier_skip_count += 1
                    r_refusals.append("tier_skip_refused")
                    refusals.append("tier_skip_refused")
                    r_flags.append("tier_skip_consumption_from_raw")
                    contradictions.append(f"tier_skip_consumption_over_raw:{dsid}:{rid}")
                if r_refusals:
                    derived_tier = "unknown"
                elif r_stale:
                    derived_tier = "stale"
                elif not r_missing_gates and counts_reconciled and r_sealed:
                    derived_tier = "validated"
                else:
                    derived_tier = "unknown"
            elif p_tier == "validated":
                # Child of validated -> can derive "consumption"!
                if not r_obj["grain_keys"]:
                    r_missing_gates.append("grain_keys")
                    if decl_canon == "consumption" or claim_canon == "consumption":
                        r_refusals.append("missing_grain_refused")
                        refusals.append("missing_grain_refused")
                        r_flags.append("grain_undeclared")
                        contradictions.append(f"grain_undeclared_on_consumption:{dsid}:{rid}")
                if not r_obj["metric_definitions"]:
                    r_missing_gates.append("metric_definitions")
                if r_obj["unique_key_count"] is not None and c_out is not None and (
                    r_obj["unique_key_count"] < c_out
                    or (c_out > 0 and r_obj["unique_key_count"] <= 0)
                    or (c_out > 1 and r_obj["unique_key_count"] == 1)
                ):
                    duplicate_inflation_count += 1
                    r_refusals.append("duplicate_inflation_refused")
                    refusals.append("duplicate_inflation_refused")
                    r_flags.append("degenerate_unique_key_count")
                    contradictions.append(
                        f"degenerate_unique_key_count:{dsid}:{rid}:{r_obj['unique_key_count']}<{c_out}"
                    )
                if r_refusals:
                    derived_tier = "unknown"
                elif r_stale:
                    derived_tier = "stale"
                elif not r_missing_gates and counts_reconciled and r_sealed:
                    derived_tier = "consumption"
                else:
                    derived_tier = "unknown"
            elif p_tier == "stale":
                r_stale = True
                is_stale = True
                derived_tier = "stale"
                r_flags.append("parent_tier_stale")
                if decl_canon == "consumption" or claim_canon == "consumption":
                    contradictions.append(f"stale_upstream_labelled_consumption:{dsid}:{rid}")
            else:
                # Parent is unknown or already consumption -> cannot promote to consumption over unknown parent!
                derived_tier = "unknown"
                r_flags.append(f"parent_tier_{p_tier}")
                if decl_canon == "consumption" or claim_canon == "consumption":
                    tier_skip_count += 1
                    r_refusals.append("tier_skip_refused")
                    refusals.append("tier_skip_refused")
                    r_flags.append("tier_skip_over_non_validated_parent")
                    contradictions.append(f"tier_skip_over_{p_tier}_parent:{dsid}:{rid}")

        if r_missing_gates:
            missing_gate_count += len(r_missing_gates)
            reasons.append("missing_gate_evidence")

        # Label & declared/claimed tier contradiction check (shape ALWAYS governs!).
        if decl_canon != "unknown" and TIER_RANK.get(decl_canon, 0) > TIER_RANK.get(derived_tier, 0):
            contradictions.append(f"declared_tier_{decl_canon}_contradicts_derived_{derived_tier}:{dsid}:{rid}")
        if r_obj["declared_label"] is not None:
            nl = _norm_key(r_obj["declared_label"])
            if nl in FAVOURABLE_LABELS and derived_tier != "consumption":
                contradictions.append(f"record_label_{nl}_contradicts_{derived_tier}:{dsid}:{rid}")
        if r_stale and (decl_canon == "consumption" or claim_canon == "consumption"):
            contradictions.append(f"stale_record_presented_as_consumption:{dsid}:{rid}")

        audit = {
            "record_id": rid,
            "dataset_id": dsid,
            "record_seal": r_obj["record_seal"],
            "parent_record_seal": p_seal,
            "declared_tier": r_obj["declared_tier"],
            "claimed_tier": r_obj["claimed_tier"],
            "derived_tier": derived_tier,
            "source_digest": r_obj["source_digest"],
            "batch_id": r_obj["batch_id"],
            "transform_id": r_obj["transform_id"],
            "transform_version": r_obj["transform_version"],
            "rows_in": c_in if c_in is not None else 0,
            "rows_out": c_out if c_out is not None else 0,
            "rows_quarantined": c_q if c_q is not None else 0,
            "rows_deduped": c_d if c_d is not None else 0,
            "lineage_quarantined_total": lineage_quarantined_total,
            "counts_reconciled": counts_reconciled,
            "sealed": r_sealed,
            "is_stale": r_stale,
            "missing_gates": sorted(set(r_missing_gates)),
            "refusals": sorted(set(r_refusals)),
            "flags": sorted(set(r_flags)),
            "absence_claimable": False,
        }
        rec_audit_by_idx[i] = audit
        return audit

    for i in ordered_indices:
        _eval_record(i, 1)

    record_audits = [rec_audit_by_idx[i] for i in ordered_indices]

    # Summarize per dataset.
    recs_by_ds: dict[str, list[dict[str, Any]]] = {}
    for ra in record_audits:
        recs_by_ds.setdefault(ra["dataset_id"], []).append(ra)

    dataset_audits: list[dict[str, Any]] = []
    c_cons = c_val = c_raw = c_st_ds = c_unk_ds = c_blk_ds = 0
    tot_in = tot_out = tot_q = tot_d = 0

    for dsid in sorted(recs_by_ds.keys()):
        d_recs = recs_by_ds[dsid]
        # Detect branching / duplicate-tier lineage inside one dataset to prevent double-counting.
        parent_children: dict[str | None, list[dict[str, Any]]] = {}
        for ra in d_recs:
            if ra["parent_record_seal"] is not None:
                parent_children.setdefault(ra["parent_record_seal"], []).append(ra)
        has_branch = any(len(kids) > 1 for kids in parent_children.values())
        if not has_branch:
            root_recs = [ra for ra in d_recs if ra["parent_record_seal"] is None]
            if len(root_recs) > 1:
                has_branch = True
        if has_branch:
            refusals.append("duplicate_branch_refused")
            contradictions.append(f"duplicate_branch_lineage:{dsid}")
            for ra in d_recs:
                if ra["parent_record_seal"] is not None and len(parent_children.get(ra["parent_record_seal"], ())) > 1:
                    if "duplicate_branch_refused" not in ra["refusals"]:
                        ra["refusals"] = sorted(set(ra["refusals"] + ["duplicate_branch_refused"]))
                    if "branch_lineage_detected" not in ra["flags"]:
                        ra["flags"] = sorted(set(ra["flags"] + ["branch_lineage_detected"]))
                    ra["derived_tier"] = "unknown"

        has_refusal = any(bool(ra["refusals"]) for ra in d_recs) or has_branch
        has_stale = any(ra["is_stale"] or ra["derived_tier"] == "stale" for ra in d_recs)
        has_unknown = any(ra["derived_tier"] == "unknown" for ra in d_recs)
        tiers_achieved = {ra["derived_tier"] for ra in d_recs}

        if has_refusal:
            ds_status = "blocked_violation"
            highest_tier = "unknown"
            c_blk_ds += 1
        elif has_stale:
            ds_status = "stale_needs_repromotion"
            highest_tier = "stale"
            c_st_ds += 1
        elif has_unknown:
            ds_status = "unknown_incomplete"
            highest_tier = "unknown"
            c_unk_ds += 1
        elif "consumption" in tiers_achieved:
            ds_status = "consumption_verified"
            highest_tier = "consumption"
            c_cons += 1
        elif "validated" in tiers_achieved:
            ds_status = "validated_only"
            highest_tier = "validated"
            c_val += 1
        elif "raw" in tiers_achieved:
            ds_status = "raw_only"
            highest_tier = "raw"
            c_raw += 1
        else:
            ds_status = "unknown_incomplete"
            highest_tier = "unknown"
            c_unk_ds += 1

        ds_in = sum(ra["rows_in"] for ra in d_recs)
        ds_out = sum(ra["rows_out"] for ra in d_recs)
        ds_q = sum(ra["rows_quarantined"] for ra in d_recs)
        ds_d = sum(ra["rows_deduped"] for ra in d_recs)
        tot_in += ds_in
        tot_out += ds_out
        tot_q += ds_q
        tot_d += ds_d

        dataset_audits.append(
            {
                "dataset_id": dsid,
                "status": ds_status,
                "highest_derived_tier": highest_tier,
                "record_count": len(d_recs),
                "rows_in_sum": ds_in,
                "rows_out_sum": ds_out,
                "rows_quarantined_sum": ds_q,
                "rows_deduped_sum": ds_d,
                "quarantined_in_consumption_denominator": False,
                "is_stale": has_stale,
                "absence_claimable": False,
            }
        )

    # Ghost current_source_digests (digests declared for datasets not present in records).
    ghost_digests = sorted(set(cur_digests.keys()) - all_datasets)
    if ghost_digests:
        reasons.append("ghost_current_source_digest")
        caveats.append("ghost_source_digest_present")

    # Subset / declared-total denominator check (shape governs regardless of scope label).
    decl_total_zero = bool(decl_total == 0)
    whole_scope_missing_denominator = bool(_is_all_datasets_scope(eff_scope) and decl_total is None)
    subset_omits_declared = bool(decl_total is not None and decl_total > len(all_datasets))
    decl_total_less_than_present = bool(decl_total is not None and decl_total != 0 and decl_total < len(all_datasets))
    all_declared_included = (
        len(all_datasets) > 0
        and not decl_total_zero
        and not whole_scope_missing_denominator
        and not subset_omits_declared
        and not decl_total_less_than_present
    )
    if decl_total_zero:
        reasons.append("declared_total_datasets_zero")
        contradictions.append("declared_total_datasets_zero_contradicts_completeness")
    if decl_total_less_than_present:
        reasons.append("declared_total_datasets_mismatch")
        contradictions.append(f"declared_total_datasets_mismatch:{decl_total}!={len(all_datasets)}")
        refusals.append("denominator_reconciliation_refused")
    if subset_omits_declared:
        reasons.append("subset_omits_declared_datasets")
    if whole_scope_missing_denominator:
        reasons.append("whole_scope_missing_denominator")
        contradictions.append("whole_scope_missing_denominator")
    elif _is_all_datasets_scope(eff_scope) and not all_declared_included:
        contradictions.append("subset_presented_as_all_datasets")
        refusals.append("subset_as_all_datasets_refused")

    refusals_sorted = sorted(set(refusals))
    missing_core = (
        eff_rid is None
        or eff_surf is None
        or eff_node is None
        or as_of_dt is None
        or records is None
        or len(dataset_audits) == 0
    )

    if refusals_sorted:
        verdict = "blocked_tier_promotion_violation"
        claim_blocked = True
        partial = True
    elif (
        missing_core
        or decl_total_zero
        or whole_scope_missing_denominator
        or bool(ghost_digests)
        or c_blk_ds > 0
        or c_st_ds > 0
        or c_unk_ds > 0
        or unsealed_record_count > 0
        or duplicate_record_count > 0
        or missing_gate_count > 0
        or is_stale
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
    elif subset_omits_declared or c_val > 0 or c_raw > 0:
        verdict = "tier_promotion_partial_incomplete"
        claim_blocked = True
        partial = True
    else:
        _rbg_v, _rbg_fs, _rbg_lbl, _rbg_red = _rbg_guard_surface_complete(
            surface="trust_tier_promotion",
            candidate_verdict="tier_promotion_complete_verified",
            records={
                "records": records,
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
        if _rbg_v != "tier_promotion_complete_verified":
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

    if eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS and verdict != "tier_promotion_complete_verified":
        contradictions.append(f"favourable_label_{_norm_key(eff_lbl)}_contradicts_{verdict}")
    if is_stale and eff_lbl is not None and _norm_key(eff_lbl) in ("gold", "consumption", "live", "fresh", "current", "latest"):
        contradictions.append(f"stale_record_presented_{_norm_key(eff_lbl)}")

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveats_sorted = sorted(
        set(caveats + (["subset_of_declared_datasets_evaluated"] if not all_declared_included and len(all_datasets) > 0 else []))
    )

    denom = {
        "dataset_count": len(dataset_audits),
        "record_count": len(record_audits),
        "consumption_dataset_count": c_cons,
        "validated_only_dataset_count": c_val,
        "raw_only_dataset_count": c_raw,
        "stale_dataset_count": c_st_ds,
        "unknown_dataset_count": c_unk_ds,
        "blocked_dataset_count": c_blk_ds,
        "total_rows_in": tot_in,
        "total_rows_out": tot_out,
        "total_rows_quarantined": tot_q,
        "total_rows_deduped": tot_d,
        "tier_skip_count": tier_skip_count,
        "unreconciled_count": unreconciled_count,
        "quarantine_dropped_count": quarantine_dropped_count,
        "duplicate_inflation_count": duplicate_inflation_count,
        "stale_upstream_count": stale_upstream_count,
        "missing_gate_count": missing_gate_count,
        "unsealed_record_count": unsealed_record_count,
        "duplicate_record_count": duplicate_record_count,
        "supplied_count_mismatch_count": supplied_count_mismatch_count,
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
        "all_declared_datasets_included": all_declared_included,
        "fleet_wide_verified": False,
        "dataset_audits": dataset_audits,
        "record_audits": record_audits,
        "current_source_digests": cur_digests,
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
        "limitations": list(TRUST_TIER_PROMOTION_LIMITATIONS),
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
        raise TrustTierPromotionFailure("type_error", "report must be a mapping")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise TrustTierPromotionFailure("unknown_key", f"Unknown key(s) in report: {unknown}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise TrustTierPromotionFailure("missing_report_fields", f"Evaluation report missing field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise TrustTierPromotionFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "fleet_wide_verified", "live_connectors_executed"):
        if report[must_false] is not False:
            raise TrustTierPromotionFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "offline_records_only",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise TrustTierPromotionFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise TrustTierPromotionFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise TrustTierPromotionFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise TrustTierPromotionFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise TrustTierPromotionFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise TrustTierPromotionFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise TrustTierPromotionFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise TrustTierPromotionFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise TrustTierPromotionFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise TrustTierPromotionFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    for bf in ("claim_blocked", "partial", "is_stale", "all_declared_datasets_included", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise TrustTierPromotionFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise TrustTierPromotionFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES:
        raise TrustTierPromotionFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise TrustTierPromotionFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise TrustTierPromotionFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)

    da_list = report["dataset_audits"]
    ra_list = report["record_audits"]

    seen_ra_ids: set[str] = set()
    recs_by_ds: dict[str, list[Mapping[str, Any]]] = {}
    r_in = r_out = r_q = r_d = 0
    for ra in ra_list:
        if not isinstance(ra, Mapping):
            raise TrustTierPromotionFailure("type_error", "record_audit must be a mapping")
        if ra.get("absence_claimable") is not False:
            raise TrustTierPromotionFailure("invariant_violation", "record_audit.absence_claimable must be false")
        dt = ra.get("derived_tier")
        if dt not in DERIVED_TIER_VALUES:
            raise TrustTierPromotionFailure("rederivation_mismatch", f"invalid derived_tier: {dt!r}")
        if dt == "consumption" and ra.get("parent_record_seal") is None:
            raise TrustTierPromotionFailure("rederivation_mismatch", "consumption derived_tier cannot have null parent_record_seal")
        if dt == "validated" and ra.get("parent_record_seal") is None:
            raise TrustTierPromotionFailure("rederivation_mismatch", "validated derived_tier cannot have null parent_record_seal")
        rid_a = ra.get("record_id")
        dsid_a = ra.get("dataset_id")
        if not isinstance(rid_a, str) or not isinstance(dsid_a, str):
            raise TrustTierPromotionFailure("type_error", "record_audit ids must be str")
        if rid_a in seen_ra_ids:
            raise TrustTierPromotionFailure("rederivation_mismatch", f"duplicate record_audit id: {rid_a!r}")
        seen_ra_ids.add(rid_a)
        r_in += _require_strict_int(ra.get("rows_in"), "ra.rows_in", lo=0)
        r_out += _require_strict_int(ra.get("rows_out"), "ra.rows_out", lo=0)
        r_q += _require_strict_int(ra.get("rows_quarantined"), "ra.rows_quarantined", lo=0)
        r_d += _require_strict_int(ra.get("rows_deduped"), "ra.rows_deduped", lo=0)
        recs_by_ds.setdefault(dsid_a, []).append(ra)

    seen_da_ids: set[str] = set()
    c_cons = c_val = c_raw = c_st = c_unk = c_blk = 0
    for da in da_list:
        if not isinstance(da, Mapping):
            raise TrustTierPromotionFailure("type_error", "dataset_audit must be a mapping")
        if da.get("absence_claimable") is not False:
            raise TrustTierPromotionFailure("invariant_violation", "dataset_audit.absence_claimable must be false")
        if da.get("quarantined_in_consumption_denominator") is not False:
            raise TrustTierPromotionFailure("invariant_violation", "quarantined_in_consumption_denominator must be false")
        st = da.get("status")
        if st not in CHAIN_STATUSES:
            raise TrustTierPromotionFailure("rederivation_mismatch", f"invalid dataset status: {st!r}")
        dsid = da.get("dataset_id")
        if not isinstance(dsid, str) or dsid in seen_da_ids:
            raise TrustTierPromotionFailure("rederivation_mismatch", f"missing or duplicate dataset_audit id: {dsid!r}")
        seen_da_ids.add(dsid)
        d_recs = recs_by_ds.get(dsid)
        if not d_recs:
            raise TrustTierPromotionFailure("rederivation_mismatch", f"dataset_audit {dsid!r} has no matching record_audits")
        if da.get("record_count") != len(d_recs):
            raise TrustTierPromotionFailure("rederivation_mismatch", f"dataset_audit {dsid!r} record_count mismatch")
        if (
            da.get("rows_in_sum") != sum(x["rows_in"] for x in d_recs)
            or da.get("rows_out_sum") != sum(x["rows_out"] for x in d_recs)
            or da.get("rows_quarantined_sum") != sum(x["rows_quarantined"] for x in d_recs)
            or da.get("rows_deduped_sum") != sum(x["rows_deduped"] for x in d_recs)
        ):
            raise TrustTierPromotionFailure("rederivation_mismatch", f"dataset_audit {dsid!r} row sums disagree with record_audits")
        has_ref = any(bool(x.get("refusals")) for x in d_recs)
        has_st = any(bool(x.get("is_stale")) or x.get("derived_tier") == "stale" for x in d_recs)
        has_unk = any(x.get("derived_tier") == "unknown" for x in d_recs)
        tiers_set = {x.get("derived_tier") for x in d_recs}
        if has_ref:
            exp_st, exp_ht = "blocked_violation", "unknown"
        elif has_st:
            exp_st, exp_ht = "stale_needs_repromotion", "stale"
        elif has_unk:
            exp_st, exp_ht = "unknown_incomplete", "unknown"
        elif "consumption" in tiers_set:
            exp_st, exp_ht = "consumption_verified", "consumption"
        elif "validated" in tiers_set:
            exp_st, exp_ht = "validated_only", "validated"
        elif "raw" in tiers_set:
            exp_st, exp_ht = "raw_only", "raw"
        else:
            exp_st, exp_ht = "unknown_incomplete", "unknown"
        if st != exp_st or da.get("highest_derived_tier") != exp_ht or da.get("is_stale") is not has_st:
            raise TrustTierPromotionFailure("rederivation_mismatch", f"dataset_audit {dsid!r} disagrees with record_audits")
        if st == "consumption_verified":
            c_cons += 1
        elif st == "validated_only":
            c_val += 1
        elif st == "raw_only":
            c_raw += 1
        elif st == "stale_needs_repromotion":
            c_st += 1
        elif st == "unknown_incomplete":
            c_unk += 1
        else:
            c_blk += 1

    if set(recs_by_ds.keys()) != seen_da_ids:
        raise TrustTierPromotionFailure("rederivation_mismatch", "orphan record_audits without dataset_audit")

    if (
        len(da_list) != denom["dataset_count"]
        or len(ra_list) != denom["record_count"]
        or c_cons != denom["consumption_dataset_count"]
        or c_val != denom["validated_only_dataset_count"]
        or c_raw != denom["raw_only_dataset_count"]
        or c_st != denom["stale_dataset_count"]
        or c_unk != denom["unknown_dataset_count"]
        or c_blk != denom["blocked_dataset_count"]
        or r_in != denom["total_rows_in"]
        or r_out != denom["total_rows_out"]
        or r_q != denom["total_rows_quarantined"]
        or r_d != denom["total_rows_deduped"]
    ):
        raise TrustTierPromotionFailure("rederivation_mismatch", "per-item audits disagree with denominator")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise TrustTierPromotionFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    if verdict == "tier_promotion_complete_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["is_stale"] is not False
            or report["all_declared_datasets_included"] is not True
            or report["refusals"]
            or denom["dataset_count"] == 0
            or denom["consumption_dataset_count"] != denom["dataset_count"]
            or denom["validated_only_dataset_count"] > 0
            or denom["raw_only_dataset_count"] > 0
            or denom["stale_dataset_count"] > 0
            or denom["unknown_dataset_count"] > 0
            or denom["blocked_dataset_count"] > 0
            or denom["tier_skip_count"] > 0
            or denom["unreconciled_count"] > 0
            or denom["quarantine_dropped_count"] > 0
            or denom["duplicate_inflation_count"] > 0
            or denom["stale_upstream_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["duplicate_record_count"] > 0
            or denom["supplied_count_mismatch_count"] > 0
        ):
            raise TrustTierPromotionFailure("rederivation_mismatch", "tier_promotion_complete_verified invariants violated")
    elif report["claim_blocked"] is not True or report["partial"] is not True:
        raise TrustTierPromotionFailure("rederivation_mismatch", f"verdict {verdict!r} must set claim_blocked=true and partial=true")


def verify_trust_tier_promotion(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    records: Sequence[Mapping[str, Any]] | None = None,
    current_source_digests: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_total_datasets: int | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, cross-checks, replay bindings, and source re-derivation when records are supplied."""
    _verify_report_internal_consistency(report)
    if records is None:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise TrustTierPromotionFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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
    expected = evaluate_trust_tier_promotion(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        records=records,
        current_source_digests=current_source_digests if current_source_digests is not None else report["current_source_digests"],
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_total_datasets=declared_total_datasets,
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise TrustTierPromotionFailure(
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
            raise TrustTierPromotionFailure("type_error", "verify_source must be a mapping")
        v = verify_trust_tier_promotion(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_trust_tier_promotion_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"trust_tier_promotion:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "ttp_run_id", str(report["run_id"]))
    _add(subj, "ttp_surface", str(report["surface"]))
    _add(subj, "ttp_verdict", str(report["verdict"]))
    _add(subj, "ttp_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "ttp_partial", str(bool(report["partial"])).lower())
    _add(subj, "ttp_is_stale", str(bool(report["is_stale"])).lower())
    _add(subj, "ttp_live_connectors_executed", "false")
    _add(subj, "ttp_fleet_wide_verified", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"ttp_{k}", str(d[k]))
    for da in report["dataset_audits"]:
        dsubj = f"{subj}:dataset:{da['dataset_id']}"
        _add(dsubj, "ttp_dataset_status", str(da["status"]))
        _add(dsubj, "ttp_highest_derived_tier", str(da["highest_derived_tier"]))
        _add(dsubj, "ttp_rows_in_sum", str(da["rows_in_sum"]))
        _add(dsubj, "ttp_rows_out_sum", str(da["rows_out_sum"]))
        _add(dsubj, "ttp_rows_quarantined_sum", str(da["rows_quarantined_sum"]))
        _add(dsubj, "ttp_rows_deduped_sum", str(da["rows_deduped_sum"]))
        _add(dsubj, "ttp_quarantined_in_consumption_denominator", "false")
        _add(dsubj, "ttp_is_stale", str(bool(da["is_stale"])).lower())
        _add(dsubj, "ttp_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "ttp_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "ttp_contradiction", str(c))
    for cv in report["caveats"]:
        _add(subj, "ttp_caveat", str(cv))
    _add(subj, "ttp_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "ttp_export_verification", export_verification)
    _add(subj, "ttp_absence_claimable", "false")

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
        "all_declared_datasets_included": report["all_declared_datasets_included"],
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
    proj["consumption_ready_datasets"] = [
        da["dataset_id"] for da in report["dataset_audits"] if da["status"] == "consumption_verified"
    ]
    proj["stale_datasets"] = [
        da["dataset_id"] for da in report["dataset_audits"] if da["status"] == "stale_needs_repromotion"
    ]
    proj["blocked_datasets"] = [
        da["dataset_id"] for da in report["dataset_audits"] if da["status"] == "blocked_violation"
    ]
    proj["unknown_datasets"] = [
        da["dataset_id"] for da in report["dataset_audits"] if da["status"] == "unknown_incomplete"
    ]
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="model_gateway", verify_source=verify_source)
    proj["context_safe_for_consumption_answer"] = (
        report["verdict"] == "tier_promotion_complete_verified" and not report["claim_blocked"]
    )
    proj["needs_tier_caveat"] = bool(report["claim_blocked"] or report["partial"])
    proj["stale_dataset_count"] = report["denominator"]["stale_dataset_count"]
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["tier_skip_count"] = report["denominator"]["tier_skip_count"]
    proj["unreconciled_count"] = report["denominator"]["unreconciled_count"]
    proj["quarantine_dropped_count"] = report["denominator"]["quarantine_dropped_count"]
    proj["duplicate_inflation_count"] = report["denominator"]["duplicate_inflation_count"]
    proj["stale_upstream_count"] = report["denominator"]["stale_upstream_count"]
    return proj
