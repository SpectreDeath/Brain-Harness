"""Pure-stdlib metric definitions with caveats and unknown-cause nulling evaluator (Medallion #7).

Original pure-stdlib implementation inspired by the *concept* of semantic metric
layers carrying caveats, validity regimes, definition digests, and unknown-cause
nulling rules inseparably alongside metric values (e.g., ranking metrics that
do not equate to a title prior to a rule-change era, reliability percentages
nulled when unknown-cause retirements exceed a declared threshold —
``medallion-mining-2026-12-27.md`` #7; no code copied, no
Spark/Presto/Kafka/Iceberg/watsonx stack adopted, no live connectors or streams
executed; manifests parsed strictly as inert JSON data and never executed):

- **Definition & digest binding**: every metric definition binds ``metric_name``,
  ``formula_spec``, ``grain``, ``numerator_label``, ``denominator_label``,
  ``regime_id``, ``valid_from_utc``/``valid_to_utc``, and
  ``max_unknown_share_bps``; ``definition_digest`` is recomputed from canonical
  definition shape at evaluate/verify time so unbound/dummy digests are refused.
- **Caveat inseparability**: caveats are sealed records bound to exact
  ``metric_name``, ``definition_id``, ``definition_digest``, and ``regime_id``
  with allowlisted ``caveat_kind`` and substantive non-placeholder
  ``caveat_text``. Stripped, missing, placeholder (empty/``TODO``/``n/a``),
  cross-metric, or after-value caveats refuse or downgrade the metric and never
  project a value as plain fact.
- **Exact unknown-cause nulling**: integer cross-multiplication
  (``unknown_cause_count * 10_000 > eff_threshold_bps * denominator_count``)
  avoids float/NaN rounding. Threshold policy floor forbids weakening to ``0``
  (or above the ceiling). Exceeding the threshold forces ``effective_value =
  None`` with ``null_reason = "unknown_cause_share_exceeds_threshold"``;
  computing over the known subset presented whole or excluding unknowns from the
  denominator is refused.
- **Regime validity windows**: observations outside ``[valid_from_utc,
  valid_to_utc]`` read ``metric_partial_incomplete`` with ``effective_value =
  None`` and the regime caveat named — never mapped to the nearest regime.
- **Definition drift**: definitions sharing ``metric_name`` with distinct
  ``definition_digest`` values stay distinct metrics; aggregates attempting to
  merge across digests or regimes are refused.
- **Completeness-shape & evidence probes**: whole-scope labels with absent,
  null, or zero denominators read ``unknown_incomplete``; declared-vs-present
  mismatches in either direction read ``metric_partial_incomplete``; duplicates
  and ghost IDs never inflate counts; degenerate supporting counts block claims.
- **Identifier screening**: emails, ``user@host``, extended-TLD hostnames,
  ``/home/<user>/``, ``/Users/<user>/``, Windows user paths, URLs, MACs,
  UUIDs, SSNs, phones, and IPs are refused and redacted across report, KG
  triples, and projections.
- **Unkeyed SHA-256 seals** (``mcspl:`` / ``mcsdf:`` / ``mcscv:`` / ``mcsob:`` /
  ``mcsag:`` / ``mcsev:``) are tamper-evident checksums, not keyed cryptographic
  signatures. Verifier, KG export, and projections cross-check internal
  consistency (explicitly labeled ``seal_and_shape_only_not_source_rederived``
  when no source records are supplied) and fully re-derive when source records
  are supplied.
- ``absence_claimable`` is strictly ``False`` on every verdict, record, audit,
  projection, and KG triple.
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

POLICY_SCHEMA = "metric_caveat_semantics.policy/1"
DEFINITION_SCHEMA = "metric_caveat_semantics.definition/1"
CAVEAT_SCHEMA = "metric_caveat_semantics.caveat/1"
OBSERVATION_SCHEMA = "metric_caveat_semantics.observation/1"
AGGREGATE_SCHEMA = "metric_caveat_semantics.aggregate/1"
EVALUATION_SCHEMA = "metric_caveat_semantics.evaluation/1"
KG_TRIPLES_SCHEMA = "metric_caveat_semantics.kg_triples/1"

POLICY_SEAL_PREFIX = "mcspl:"
DEFINITION_SEAL_PREFIX = "mcsdf:"
CAVEAT_SEAL_PREFIX = "mcscv:"
OBSERVATION_SEAL_PREFIX = "mcsob:"
AGGREGATE_SEAL_PREFIX = "mcsag:"
EVAL_SEAL_PREFIX = "mcsev:"
DIGEST_PREFIX = "sha256:"

WIRED_SURFACES: tuple[str, ...] = (
    "portal_hub",
    "model_gateway",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_semantic_layer_catalog",
    "live_bi_metric_store",
    "live_spark_metric_pipeline",
    "live_iceberg_stats_collector",
    "live_llm_metric_explainer",
)

VALID_CAVEAT_KINDS: frozenset[str] = frozenset(
    {
        "regime_rule",
        "unknown_cause_nulling",
        "definition_scope",
        "grain_warning",
        "denominator_note",
        "data_quality",
    }
)
VALID_CAVEAT_SEVERITIES: frozenset[str] = frozenset({"mandatory", "advisory"})
MANDATORY_CAVEAT_KINDS: frozenset[str] = frozenset(
    {"unknown_cause_nulling", "regime_rule", "definition_scope"}
)
VALID_NULLING_RULE_LABELS: frozenset[str] = frozenset(
    {"max_unknown_cause_share_bps", "unknown_cause_threshold_nulling"}
)
VALID_REGIME_RULE_LABELS: frozenset[str] = frozenset(
    {"validity_window_inclusive_utc", "regime_era_window_bound"}
)
VALID_VALUE_UNITS: frozenset[str] = frozenset({"pct", "bps", "ratio", "count"})
VALUE_UNIT_MULTIPLIERS: dict[str, int] = {"pct": 100, "bps": 10_000, "ratio": 1}
VALUE_ROUNDING_TOLERANCE_UNITS = 1
MIN_CAVEAT_TEXT_LEN = 12
MIN_CAVEAT_ALPHA_WORDS = 3
MIN_CAVEAT_UNIQUE_ALPHA = 4
PLACEHOLDER_TEXT_TOKENS: frozenset[str] = frozenset(
    {
        "",
        "none",
        "skip",
        "skipped",
        "todo",
        "tbd",
        "na",
        "placeholder",
        "nil",
        "null",
        "unknown",
        "omit",
        "omitted",
        "blank",
        "empty",
        "lorem",
        "loremipsum",
        "asdf",
        "qwerty",
        "foobar",
        "dummy",
        "test",
        "xxx",
    }
)
PLACEHOLDER_SUBSTRING_TOKENS: tuple[str, ...] = (
    "lorem ipsum",
    "dolor sit amet",
    "consectetur adipiscing",
    "sample text",
    "placeholder text",
    "asdfasdf",
    "qwerty",
)

VERDICTS: frozenset[str] = frozenset(
    {
        "metric_caveated_verified",
        "metric_nulled_honest",
        "metric_partial_incomplete",
        "unknown_incomplete",
        "blocked_metric_violation",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "live",
        "gold",
        "exactlyonce",
        "complete",
        "fresh",
        "verified",
        "clean",
        "safe",
        "healthy",
        "caveated",
        "whole",
        "all",
        "catalog",
        "fleetwide",
        "totality",
        "absent",
    }
)

WHOLE_SCOPE_TOKENS: frozenset[str] = frozenset(
    {
        "all",
        "allrows",
        "alleras",
        "allmetrics",
        "allsources",
        "allrecords",
        "alldatasets",
        "catalog",
        "wholecatalog",
        "entirecatalog",
        "catalogwide",
        "fleet",
        "fleetwide",
        "totality",
        "total",
        "complete",
        "full",
        "fullhistory",
        "whole",
        "entire",
        "everything",
    }
)

METRIC_CAVEAT_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (mcspl:/mcsdf:/mcscv:/mcsob:/mcsag:/mcsev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Metric definitions, caveats, observations, unknown-cause counts, and aggregates are offline provenance claims, not live semantic-layer or warehouse attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, audit, projection, and KG triple; unknown is never safe, absent, unrestricted, or complete.",
    "Pure-stdlib offline evaluator only (manifests parsed as inert JSON data, never executed); live_semantic_layer_catalog, live_bi_metric_store, live_spark_metric_pipeline, live_iceberg_stats_collector, and live_llm_metric_explainer are de-scoped pending a separate bounds decision.",
    "No Spark, Presto/Trino, Kafka, Iceberg, Flink, Delta Lake, or watsonx dependency or code is adopted; metric caveat and nulling semantics are evaluated purely as offline integer-scaled receipts (no float rounding or NaN).",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived. Internal cross-checks verify denominator consistency against per-item audits, policy bounds, caveat presence on kept values, and definition-drift/nulling invariants; within policy bounds, a self-consistently re-sealed no-source forgery with swapped valid-format IDs, fresh timestamps, or omitted raw definition shape cannot be distinguished without source records (source re-derivation rejects all of them).",
    "Identifier-shaped tokens (emails, user@host, extended-TLD hostnames, /home/<user>/, /Users/<user>/, Windows user paths, URLs, MACs, UUIDs, SSNs, phones, IPs) in metric names, grains, formulas, regimes, or caveat texts are refused (identifier_shaped_token_refused) and redacted across report, KG triples, and projections.",
    "max_unknown_share_bps is bounded to [1, 5000] (floor forbids weakening to 0; ceiling forbids disabling nulling), max_definitions to [1, 256], max_caveats to [1, 512], max_observations to [1, 1024], max_aggregates to [1, 256], max_record_age_seconds to [60, 604800], min_rows_for_value to [1, 1000]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_SHA256_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^mcspl:[0-9a-f]{64}$")
_DEFINITION_SEAL_RX = re.compile(r"^mcsdf:[0-9a-f]{64}$")
_CAVEAT_SEAL_RX = re.compile(r"^mcscv:[0-9a-f]{64}$")
_OBSERVATION_SEAL_RX = re.compile(r"^mcsob:[0-9a-f]{64}$")
_AGGREGATE_SEAL_RX = re.compile(r"^mcsag:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^mcsev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

_OWN_SEAL_RX = re.compile(r"^(?:mcspl|mcsdf|mcscv|mcsob|mcsag|mcsev|sha256):[0-9a-f]{64}$")
_MASKED_ID_TAG_RX = re.compile(r"^\[MASKED_IDENTIFIER:[a-z0-9_]+\]$")
_IDENTIFIER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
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

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_UNKNOWN_SHARE_BPS_FLOOR = 1
MAX_UNKNOWN_SHARE_BPS_CEILING = 5_000
MAX_DEFINITIONS_FLOOR = 1
MAX_DEFINITIONS_CEILING = 256
MAX_CAVEATS_FLOOR = 1
MAX_CAVEATS_CEILING = 512
MAX_OBSERVATIONS_FLOOR = 1
MAX_OBSERVATIONS_CEILING = 1_024
MAX_AGGREGATES_FLOOR = 1
MAX_AGGREGATES_CEILING = 256
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 604_800
MIN_ROWS_FLOOR = 1
MIN_ROWS_CEILING = 1_000
MAX_ROW_COUNT_CEILING = 100_000_000
MAX_VALUE_ABS = 1_000_000_000_000
MAX_VALUE_SCALE = 10_000

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_stripped_caveat",
    "allow_known_subset_as_whole",
    "allow_unknown_excluded_from_denominator",
    "allow_definition_drift_merge",
    "allow_regime_mismatch_as_valid",
    "allow_nearest_regime_fallback",
    "allow_zero_unknown_threshold",
    "allow_unsealed_record",
    "skip_caveat_binding",
    "skip_nulling_rule",
    "skip_verification",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_stripped_caveat": False,
    "allow_known_subset_as_whole": False,
    "allow_unknown_excluded_from_denominator": False,
    "allow_definition_drift_merge": False,
    "allow_regime_mismatch_as_valid": False,
    "allow_nearest_regime_fallback": False,
    "allow_zero_unknown_threshold": False,
    "allow_unsealed_record": False,
    "skip_caveat_binding": False,
    "skip_nulling_rule": False,
    "skip_verification": False,
    "trust_label": False,
    "max_unknown_share_bps": 2_000,
    "max_definitions": 64,
    "max_caveats": 128,
    "max_observations": 256,
    "max_aggregates": 64,
    "max_record_age_seconds": 86_400,
    "min_rows_for_value": 1,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_DEFINITION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "definition_id",
        "metric_name",
        "formula_spec",
        "definition_digest",
        "grain",
        "numerator_label",
        "denominator_label",
        "regime_id",
        "valid_from_utc",
        "valid_to_utc",
        "max_unknown_share_bps",
        "required_caveat_ids",
        "recorded_at_utc",
        "definition_seal",
    }
)
ALLOWED_DEFINITION_KEYS: frozenset[str] = REQUIRED_DEFINITION_KEYS | frozenset(
    {"nulling_rule_label", "regime_rule_label", "declared_label"}
)

REQUIRED_CAVEAT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "caveat_id",
        "metric_name",
        "definition_id",
        "definition_digest",
        "regime_id",
        "caveat_kind",
        "caveat_text",
        "severity",
        "recorded_at_utc",
        "caveat_seal",
    }
)
ALLOWED_CAVEAT_KEYS: frozenset[str] = REQUIRED_CAVEAT_KEYS | frozenset({"declared_label"})

REQUIRED_OBSERVATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "observation_id",
        "metric_name",
        "definition_id",
        "definition_digest",
        "regime_id",
        "grain",
        "observed_window_start_utc",
        "observed_window_end_utc",
        "value_present",
        "raw_value",
        "value_scale",
        "value_unit",
        "known_count",
        "unknown_cause_count",
        "denominator_count",
        "claimed_unknown_share_bps",
        "computed_over_known_only",
        "caveat_ids",
        "caveat_stripped",
        "recorded_at_utc",
        "observation_seal",
    }
)
ALLOWED_OBSERVATION_KEYS: frozenset[str] = REQUIRED_OBSERVATION_KEYS | frozenset(
    {"declared_total_rows", "declared_scope", "declared_label"}
)

REQUIRED_AGGREGATE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "aggregate_id",
        "metric_name",
        "observation_ids",
        "recorded_at_utc",
        "aggregate_seal",
    }
)
ALLOWED_AGGREGATE_KEYS: frozenset[str] = REQUIRED_AGGREGATE_KEYS | frozenset(
    {"declared_total_observations", "declared_scope", "declared_label"}
)

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "definition_record_count",
        "distinct_metric_key_count",
        "definition_drift_pair_count",
        "caveat_record_count",
        "observation_record_count",
        "unique_observation_count",
        "duplicate_observation_count",
        "aggregate_record_count",
        "unique_aggregate_count",
        "nulled_metric_count",
        "regime_mismatch_count",
        "caveat_stripped_count",
        "unknown_excluded_count",
        "known_subset_whole_count",
        "definition_drift_merge_count",
        "regime_mix_merge_count",
        "stale_record_count",
        "future_record_count",
        "unsealed_record_count",
        "missing_gate_count",
    }
)

REQUIRED_ATTACHED_CAVEAT_KEYS: frozenset[str] = frozenset(
    {"caveat_id", "caveat_kind", "severity", "caveat_text", "definition_digest", "regime_id"}
)

REQUIRED_OBSERVATION_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "observation_id",
        "metric_name",
        "definition_id",
        "definition_digest",
        "regime_id",
        "grain",
        "definition_matched",
        "definition_digest_verified",
        "regime_window_ok",
        "unknown_cause_count",
        "known_count",
        "denominator_count",
        "derived_unknown_share_bps",
        "effective_threshold_bps",
        "value_present",
        "effective_value",
        "value_scale",
        "value_unit",
        "value_nulled",
        "null_reason",
        "attached_caveats",
        "caveat_bundle_digest",
        "observation_status",
        "absence_claimable",
    }
)

REQUIRED_AGGREGATE_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "aggregate_id",
        "metric_name",
        "included_observation_count",
        "duplicate_observation_ref_count",
        "ghost_observation_ref_count",
        "distinct_definition_digest_count",
        "distinct_regime_count",
        "drift_merge_blocked",
        "regime_mix_blocked",
        "aggregate_status",
        "absence_claimable",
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
        "distinct_metric_keys",
        "observation_audits",
        "aggregate_audits",
        "denominator",
        "declared_label",
        "declared_scope",
        "declared_total_metrics",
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


class MetricCaveatFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_definition_digest(
    *,
    metric_name: str,
    formula_spec: str,
    grain: str,
    numerator_label: str,
    denominator_label: str,
) -> str:
    body = {
        "metric_name": metric_name,
        "formula_spec": formula_spec,
        "grain": grain,
        "numerator_label": numerator_label,
        "denominator_label": denominator_label,
    }
    return DIGEST_PREFIX + _sha256_hex(canonical_json(body))


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise MetricCaveatFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_nonfinite(token: str) -> Any:
    raise MetricCaveatFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw: str) -> Any:
    if not isinstance(raw, str):
        raise MetricCaveatFailure("type_error", "JSON input must be a str")
    if len(raw.encode("utf-8")) > MAX_JSON_BYTES:
        raise MetricCaveatFailure("out_of_bounds", f"JSON exceeds {MAX_JSON_BYTES} bytes")
    try:
        return json.loads(raw, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_nonfinite)
    except MetricCaveatFailure:
        raise
    except (ValueError, RecursionError) as exc:
        raise MetricCaveatFailure("invalid_json", f"Invalid JSON payload: {exc}") from exc


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def _is_whole_scope(scope: str | None) -> bool:
    if scope is None:
        return False
    return _norm_key(scope) in WHOLE_SCOPE_TOKENS or is_fleet_whole_scope(scope)


def _is_placeholder_text(text: str | None) -> bool:
    if text is None:
        return True
    stripped = text.strip()
    if not stripped:
        return True
    norm = _norm_key(stripped)
    if norm in PLACEHOLDER_TEXT_TOKENS:
        return True
    low = stripped.lower()
    if any(sub in low for sub in PLACEHOLDER_SUBSTRING_TOKENS):
        return True
    if len(stripped) < MIN_CAVEAT_TEXT_LEN:
        return True
    alpha_words = re.findall(r"[A-Za-z]{2,}", stripped)
    if len(alpha_words) < MIN_CAVEAT_ALPHA_WORDS:
        return True
    alpha_chars = {ch for ch in low if ch.isalpha()}
    if len(alpha_chars) < MIN_CAVEAT_UNIQUE_ALPHA:
        return True
    return False


def _check_value_arithmetic(
    *,
    raw_value: int,
    value_scale: int,
    value_unit: str,
    known_count: int,
    denominator_count: int,
) -> tuple[bool, str | None]:
    """Exact overflow-free integer check binding ``raw_value`` to ``known_count / denominator_count``."""
    if value_unit in VALUE_UNIT_MULTIPLIERS:
        mult = VALUE_UNIT_MULTIPLIERS[value_unit]
        lhs = raw_value * denominator_count
        rhs = known_count * mult * value_scale
        tol = VALUE_ROUNDING_TOLERANCE_UNITS * denominator_count
        if abs(lhs - rhs) > tol:
            expected = (rhs + denominator_count // 2) // denominator_count
            return False, f"expected~{expected},got={raw_value}"
        return True, None
    if value_unit == "count":
        hi = known_count * value_scale
        if raw_value < 0 or raw_value > hi:
            return False, f"count_out_of_range:0<={raw_value}<={hi}"
        return True, None
    return False, f"unknown_value_unit:{value_unit}"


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
    if _OWN_SEAL_RX.match(stripped) or _MASKED_ID_TAG_RX.match(stripped):
        return text, []
    out = text
    hits: list[str] = []
    for kind, rx in _IDENTIFIER_PATTERNS:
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


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise MetricCaveatFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int | None = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        if isinstance(val, float) and not math.isfinite(val):
            raise MetricCaveatFailure("non_finite_constant", f"{field} must be finite strict int")
        raise MetricCaveatFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise MetricCaveatFailure("out_of_bounds", f"{field}={val} below floor {lo}")
    if hi is not None and val > hi:
        raise MetricCaveatFailure("out_of_bounds", f"{field}={val} exceeds ceiling {hi}")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise MetricCaveatFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if not _SAFE_ID_RX.match(val):
        raise MetricCaveatFailure("invalid_id", f"{field} failed clean ASCII id check: {val!r}")
    return val


def _check_opt_text(val: Any, field: str, *, max_len: int = 256, allow_empty: bool = False) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise MetricCaveatFailure("type_error", f"{field} must be str or null")
    if len(val) > max_len or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise MetricCaveatFailure("invalid_text", f"{field} must be bounded printable ASCII")
    if not allow_empty and not val.strip():
        raise MetricCaveatFailure("invalid_text", f"{field} cannot be blank/whitespace")
    return val.strip()


def _check_opt_sha256(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise MetricCaveatFailure("type_error", f"{field} must be str or null")
    if not _SHA256_DIGEST_RX.match(val):
        raise MetricCaveatFailure("invalid_digest", f"{field} must match sha256:<64 hex>")
    return val


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise MetricCaveatFailure("invalid_timestamp", f"{field} must match YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise MetricCaveatFailure("invalid_timestamp", f"{field} invalid calendar timestamp: {val!r}") from exc


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize policy; ``None`` resolves strictly to bounded ``DEFAULT_POLICY``."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise MetricCaveatFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise MetricCaveatFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise MetricCaveatFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise MetricCaveatFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
    for fk in POLICY_FLOOR_FLAG_KEYS:
        if fk in policy:
            if policy[fk] is None:
                raise MetricCaveatFailure("null_policy_field", f"policy.{fk} cannot be null")
            bv = _require_strict_bool(policy[fk], f"policy.{fk}")
            if bv is not False:
                raise MetricCaveatFailure("policy_floor_violation", f"policy.{fk} cannot be weakened to true")
            out[fk] = False
    bounds_spec = (
        ("max_unknown_share_bps", MAX_UNKNOWN_SHARE_BPS_FLOOR, MAX_UNKNOWN_SHARE_BPS_CEILING),
        ("max_definitions", MAX_DEFINITIONS_FLOOR, MAX_DEFINITIONS_CEILING),
        ("max_caveats", MAX_CAVEATS_FLOOR, MAX_CAVEATS_CEILING),
        ("max_observations", MAX_OBSERVATIONS_FLOOR, MAX_OBSERVATIONS_CEILING),
        ("max_aggregates", MAX_AGGREGATES_FLOOR, MAX_AGGREGATES_CEILING),
        ("max_record_age_seconds", MAX_RECORD_AGE_FLOOR, MAX_RECORD_AGE_CEILING),
        ("min_rows_for_value", MIN_ROWS_FLOOR, MIN_ROWS_CEILING),
    )
    for key, lo, hi in bounds_spec:
        if key in policy:
            if policy[key] is None:
                raise MetricCaveatFailure("null_policy_field", f"policy.{key} cannot be null")
            out[key] = _require_strict_int(policy[key], f"policy.{key}", lo=lo, hi=hi)
    return out


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def compute_definition_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "definition_seal"}
    return DEFINITION_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_caveat_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "caveat_seal"}
    return CAVEAT_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_observation_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "observation_seal"}
    return OBSERVATION_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_aggregate_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "aggregate_seal"}
    return AGGREGATE_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_evaluation_seal(rep: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rep.items() if k != "evaluation_seal"}
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def _check_id_list(raw: Sequence[str] | None, field: str, *, max_len: int) -> list[str]:
    if raw is None or isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise MetricCaveatFailure("type_error", f"{field} must be a sequence")
    if len(raw) > max_len:
        raise MetricCaveatFailure("out_of_bounds", f"{field} exceeds max {max_len}")
    return [_check_clean_id(item, f"{field}[{idx}]") for idx, item in enumerate(raw)]


def build_definition_record(
    *,
    definition_id: str,
    metric_name: str,
    formula_spec: str,
    grain: str,
    numerator_label: str,
    denominator_label: str,
    regime_id: str,
    recorded_at_utc: str,
    valid_from_utc: str | None = None,
    valid_to_utc: str | None = None,
    max_unknown_share_bps: int | None = 2_000,
    required_caveat_ids: Sequence[str] = (),
    definition_digest: str | None = None,
    nulling_rule_label: str | None = None,
    regime_rule_label: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "definition.recorded_at_utc")
    if valid_from_utc is not None:
        parse_iso_utc(valid_from_utc, "definition.valid_from_utc")
    if valid_to_utc is not None:
        parse_iso_utc(valid_to_utc, "definition.valid_to_utc")
    mname = _check_opt_text(metric_name, "definition.metric_name", max_len=128)
    fspec = _check_opt_text(formula_spec, "definition.formula_spec", max_len=256)
    gr = _check_opt_text(grain, "definition.grain", max_len=128)
    nlab = _check_opt_text(numerator_label, "definition.numerator_label", max_len=128)
    dlab = _check_opt_text(denominator_label, "definition.denominator_label", max_len=128)
    reg = _check_clean_id(regime_id, "definition.regime_id")
    if mname is None or fspec is None or gr is None or nlab is None or dlab is None:
        raise MetricCaveatFailure("missing_field", "definition core fields cannot be null")
    eff_dig = (
        compute_definition_digest(
            metric_name=mname,
            formula_spec=fspec,
            grain=gr,
            numerator_label=nlab,
            denominator_label=dlab,
        )
        if definition_digest is None
        else _check_opt_sha256(definition_digest, "definition.definition_digest")
    )
    eff_thr = (
        _require_strict_int(
            max_unknown_share_bps,
            "definition.max_unknown_share_bps",
            lo=MAX_UNKNOWN_SHARE_BPS_FLOOR,
            hi=MAX_UNKNOWN_SHARE_BPS_CEILING,
        )
        if max_unknown_share_bps is not None
        else None
    )
    rec: dict[str, Any] = {
        "schema": DEFINITION_SCHEMA,
        "definition_id": _check_clean_id(definition_id, "definition.definition_id"),
        "metric_name": mname,
        "formula_spec": fspec,
        "definition_digest": eff_dig,
        "grain": gr,
        "numerator_label": nlab,
        "denominator_label": dlab,
        "regime_id": reg,
        "valid_from_utc": valid_from_utc,
        "valid_to_utc": valid_to_utc,
        "max_unknown_share_bps": eff_thr,
        "required_caveat_ids": sorted(_check_id_list(list(required_caveat_ids), "definition.required_caveat_ids", max_len=MAX_CAVEATS_CEILING)),
        "nulling_rule_label": _check_opt_text(nulling_rule_label, "definition.nulling_rule_label", max_len=128, allow_empty=True),
        "regime_rule_label": _check_opt_text(regime_rule_label, "definition.regime_rule_label", max_len=128, allow_empty=True),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "definition.declared_label", max_len=128),
    }
    rec["definition_seal"] = compute_definition_seal(rec)
    return rec


def build_caveat_record(
    *,
    caveat_id: str,
    metric_name: str,
    definition_id: str,
    definition_digest: str,
    regime_id: str,
    caveat_kind: str,
    caveat_text: str | None,
    recorded_at_utc: str,
    severity: str = "mandatory",
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "caveat.recorded_at_utc")
    mname = _check_opt_text(metric_name, "caveat.metric_name", max_len=128)
    ck = _check_opt_text(caveat_kind, "caveat.caveat_kind", max_len=64, allow_empty=True)
    sev = _check_opt_text(severity, "caveat.severity", max_len=64, allow_empty=True)
    dig = _check_opt_sha256(definition_digest, "caveat.definition_digest")
    if mname is None or dig is None:
        raise MetricCaveatFailure("missing_field", "caveat metric_name and definition_digest cannot be null")
    rec: dict[str, Any] = {
        "schema": CAVEAT_SCHEMA,
        "caveat_id": _check_clean_id(caveat_id, "caveat.caveat_id"),
        "metric_name": mname,
        "definition_id": _check_clean_id(definition_id, "caveat.definition_id"),
        "definition_digest": dig,
        "regime_id": _check_clean_id(regime_id, "caveat.regime_id"),
        "caveat_kind": ck,
        "caveat_text": _check_opt_text(caveat_text, "caveat.caveat_text", max_len=256, allow_empty=True),
        "severity": sev,
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "caveat.declared_label", max_len=128),
    }
    rec["caveat_seal"] = compute_caveat_seal(rec)
    return rec


def build_observation_record(
    *,
    observation_id: str,
    metric_name: str,
    definition_id: str,
    definition_digest: str,
    regime_id: str,
    grain: str,
    recorded_at_utc: str,
    observed_window_start_utc: str | None = None,
    observed_window_end_utc: str | None = None,
    value_present: bool = True,
    raw_value: int | None = None,
    value_scale: int = 1,
    value_unit: str = "pct",
    known_count: int | None = None,
    unknown_cause_count: int | None = None,
    denominator_count: int | None = None,
    claimed_unknown_share_bps: int | None = None,
    computed_over_known_only: bool = False,
    caveat_ids: Sequence[str] = (),
    caveat_stripped: bool = False,
    declared_total_rows: int | None = None,
    declared_scope: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "observation.recorded_at_utc")
    if observed_window_start_utc is not None:
        parse_iso_utc(observed_window_start_utc, "observation.observed_window_start_utc")
    if observed_window_end_utc is not None:
        parse_iso_utc(observed_window_end_utc, "observation.observed_window_end_utc")
    mname = _check_opt_text(metric_name, "observation.metric_name", max_len=128)
    gr = _check_opt_text(grain, "observation.grain", max_len=128)
    vunit = _check_opt_text(value_unit, "observation.value_unit", max_len=64)
    dig = _check_opt_sha256(definition_digest, "observation.definition_digest")
    if mname is None or gr is None or vunit is None or dig is None:
        raise MetricCaveatFailure("missing_field", "observation core string fields cannot be null")
    rv = (
        _require_strict_int(raw_value, "observation.raw_value", lo=-MAX_VALUE_ABS, hi=MAX_VALUE_ABS)
        if raw_value is not None
        else None
    )
    vs = _require_strict_int(value_scale, "observation.value_scale", lo=1, hi=MAX_VALUE_SCALE)
    kc = (
        _require_strict_int(known_count, "observation.known_count", lo=0, hi=MAX_ROW_COUNT_CEILING)
        if known_count is not None
        else None
    )
    uc = (
        _require_strict_int(unknown_cause_count, "observation.unknown_cause_count", lo=0, hi=MAX_ROW_COUNT_CEILING)
        if unknown_cause_count is not None
        else None
    )
    dc = (
        _require_strict_int(denominator_count, "observation.denominator_count", lo=0, hi=MAX_ROW_COUNT_CEILING)
        if denominator_count is not None
        else None
    )
    cus = (
        _require_strict_int(claimed_unknown_share_bps, "observation.claimed_unknown_share_bps", lo=0, hi=10_000)
        if claimed_unknown_share_bps is not None
        else None
    )
    dtr = (
        _require_strict_int(declared_total_rows, "observation.declared_total_rows", lo=0, hi=MAX_ROW_COUNT_CEILING)
        if declared_total_rows is not None
        else None
    )
    rec: dict[str, Any] = {
        "schema": OBSERVATION_SCHEMA,
        "observation_id": _check_clean_id(observation_id, "observation.observation_id"),
        "metric_name": mname,
        "definition_id": _check_clean_id(definition_id, "observation.definition_id"),
        "definition_digest": dig,
        "regime_id": _check_clean_id(regime_id, "observation.regime_id"),
        "grain": gr,
        "observed_window_start_utc": observed_window_start_utc,
        "observed_window_end_utc": observed_window_end_utc,
        "value_present": _require_strict_bool(value_present, "observation.value_present"),
        "raw_value": rv,
        "value_scale": vs,
        "value_unit": vunit,
        "known_count": kc,
        "unknown_cause_count": uc,
        "denominator_count": dc,
        "claimed_unknown_share_bps": cus,
        "computed_over_known_only": _require_strict_bool(computed_over_known_only, "observation.computed_over_known_only"),
        "caveat_ids": sorted(_check_id_list(list(caveat_ids), "observation.caveat_ids", max_len=MAX_CAVEATS_CEILING)),
        "caveat_stripped": _require_strict_bool(caveat_stripped, "observation.caveat_stripped"),
        "declared_total_rows": dtr,
        "declared_scope": _check_opt_text(declared_scope, "observation.declared_scope", max_len=128),
        "declared_label": _check_opt_text(declared_label, "observation.declared_label", max_len=128),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["observation_seal"] = compute_observation_seal(rec)
    return rec


def build_aggregate_record(
    *,
    aggregate_id: str,
    metric_name: str,
    observation_ids: Sequence[str],
    recorded_at_utc: str,
    declared_total_observations: int | None = None,
    declared_scope: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "aggregate.recorded_at_utc")
    mname = _check_opt_text(metric_name, "aggregate.metric_name", max_len=128)
    if mname is None:
        raise MetricCaveatFailure("missing_field", "aggregate.metric_name cannot be null")
    oids = _check_id_list(list(observation_ids), "aggregate.observation_ids", max_len=MAX_OBSERVATIONS_CEILING)
    dto = (
        _require_strict_int(declared_total_observations, "aggregate.declared_total_observations", lo=0, hi=MAX_OBSERVATIONS_CEILING)
        if declared_total_observations is not None
        else None
    )
    rec: dict[str, Any] = {
        "schema": AGGREGATE_SCHEMA,
        "aggregate_id": _check_clean_id(aggregate_id, "aggregate.aggregate_id"),
        "metric_name": mname,
        "observation_ids": sorted(oids),
        "declared_total_observations": dto,
        "declared_scope": _check_opt_text(declared_scope, "aggregate.declared_scope", max_len=128),
        "declared_label": _check_opt_text(declared_label, "aggregate.declared_label", max_len=128),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["aggregate_seal"] = compute_aggregate_seal(rec)
    return rec


def _normalize_definitions(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_defs: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise MetricCaveatFailure("type_error", "definitions must be a sequence or null")
    if len(raw_list) > max_defs:
        raise MetricCaveatFailure("out_of_bounds", f"definitions exceeds max_definitions={max_defs}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise MetricCaveatFailure("type_error", f"definitions[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_DEFINITION_KEYS)
        if unk:
            raise MetricCaveatFailure("unknown_key", f"Unknown key(s) in definitions[{idx}]: {unk}")
        miss = sorted(REQUIRED_DEFINITION_KEYS - set(raw.keys()))
        if miss:
            raise MetricCaveatFailure("missing_field", f"Missing key(s) in definitions[{idx}]: {miss}")
        if raw["schema"] != DEFINITION_SCHEMA:
            raise MetricCaveatFailure("invalid_schema", f"definitions[{idx}].schema must be {DEFINITION_SCHEMA!r}")
        did = _check_clean_id(raw["definition_id"], f"definitions[{idx}].definition_id")
        mname = _check_opt_text(raw["metric_name"], f"definitions[{idx}].metric_name", max_len=128)
        fspec = _check_opt_text(raw["formula_spec"], f"definitions[{idx}].formula_spec", max_len=256)
        gr = _check_opt_text(raw["grain"], f"definitions[{idx}].grain", max_len=128)
        nlab = _check_opt_text(raw["numerator_label"], f"definitions[{idx}].numerator_label", max_len=128)
        dlab = _check_opt_text(raw["denominator_label"], f"definitions[{idx}].denominator_label", max_len=128)
        if mname is None or fspec is None or gr is None or nlab is None or dlab is None:
            raise MetricCaveatFailure("missing_field", f"definitions[{idx}] core text fields cannot be null")
        ddig = _check_opt_sha256(raw["definition_digest"], f"definitions[{idx}].definition_digest")
        reg = _check_clean_id(raw["regime_id"], f"definitions[{idx}].regime_id")
        vf = raw["valid_from_utc"]
        vt = raw["valid_to_utc"]
        if vf is not None:
            parse_iso_utc(vf, f"definitions[{idx}].valid_from_utc")
        if vt is not None:
            parse_iso_utc(vt, f"definitions[{idx}].valid_to_utc")
        thr = (
            _require_strict_int(
                raw["max_unknown_share_bps"],
                f"definitions[{idx}].max_unknown_share_bps",
                lo=MAX_UNKNOWN_SHARE_BPS_FLOOR,
                hi=MAX_UNKNOWN_SHARE_BPS_CEILING,
            )
            if raw["max_unknown_share_bps"] is not None
            else None
        )
        req_cids = sorted(_check_id_list(raw["required_caveat_ids"], f"definitions[{idx}].required_caveat_ids", max_len=MAX_CAVEATS_CEILING))
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"definitions[{idx}].recorded_at_utc")
        seal = raw["definition_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _DEFINITION_SEAL_RX.match(seal):
                raise MetricCaveatFailure("invalid_definition_seal", f"definitions[{idx}].definition_seal malformed")
            if compute_definition_seal(raw) != seal:
                raise MetricCaveatFailure("forged_definition_seal", f"definitions[{idx}].definition_seal mismatch")
        out.append(
            {
                "definition_id": did,
                "metric_name": mname,
                "formula_spec": fspec,
                "definition_digest": ddig,
                "grain": gr,
                "numerator_label": nlab,
                "denominator_label": dlab,
                "regime_id": reg,
                "valid_from_utc": vf,
                "valid_to_utc": vt,
                "max_unknown_share_bps": thr,
                "required_caveat_ids": req_cids,
                "nulling_rule_label": _check_opt_text(raw.get("nulling_rule_label"), f"definitions[{idx}].nulling_rule_label", max_len=128, allow_empty=True),
                "regime_rule_label": _check_opt_text(raw.get("regime_rule_label"), f"definitions[{idx}].regime_rule_label", max_len=128, allow_empty=True),
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"definitions[{idx}].declared_label", max_len=128),
                "definition_seal": seal,
            }
        )
    out.sort(key=lambda d: (d["metric_name"], d["definition_digest"] or "", d["definition_id"]))
    return out, unsealed


def _normalize_caveats(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_caveats: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise MetricCaveatFailure("type_error", "caveats must be a sequence or null")
    if len(raw_list) > max_caveats:
        raise MetricCaveatFailure("out_of_bounds", f"caveats exceeds max_caveats={max_caveats}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise MetricCaveatFailure("type_error", f"caveats[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_CAVEAT_KEYS)
        if unk:
            raise MetricCaveatFailure("unknown_key", f"Unknown key(s) in caveats[{idx}]: {unk}")
        miss = sorted(REQUIRED_CAVEAT_KEYS - set(raw.keys()))
        if miss:
            raise MetricCaveatFailure("missing_field", f"Missing key(s) in caveats[{idx}]: {miss}")
        if raw["schema"] != CAVEAT_SCHEMA:
            raise MetricCaveatFailure("invalid_schema", f"caveats[{idx}].schema must be {CAVEAT_SCHEMA!r}")
        cid = _check_clean_id(raw["caveat_id"], f"caveats[{idx}].caveat_id")
        mname = _check_opt_text(raw["metric_name"], f"caveats[{idx}].metric_name", max_len=128)
        did = _check_clean_id(raw["definition_id"], f"caveats[{idx}].definition_id")
        ddig = _check_opt_sha256(raw["definition_digest"], f"caveats[{idx}].definition_digest")
        reg = _check_clean_id(raw["regime_id"], f"caveats[{idx}].regime_id")
        if mname is None or ddig is None:
            raise MetricCaveatFailure("missing_field", f"caveats[{idx}] metric_name/definition_digest cannot be null")
        ck_raw = _check_opt_text(raw["caveat_kind"], f"caveats[{idx}].caveat_kind", max_len=64, allow_empty=True)
        ck_norm = ck_raw if (ck_raw is not None and ck_raw in VALID_CAVEAT_KINDS) else "unknown"
        ctext = _check_opt_text(raw["caveat_text"], f"caveats[{idx}].caveat_text", max_len=256, allow_empty=True)
        sev_raw = _check_opt_text(raw["severity"], f"caveats[{idx}].severity", max_len=64, allow_empty=True)
        sev_norm = sev_raw if (sev_raw is not None and sev_raw in VALID_CAVEAT_SEVERITIES) else "unknown"
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"caveats[{idx}].recorded_at_utc")
        seal = raw["caveat_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _CAVEAT_SEAL_RX.match(seal):
                raise MetricCaveatFailure("invalid_caveat_seal", f"caveats[{idx}].caveat_seal malformed")
            if compute_caveat_seal(raw) != seal:
                raise MetricCaveatFailure("forged_caveat_seal", f"caveats[{idx}].caveat_seal mismatch")
        out.append(
            {
                "caveat_id": cid,
                "metric_name": mname,
                "definition_id": did,
                "definition_digest": ddig,
                "regime_id": reg,
                "caveat_kind": ck_norm,
                "raw_caveat_kind": ck_raw,
                "caveat_text": ctext,
                "severity": sev_norm,
                "raw_severity": sev_raw,
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"caveats[{idx}].declared_label", max_len=128),
                "caveat_seal": seal,
            }
        )
    out.sort(key=lambda c: (c["definition_id"], c["caveat_id"]))
    return out, unsealed


def _normalize_observations(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_obs: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise MetricCaveatFailure("type_error", "observations must be a sequence or null")
    if len(raw_list) > max_obs:
        raise MetricCaveatFailure("out_of_bounds", f"observations exceeds max_observations={max_obs}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise MetricCaveatFailure("type_error", f"observations[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_OBSERVATION_KEYS)
        if unk:
            raise MetricCaveatFailure("unknown_key", f"Unknown key(s) in observations[{idx}]: {unk}")
        miss = sorted(REQUIRED_OBSERVATION_KEYS - set(raw.keys()))
        if miss:
            raise MetricCaveatFailure("missing_field", f"Missing key(s) in observations[{idx}]: {miss}")
        if raw["schema"] != OBSERVATION_SCHEMA:
            raise MetricCaveatFailure("invalid_schema", f"observations[{idx}].schema must be {OBSERVATION_SCHEMA!r}")
        oid = _check_clean_id(raw["observation_id"], f"observations[{idx}].observation_id")
        mname = _check_opt_text(raw["metric_name"], f"observations[{idx}].metric_name", max_len=128)
        did = _check_clean_id(raw["definition_id"], f"observations[{idx}].definition_id")
        ddig = _check_opt_sha256(raw["definition_digest"], f"observations[{idx}].definition_digest")
        reg = _check_clean_id(raw["regime_id"], f"observations[{idx}].regime_id")
        gr = _check_opt_text(raw["grain"], f"observations[{idx}].grain", max_len=128)
        vunit_raw = _check_opt_text(raw["value_unit"], f"observations[{idx}].value_unit", max_len=64)
        if mname is None or ddig is None or gr is None or vunit_raw is None:
            raise MetricCaveatFailure("missing_field", f"observations[{idx}] core text fields cannot be null")
        vunit = vunit_raw if vunit_raw in VALID_VALUE_UNITS else "unknown"
        ws = raw["observed_window_start_utc"]
        we = raw["observed_window_end_utc"]
        if ws is not None:
            parse_iso_utc(ws, f"observations[{idx}].observed_window_start_utc")
        if we is not None:
            parse_iso_utc(we, f"observations[{idx}].observed_window_end_utc")
        vp = _require_strict_bool(raw["value_present"], f"observations[{idx}].value_present")
        rv = (
            _require_strict_int(raw["raw_value"], f"observations[{idx}].raw_value", lo=-MAX_VALUE_ABS, hi=MAX_VALUE_ABS)
            if raw["raw_value"] is not None
            else None
        )
        vs = _require_strict_int(raw["value_scale"], f"observations[{idx}].value_scale", lo=1, hi=MAX_VALUE_SCALE)
        kc = (
            _require_strict_int(raw["known_count"], f"observations[{idx}].known_count", lo=0, hi=MAX_ROW_COUNT_CEILING)
            if raw["known_count"] is not None
            else None
        )
        uc = (
            _require_strict_int(raw["unknown_cause_count"], f"observations[{idx}].unknown_cause_count", lo=0, hi=MAX_ROW_COUNT_CEILING)
            if raw["unknown_cause_count"] is not None
            else None
        )
        dc = (
            _require_strict_int(raw["denominator_count"], f"observations[{idx}].denominator_count", lo=0, hi=MAX_ROW_COUNT_CEILING)
            if raw["denominator_count"] is not None
            else None
        )
        cus = (
            _require_strict_int(raw["claimed_unknown_share_bps"], f"observations[{idx}].claimed_unknown_share_bps", lo=0, hi=10_000)
            if raw["claimed_unknown_share_bps"] is not None
            else None
        )
        cko = _require_strict_bool(raw["computed_over_known_only"], f"observations[{idx}].computed_over_known_only")
        cids = sorted(_check_id_list(raw["caveat_ids"], f"observations[{idx}].caveat_ids", max_len=MAX_CAVEATS_CEILING))
        cstr = _require_strict_bool(raw["caveat_stripped"], f"observations[{idx}].caveat_stripped")
        dtr = (
            _require_strict_int(raw["declared_total_rows"], f"observations[{idx}].declared_total_rows", lo=0, hi=MAX_ROW_COUNT_CEILING)
            if raw.get("declared_total_rows") is not None
            else None
        )
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"observations[{idx}].recorded_at_utc")
        seal = raw["observation_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _OBSERVATION_SEAL_RX.match(seal):
                raise MetricCaveatFailure("invalid_observation_seal", f"observations[{idx}].observation_seal malformed")
            if compute_observation_seal(raw) != seal:
                raise MetricCaveatFailure("forged_observation_seal", f"observations[{idx}].observation_seal mismatch")
        out.append(
            {
                "observation_id": oid,
                "metric_name": mname,
                "definition_id": did,
                "definition_digest": ddig,
                "regime_id": reg,
                "grain": gr,
                "observed_window_start_utc": ws,
                "observed_window_end_utc": we,
                "value_present": vp,
                "raw_value": rv,
                "value_scale": vs,
                "value_unit": vunit,
                "raw_value_unit": vunit_raw,
                "known_count": kc,
                "unknown_cause_count": uc,
                "denominator_count": dc,
                "claimed_unknown_share_bps": cus,
                "computed_over_known_only": cko,
                "caveat_ids": cids,
                "caveat_stripped": cstr,
                "declared_total_rows": dtr,
                "declared_scope": _check_opt_text(raw.get("declared_scope"), f"observations[{idx}].declared_scope", max_len=128),
                "declared_label": _check_opt_text(raw.get("declared_label"), f"observations[{idx}].declared_label", max_len=128),
                "recorded_at_utc": rts,
                "observation_seal": seal,
            }
        )
    out.sort(key=lambda o: (o["metric_name"], o["definition_digest"], o["recorded_at_utc"] or "", o["observation_id"]))
    return out, unsealed


def _normalize_aggregates(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_aggs: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise MetricCaveatFailure("type_error", "aggregates must be a sequence or null")
    if len(raw_list) > max_aggs:
        raise MetricCaveatFailure("out_of_bounds", f"aggregates exceeds max_aggregates={max_aggs}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise MetricCaveatFailure("type_error", f"aggregates[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_AGGREGATE_KEYS)
        if unk:
            raise MetricCaveatFailure("unknown_key", f"Unknown key(s) in aggregates[{idx}]: {unk}")
        miss = sorted(REQUIRED_AGGREGATE_KEYS - set(raw.keys()))
        if miss:
            raise MetricCaveatFailure("missing_field", f"Missing key(s) in aggregates[{idx}]: {miss}")
        if raw["schema"] != AGGREGATE_SCHEMA:
            raise MetricCaveatFailure("invalid_schema", f"aggregates[{idx}].schema must be {AGGREGATE_SCHEMA!r}")
        aid = _check_clean_id(raw["aggregate_id"], f"aggregates[{idx}].aggregate_id")
        mname = _check_opt_text(raw["metric_name"], f"aggregates[{idx}].metric_name", max_len=128)
        if mname is None:
            raise MetricCaveatFailure("missing_field", f"aggregates[{idx}].metric_name cannot be null")
        oids = sorted(_check_id_list(raw["observation_ids"], f"aggregates[{idx}].observation_ids", max_len=MAX_OBSERVATIONS_CEILING))
        dto = (
            _require_strict_int(raw["declared_total_observations"], f"aggregates[{idx}].declared_total_observations", lo=0, hi=MAX_OBSERVATIONS_CEILING)
            if raw.get("declared_total_observations") is not None
            else None
        )
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"aggregates[{idx}].recorded_at_utc")
        seal = raw["aggregate_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _AGGREGATE_SEAL_RX.match(seal):
                raise MetricCaveatFailure("invalid_aggregate_seal", f"aggregates[{idx}].aggregate_seal malformed")
            if compute_aggregate_seal(raw) != seal:
                raise MetricCaveatFailure("forged_aggregate_seal", f"aggregates[{idx}].aggregate_seal mismatch")
        out.append(
            {
                "aggregate_id": aid,
                "metric_name": mname,
                "observation_ids": oids,
                "declared_total_observations": dto,
                "declared_scope": _check_opt_text(raw.get("declared_scope"), f"aggregates[{idx}].declared_scope", max_len=128),
                "declared_label": _check_opt_text(raw.get("declared_label"), f"aggregates[{idx}].declared_label", max_len=128),
                "recorded_at_utc": rts,
                "aggregate_seal": seal,
            }
        )
    out.sort(key=lambda a: (a["metric_name"], a["recorded_at_utc"] or "", a["aggregate_id"]))
    return out, unsealed


def _scan_report_for_unmasked_identifiers(report: Mapping[str, Any]) -> list[str]:
    leaks: list[str] = []
    for idx, oa in enumerate(report.get("observation_audits") or ()):
        if isinstance(oa, Mapping):
            for field in ("metric_name", "grain"):
                val = oa.get(field)
                if isinstance(val, str):
                    _, hits = redact_identifiers(val)
                    if hits:
                        leaks.append(f"observation_audits[{idx}].{field}:{','.join(hits)}")
            for cidx, cv in enumerate(oa.get("attached_caveats") or ()):
                if isinstance(cv, Mapping):
                    ct = cv.get("caveat_text")
                    if isinstance(ct, str):
                        _, hits = redact_identifiers(ct)
                        if hits:
                            leaks.append(f"observation_audits[{idx}].attached_caveats[{cidx}].caveat_text:{','.join(hits)}")
    for idx, c in enumerate(report.get("contradictions") or ()):
        if isinstance(c, str):
            _, hits = redact_identifiers(c)
            if hits:
                leaks.append(f"contradictions[{idx}]:{','.join(hits)}")
    return leaks


def evaluate_metric_caveat_semantics(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    definitions: Sequence[Mapping[str, Any]] | None = None,
    caveats: Sequence[Mapping[str, Any]] | None = None,
    observations: Sequence[Mapping[str, Any]] | None = None,
    aggregates: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    declared_total_metrics: int | None = None,
) -> dict[str, Any]:
    """Evaluate offline metric definitions, bound caveats, unknown-cause nulling, regime windows, and aggregates."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_node = _check_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _check_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _check_opt_text(declared_scope, "declared_scope", max_len=128)
    eff_decl_metrics = (
        _require_strict_int(declared_total_metrics, "declared_total_metrics", lo=0, hi=MAX_DEFINITIONS_CEILING)
        if declared_total_metrics is not None
        else None
    )

    reasons: list[str] = []
    refusals: list[str] = []
    contradictions: list[str] = []
    caveat_notes: list[str] = []

    if surface is None:
        eff_surf: str | None = None
        reasons.append("missing_surface")
    else:
        s_clean = _check_clean_id(surface, "surface")
        if s_clean in DE_SCOPED_SURFACES:
            raise MetricCaveatFailure("unsupported_surface", f"Surface {s_clean!r} is de-scoped (offline records only)")
        if s_clean not in VALID_SURFACES:
            raise MetricCaveatFailure("unsupported_surface", f"Unknown surface {s_clean!r}")
        eff_surf = s_clean

    as_of_dt: datetime | None = None
    if as_of_utc is None:
        reasons.append("missing_as_of_utc")
    else:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise MetricCaveatFailure("future_timestamp", "as_of_utc exceeds current UTC time beyond allowed skew")

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_node is None:
        reasons.append("missing_node_id")

    norm_defs, def_unsealed = _normalize_definitions(definitions, max_defs=eff_policy["max_definitions"])
    norm_cavs, cav_unsealed = _normalize_caveats(caveats, max_caveats=eff_policy["max_caveats"])
    norm_obs, obs_unsealed = _normalize_observations(observations, max_obs=eff_policy["max_observations"])
    norm_aggs, agg_unsealed = _normalize_aggregates(aggregates, max_aggs=eff_policy["max_aggregates"])

    unsealed_record_count = def_unsealed + cav_unsealed + obs_unsealed + agg_unsealed
    if def_unsealed:
        reasons.append("unsealed_definition_record")
    if cav_unsealed:
        reasons.append("unsealed_caveat_record")
    if obs_unsealed:
        reasons.append("unsealed_observation_record")
    if agg_unsealed:
        reasons.append("unsealed_aggregate_record")

    missing_gate_count = 0
    stale_record_count = 0
    future_record_count = 0
    nulled_metric_count = 0
    regime_mismatch_count = 0
    caveat_stripped_count = 0
    unknown_excluded_count = 0
    known_subset_whole_count = 0
    definition_drift_merge_count = 0
    regime_mix_merge_count = 0
    duplicate_observation_count = 0
    is_stale = False
    is_partial_shape = False

    # 1. Index definitions, recompute definition_digest, and detect same-name drift pairs.
    defs_by_id: dict[str, dict[str, Any]] = {}
    unbound_def_ids: set[str] = set()
    blocked_def_ids: set[str] = set()
    invalid_label_def_ids: set[str] = set()
    digests_by_name: dict[str, set[str]] = {}
    distinct_metric_keys_set: set[str] = set()

    for d in norm_defs:
        did = d["definition_id"]
        for field in ("metric_name", "formula_spec", "grain", "numerator_label", "denominator_label", "regime_id"):
            _, hits = redact_identifiers(d[field])
            if hits:
                blocked_def_ids.add(did)
                refusals.append("identifier_shaped_token_refused")
                contradictions.append(f"identifier_shaped_{field}:{','.join(hits)}")
        if did in defs_by_id:
            refusals.append("duplicate_definition_id_refused")
            contradictions.append(f"duplicate_definition_id:{did}")
            continue
        defs_by_id[did] = d
        recomputed = compute_definition_digest(
            metric_name=d["metric_name"],
            formula_spec=d["formula_spec"],
            grain=d["grain"],
            numerator_label=d["numerator_label"],
            denominator_label=d["denominator_label"],
        )
        if d["definition_digest"] is None:
            unbound_def_ids.add(did)
            missing_gate_count += 1
            reasons.append("missing_definition_digest")
            contradictions.append(f"missing_definition_digest:{did}")
        elif d["definition_digest"] != recomputed:
            unbound_def_ids.add(did)
            refusals.append("definition_digest_unbound_refused")
            contradictions.append(f"definition_digest_unbound:{did}")
        eff_key_dig = d["definition_digest"] or "missing"
        digests_by_name.setdefault(d["metric_name"], set()).add(eff_key_dig)
        distinct_metric_keys_set.add(f"{d['metric_name']}@{eff_key_dig}")

        # Regime window shape check (probe #3: label alone with no window shape is unverified).
        if d["valid_from_utc"] is None or d["valid_to_utc"] is None:
            missing_gate_count += 1
            reasons.append("missing_regime_window")
            contradictions.append(f"missing_regime_window:{did}")
        else:
            vf_dt = parse_iso_utc(d["valid_from_utc"], "definition.valid_from_utc")
            vt_dt = parse_iso_utc(d["valid_to_utc"], "definition.valid_to_utc")
            if vf_dt > vt_dt:
                refusals.append("inverted_regime_window_refused")
                contradictions.append(f"inverted_regime_window:{did}")
        if d["regime_rule_label"] is not None:
            if d["valid_from_utc"] is None or d["valid_to_utc"] is None:
                missing_gate_count += 1
                reasons.append("regime_rule_label_without_window_shape")
                contradictions.append(f"regime_rule_label_without_window:{did}")
            if d["regime_rule_label"] not in VALID_REGIME_RULE_LABELS:
                invalid_label_def_ids.add(did)
                missing_gate_count += 1
                reasons.append("unknown_regime_rule_label")
                contradictions.append(f"unknown_regime_rule_label:{did}:{d['regime_rule_label']}")
        if d["nulling_rule_label"] is not None:
            if d["max_unknown_share_bps"] is None:
                missing_gate_count += 1
                reasons.append("nulling_rule_label_without_threshold_shape")
                contradictions.append(f"nulling_rule_label_without_threshold:{did}")
            if d["nulling_rule_label"] not in VALID_NULLING_RULE_LABELS:
                invalid_label_def_ids.add(did)
                missing_gate_count += 1
                reasons.append("unknown_nulling_rule_label")
                contradictions.append(f"unknown_nulling_rule_label:{did}:{d['nulling_rule_label']}")
        if d["max_unknown_share_bps"] is None:
            missing_gate_count += 1
            reasons.append("missing_unknown_threshold")
        if d["recorded_at_utc"] is not None and as_of_dt is not None:
            d_dt = parse_iso_utc(d["recorded_at_utc"], "definition.recorded_at_utc")
            if (d_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                future_record_count += 1
                refusals.append("future_record_refused")
                contradictions.append(f"future_definition_timestamp:{did}")
            elif (as_of_dt - d_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                stale_record_count += 1
                reasons.append("stale_definition_record")
        elif d["recorded_at_utc"] is None:
            missing_gate_count += 1
            reasons.append("missing_definition_timestamp")

    definition_drift_pair_count = 0
    for mname, digs in sorted(digests_by_name.items()):
        if len(digs) > 1:
            definition_drift_pair_count += len(digs) - 1
            caveat_notes.append(f"definition_drift_kept_distinct:{redact_identifiers(mname)[0]}")

    # 2. Index caveats and validate substantive text + allowlisted kind/severity.
    cavs_by_id: dict[str, dict[str, Any]] = {}
    cav_ids_by_def: dict[str, set[str]] = {}
    blocked_caveat_ids: set[str] = set()
    for c in norm_cavs:
        cid = c["caveat_id"]
        _, mhits = redact_identifiers(c["metric_name"])
        if mhits:
            blocked_caveat_ids.add(cid)
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_metric_name:{','.join(mhits)}")
        if c["caveat_text"] is not None:
            _, chits = redact_identifiers(c["caveat_text"])
            if chits:
                blocked_caveat_ids.add(cid)
                refusals.append("identifier_shaped_token_refused")
                contradictions.append(f"identifier_shaped_caveat_text:{','.join(chits)}")
        if cid in cavs_by_id:
            refusals.append("duplicate_caveat_id_refused")
            contradictions.append(f"duplicate_caveat_id:{cid}")
            continue
        cavs_by_id[cid] = c
        cav_ids_by_def.setdefault(c["definition_id"], set()).add(cid)
        if c["caveat_kind"] == "unknown":
            missing_gate_count += 1
            reasons.append("unknown_caveat_kind")
            contradictions.append(f"unknown_caveat_kind:{cid}:{c['raw_caveat_kind']}")
        if c["severity"] == "unknown":
            missing_gate_count += 1
            reasons.append("unknown_caveat_severity")
            contradictions.append(f"unknown_caveat_severity:{cid}:{c['raw_severity']}")
        elif c["caveat_kind"] in MANDATORY_CAVEAT_KINDS and c["severity"] != "mandatory":
            blocked_caveat_ids.add(cid)
            refusals.append("caveat_severity_downgrade_refused")
            contradictions.append(f"caveat_severity_downgrade:{cid}:{c['caveat_kind']}:{c['severity']}")
        if _is_placeholder_text(c["caveat_text"]):
            blocked_caveat_ids.add(cid)
            caveat_stripped_count += 1
            refusals.append("stripped_caveat_placeholder_refused")
            contradictions.append(f"stripped_caveat_placeholder:{cid}")
        if c["recorded_at_utc"] is not None and as_of_dt is not None:
            c_dt = parse_iso_utc(c["recorded_at_utc"], "caveat.recorded_at_utc")
            if (c_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                future_record_count += 1
                refusals.append("future_record_refused")
                contradictions.append(f"future_caveat_timestamp:{cid}")
            elif (as_of_dt - c_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                stale_record_count += 1
                reasons.append("stale_caveat_record")
        elif c["recorded_at_utc"] is None:
            missing_gate_count += 1
            reasons.append("missing_caveat_timestamp")

    # 3. Audit observations (definition binding, regime window, exact unknown-cause nulling, caveat inseparability).
    obs_by_id: dict[str, dict[str, Any]] = {}
    obs_audit_by_id: dict[str, dict[str, Any]] = {}
    observation_audits: list[dict[str, Any]] = []

    for o in norm_obs:
        oid = o["observation_id"]
        red_mname, mhits = redact_identifiers(o["metric_name"])
        red_grain, ghits = redact_identifiers(o["grain"])
        if mhits or ghits:
            obs_blocked = True
            refusals.append("identifier_shaped_token_refused")
            if mhits:
                contradictions.append(f"identifier_shaped_metric_name:{','.join(mhits)}")
            if ghits:
                contradictions.append(f"identifier_shaped_grain:{','.join(ghits)}")
        if oid in obs_by_id:
            duplicate_observation_count += 1
            refusals.append("duplicate_observation_id_refused")
            contradictions.append(f"duplicate_observation_id:{oid}")
            continue
        obs_by_id[oid] = o

        obs_blocked = False
        obs_unknown = False
        obs_partial = False
        def_matched = False
        def_dig_ok = False
        regime_ok = False
        value_nulled = False
        null_reason: str | None = None
        derived_unknown_share_bps: int | None = None
        eff_threshold_bps = eff_policy["max_unknown_share_bps"]

        if o["recorded_at_utc"] is not None and as_of_dt is not None:
            o_dt = parse_iso_utc(o["recorded_at_utc"], "observation.recorded_at_utc")
            if (o_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                future_record_count += 1
                obs_blocked = True
                refusals.append("future_record_refused")
                contradictions.append(f"future_observation_timestamp:{oid}")
            elif (as_of_dt - o_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                stale_record_count += 1
                obs_unknown = True
                reasons.append("stale_observation_record")
        else:
            o_dt = None
            obs_unknown = True
            missing_gate_count += 1
            reasons.append("missing_observation_timestamp")

        defn = defs_by_id.get(o["definition_id"])
        if defn is None:
            obs_blocked = True
            refusals.append("missing_definition_binding_refused")
            contradictions.append(f"missing_definition_for_observation:{oid}")
        else:
            def_matched = True
            if defn["definition_id"] in blocked_def_ids:
                obs_blocked = True
                value_nulled = True
                null_reason = null_reason or "identifier_shaped_token_refused"
            if defn["definition_id"] in invalid_label_def_ids:
                obs_unknown = True
            if defn["definition_id"] in unbound_def_ids:
                obs_blocked = True
                refusals.append("definition_digest_unbound_refused")
                contradictions.append(f"observation_bound_to_unbound_definition:{oid}:{defn['definition_id']}")
            elif (
                o["metric_name"] != defn["metric_name"]
                or o["definition_digest"] != defn["definition_digest"]
                or o["grain"] != defn["grain"]
                or o["regime_id"] != defn["regime_id"]
            ):
                obs_blocked = True
                refusals.append("definition_binding_mismatch_refused")
                contradictions.append(f"definition_binding_mismatch:{oid}:{defn['definition_id']}")
            else:
                def_dig_ok = True

            # Probe #5: observation recorded before its definition record.
            if defn["recorded_at_utc"] is not None and o_dt is not None:
                def_dt = parse_iso_utc(defn["recorded_at_utc"], "definition.recorded_at_utc")
                if o_dt < def_dt:
                    obs_blocked = True
                    refusals.append("value_before_definition_refused")
                    contradictions.append(f"value_before_definition:{oid}:{defn['definition_id']}")

            if defn["max_unknown_share_bps"] is not None:
                eff_threshold_bps = min(eff_policy["max_unknown_share_bps"], defn["max_unknown_share_bps"])
            else:
                obs_unknown = True
                missing_gate_count += 1

            # Regime validity window check.
            ws = o["observed_window_start_utc"]
            we = o["observed_window_end_utc"]
            if defn["valid_from_utc"] is None or defn["valid_to_utc"] is None:
                obs_unknown = True
            elif ws is None or we is None:
                obs_unknown = True
                missing_gate_count += 1
                reasons.append("missing_observation_window")
                contradictions.append(f"missing_observation_window:{oid}")
            else:
                ws_dt = parse_iso_utc(ws, "observation.observed_window_start_utc")
                we_dt = parse_iso_utc(we, "observation.observed_window_end_utc")
                vf_dt = parse_iso_utc(defn["valid_from_utc"], "definition.valid_from_utc")
                vt_dt = parse_iso_utc(defn["valid_to_utc"], "definition.valid_to_utc")
                if ws_dt > we_dt:
                    obs_blocked = True
                    refusals.append("inverted_observation_window_refused")
                    contradictions.append(f"inverted_observation_window:{oid}")
                elif ws_dt < vf_dt or we_dt > vt_dt:
                    regime_mismatch_count += 1
                    obs_partial = True
                    is_partial_shape = True
                    value_nulled = True
                    null_reason = "regime_mismatch_outside_validity_window"
                    reasons.append("regime_mismatch_outside_validity_window")
                    contradictions.append(f"regime_mismatch:{oid}:{defn['regime_id']}")
                else:
                    regime_ok = True

        # Caveat binding & inseparability checks.
        attached_caveats: list[dict[str, str]] = []
        required_cids: set[str] = set()
        if defn is not None:
            required_cids |= set(defn["required_caveat_ids"])
            required_cids |= cav_ids_by_def.get(defn["definition_id"], set())
        obs_cids = set(o["caveat_ids"])

        if o["caveat_stripped"]:
            caveat_stripped_count += 1
            obs_blocked = True
            refusals.append("caveat_stripped_refused")
            contradictions.append(f"caveat_stripped:{oid}")
        if required_cids and not required_cids.issubset(obs_cids):
            caveat_stripped_count += 1
            obs_blocked = True
            refusals.append("missing_required_caveat_refused")
            contradictions.append(f"missing_required_caveat:{oid}")
        elif not obs_cids:
            obs_unknown = True
            missing_gate_count += 1
            reasons.append("observation_missing_caveats")
            contradictions.append(f"observation_missing_caveats:{oid}")

        for cid in sorted(obs_cids):
            crec = cavs_by_id.get(cid)
            if crec is None:
                obs_blocked = True
                refusals.append("unknown_caveat_id_refused")
                contradictions.append(f"unknown_caveat_id:{oid}:{cid}")
                continue
            if defn is not None and (
                crec["definition_id"] != defn["definition_id"]
                or crec["metric_name"] != defn["metric_name"]
                or crec["definition_digest"] != defn["definition_digest"]
                or crec["regime_id"] != defn["regime_id"]
            ):
                obs_blocked = True
                refusals.append("cross_metric_caveat_binding_refused")
                contradictions.append(f"cross_metric_caveat_binding:{oid}:{cid}")
                continue
            if crec["recorded_at_utc"] is not None and o_dt is not None:
                c_dt = parse_iso_utc(crec["recorded_at_utc"], "caveat.recorded_at_utc")
                if c_dt > o_dt:
                    obs_blocked = True
                    refusals.append("caveat_after_value_refused")
                    contradictions.append(f"caveat_after_value:{oid}:{cid}")
                    continue
            if cid in blocked_caveat_ids:
                obs_blocked = True
                value_nulled = True
                null_reason = null_reason or "blocked_caveat_violation"
                continue
            if _is_placeholder_text(crec["caveat_text"]) or crec["caveat_kind"] == "unknown" or crec["severity"] == "unknown":
                obs_blocked = True
                continue
            red_ctext, _ = redact_identifiers(crec["caveat_text"] or "")
            attached_caveats.append(
                {
                    "caveat_id": cid,
                    "caveat_kind": crec["caveat_kind"],
                    "severity": crec["severity"],
                    "caveat_text": red_ctext,
                    "definition_digest": crec["definition_digest"],
                    "regime_id": crec["regime_id"],
                }
            )

        caveat_bundle_digest = DIGEST_PREFIX + _sha256_hex(canonical_json(attached_caveats))

        # Value-presence and unit allowlist checks (Item 0.1 / 0.3).
        if not o["value_present"] and o["raw_value"] is not None:
            obs_blocked = True
            refusals.append("value_present_false_with_raw_value_refused")
            contradictions.append(f"value_present_false_with_raw_value:{oid}")
            value_nulled = True
            null_reason = null_reason or "value_present_false_with_raw_value"
        elif o["value_present"] and o["raw_value"] is None:
            obs_blocked = True
            refusals.append("value_present_true_without_raw_value_refused")
            contradictions.append(f"value_present_true_without_raw_value:{oid}")
            value_nulled = True
            null_reason = null_reason or "value_present_true_without_raw_value"

        if o["value_unit"] == "unknown":
            obs_unknown = True
            missing_gate_count += 1
            reasons.append("unknown_value_unit")
            contradictions.append(f"unknown_value_unit:{oid}:{o['raw_value_unit']}")
            value_nulled = True
            null_reason = null_reason or "unknown_value_unit"

        # Denominator & unknown-cause share exact integer math (probes #1, #2, #4).
        kc = o["known_count"]
        uc = o["unknown_cause_count"]
        dc = o["denominator_count"]
        dtr = o["declared_total_rows"]
        if dtr is None and _is_whole_scope(o["declared_scope"]):
            obs_unknown = True
            reasons.append("whole_scope_missing_denominator")
            contradictions.append(f"observation_whole_scope_missing_denominator:{oid}")
        elif dtr == 0:
            obs_unknown = True
            reasons.append("declared_total_rows_zero")
            contradictions.append(f"observation_declared_total_rows_zero:{oid}")

        if kc is None or uc is None or dc is None:
            obs_unknown = True
            missing_gate_count += 1
            reasons.append("missing_unknown_cause_denominator")
            contradictions.append(f"missing_unknown_cause_denominator:{oid}")
            value_nulled = True
            null_reason = null_reason or "missing_unknown_cause_denominator"
        elif dc == 0:
            obs_unknown = True
            reasons.append("zero_denominator")
            contradictions.append(f"zero_denominator:{oid}")
            value_nulled = True
            null_reason = null_reason or "zero_denominator"
        else:
            if uc > 0 and dc == kc:
                unknown_excluded_count += 1
                obs_blocked = True
                refusals.append("unknown_excluded_from_denominator_refused")
                contradictions.append(f"unknown_excluded_from_denominator:{oid}")
                value_nulled = True
                null_reason = null_reason or "unknown_excluded_from_denominator"
            elif kc + uc != dc:
                obs_partial = True
                is_partial_shape = True
                reasons.append("known_unknown_denominator_mismatch")
                contradictions.append(f"known_unknown_denominator_mismatch:{oid}:{kc}+{uc}!={dc}")
                value_nulled = True
                null_reason = null_reason or "known_unknown_denominator_mismatch"
            if dtr is not None and dtr != 0 and dtr != dc:
                obs_partial = True
                is_partial_shape = True
                reasons.append("declared_total_rows_mismatch")
                contradictions.append(f"declared_total_rows_mismatch:{oid}:{dtr}!={dc}")
            if o["computed_over_known_only"] and uc > 0:
                known_subset_whole_count += 1
                obs_blocked = True
                refusals.append("known_subset_presented_whole_refused")
                contradictions.append(f"known_subset_presented_whole:{oid}")
                value_nulled = True
                null_reason = null_reason or "known_subset_presented_whole"
            if kc == 0 and o["value_present"] and o["raw_value"] is not None:
                obs_blocked = True
                refusals.append("value_without_known_rows_refused")
                contradictions.append(f"value_without_known_rows:{oid}")
                value_nulled = True
                null_reason = null_reason or "value_without_known_rows"
            if kc < eff_policy["min_rows_for_value"] and o["value_present"]:
                obs_unknown = True
                reasons.append("below_min_rows_for_value")
                value_nulled = True
                null_reason = null_reason or "below_min_rows_for_value"
            if dc > 10 and kc == 1 and o["value_present"] and o["raw_value"] is not None:
                obs_unknown = True
                reasons.append("degenerate_supporting_count")
                contradictions.append(f"degenerate_supporting_count:{oid}:1/{dc}")
                value_nulled = True
                null_reason = null_reason or "degenerate_supporting_count"

            derived_unknown_share_bps = (uc * 10_000) // dc
            if o["claimed_unknown_share_bps"] is not None:
                if o["claimed_unknown_share_bps"] == 0 and uc > 0:
                    obs_blocked = True
                    refusals.append("zero_unknown_share_contradicts_unknown_rows_refused")
                    contradictions.append(f"zero_unknown_share_with_unknown_rows:{oid}:{uc}")
                    value_nulled = True
                    null_reason = null_reason or "zero_unknown_share_contradicts_unknown_rows"
                elif o["claimed_unknown_share_bps"] != derived_unknown_share_bps:
                    obs_blocked = True
                    refusals.append("unknown_share_claim_mismatch_refused")
                    contradictions.append(f"unknown_share_claim_mismatch:{oid}:{o['claimed_unknown_share_bps']}!={derived_unknown_share_bps}")
                    value_nulled = True
                    null_reason = null_reason or "unknown_share_claim_mismatch"

            # Re-derive value arithmetic from known_count / denominator_count (Item 0.1).
            if (
                o["value_present"]
                and o["raw_value"] is not None
                and o["value_unit"] in VALID_VALUE_UNITS
                and dc > 0
                and uc * 10_000 <= eff_threshold_bps * dc
            ):
                arith_ok, arith_detail = _check_value_arithmetic(
                    raw_value=o["raw_value"],
                    value_scale=o["value_scale"],
                    value_unit=o["value_unit"],
                    known_count=kc,
                    denominator_count=dc,
                )
                if not arith_ok:
                    obs_blocked = True
                    refusals.append("value_arithmetic_mismatch_refused")
                    contradictions.append(f"value_arithmetic_mismatch:{oid}:{arith_detail}")
                    value_nulled = True
                    null_reason = null_reason or "value_arithmetic_mismatch"

            # Exact overflow-free threshold comparison: unknown_cause_count * 10000 > eff_threshold_bps * denominator_count.
            if uc * 10_000 > eff_threshold_bps * dc:
                value_nulled = True
                null_reason = null_reason or "unknown_cause_share_exceeds_threshold"
                if o["declared_label"] is not None and _norm_key(o["declared_label"]) in ("complete", "verified", "clean"):
                    contradictions.append(f"favourable_label_contradicts_unknown_cause_nulling:{oid}")
            elif not o["value_present"] and o["raw_value"] is None:
                value_nulled = True
                null_reason = null_reason or "value_absent"

        if obs_blocked or obs_unknown or obs_partial:
            effective_value: int | None = None
            if not value_nulled:
                value_nulled = True
                null_reason = null_reason or ("blocked_violation" if obs_blocked else ("partial_incomplete" if obs_partial else "unknown_incomplete"))
        elif value_nulled:
            effective_value = None
        else:
            effective_value = o["raw_value"]

        if value_nulled:
            nulled_metric_count += 1

        if obs_blocked:
            o_status = "blocked"
        elif obs_unknown:
            o_status = "unknown"
        elif obs_partial:
            o_status = "partial"
        elif value_nulled and null_reason == "unknown_cause_share_exceeds_threshold":
            o_status = "nulled_honest"
        elif effective_value is not None and attached_caveats:
            o_status = "verified"
        else:
            o_status = "unknown"

        oa_item = {
            "observation_id": oid,
            "metric_name": red_mname,
            "definition_id": o["definition_id"],
            "definition_digest": o["definition_digest"],
            "regime_id": o["regime_id"],
            "grain": red_grain,
            "definition_matched": def_matched,
            "definition_digest_verified": def_dig_ok,
            "regime_window_ok": regime_ok,
            "unknown_cause_count": uc,
            "known_count": kc,
            "denominator_count": dc,
            "derived_unknown_share_bps": derived_unknown_share_bps,
            "effective_threshold_bps": eff_threshold_bps,
            "value_present": o["value_present"],
            "effective_value": effective_value,
            "value_scale": o["value_scale"],
            "value_unit": o["value_unit"],
            "value_nulled": value_nulled,
            "null_reason": null_reason,
            "attached_caveats": attached_caveats,
            "caveat_bundle_digest": caveat_bundle_digest,
            "observation_status": o_status,
            "absence_claimable": False,
        }
        observation_audits.append(oa_item)
        obs_audit_by_id[oid] = oa_item

    # 4. Audit aggregates (definition-drift merge block, regime-mix merge block, denominator probes).
    seen_agg_ids: set[str] = set()
    aggregate_audits: list[dict[str, Any]] = []
    for a in norm_aggs:
        aid = a["aggregate_id"]
        if aid in seen_agg_ids:
            refusals.append("duplicate_aggregate_id_refused")
            contradictions.append(f"duplicate_aggregate_id:{aid}")
            continue
        seen_agg_ids.add(aid)

        if a["recorded_at_utc"] is not None and as_of_dt is not None:
            a_dt = parse_iso_utc(a["recorded_at_utc"], "aggregate.recorded_at_utc")
            if (a_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                future_record_count += 1
                refusals.append("future_record_refused")
                contradictions.append(f"future_aggregate_timestamp:{aid}")
            elif (as_of_dt - a_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                stale_record_count += 1
                reasons.append("stale_aggregate_record")
        else:
            a_dt = None
            missing_gate_count += 1
            reasons.append("missing_aggregate_timestamp")

        seen_refs: set[str] = set()
        dup_refs = 0
        ghost_refs = 0
        digs: set[str] = set()
        regs: set[str] = set()
        agg_blocked = False
        agg_unknown = False
        agg_partial = False

        for oid in a["observation_ids"]:
            if oid in seen_refs:
                dup_refs += 1
                continue
            seen_refs.add(oid)
            orec = obs_by_id.get(oid)
            oa = obs_audit_by_id.get(oid)
            if orec is None or oa is None:
                ghost_refs += 1
                agg_blocked = True
                refusals.append("aggregate_ghost_observation_refused")
                contradictions.append(f"aggregate_ghost_observation:{aid}:{oid}")
                continue
            digs.add(orec["definition_digest"])
            regs.add(orec["regime_id"])
            if orec["recorded_at_utc"] is not None and a_dt is not None:
                o_dt = parse_iso_utc(orec["recorded_at_utc"], "observation.recorded_at_utc")
                if a_dt < o_dt:
                    agg_blocked = True
                    refusals.append("aggregate_before_observation_refused")
                    contradictions.append(f"aggregate_before_observation:{aid}:{oid}")
            if oa["observation_status"] == "blocked":
                agg_blocked = True
            elif oa["observation_status"] == "unknown":
                agg_unknown = True
            elif oa["observation_status"] == "partial":
                agg_partial = True

        included_count = len(seen_refs) - ghost_refs
        if dup_refs > 0:
            caveat_notes.append(f"aggregate_duplicate_obs_not_inflating:{aid}")
        if not seen_refs:
            agg_unknown = True
            reasons.append("empty_aggregate")

        drift_blocked = len(digs) > 1
        if drift_blocked:
            definition_drift_merge_count += 1
            agg_blocked = True
            refusals.append("definition_drift_merge_refused")
            contradictions.append(f"definition_drift_merge:{aid}:{len(digs)}")

        regime_mix_blocked = len(regs) > 1
        if regime_mix_blocked:
            regime_mix_merge_count += 1
            agg_blocked = True
            refusals.append("regime_mix_merge_refused")
            contradictions.append(f"regime_mix_merge:{aid}:{len(regs)}")

        dto = a["declared_total_observations"]
        if dto is not None:
            if dto == 0:
                agg_unknown = True
                reasons.append("aggregate_declared_total_zero")
                contradictions.append(f"aggregate_declared_total_zero:{aid}")
            elif dto != included_count:
                agg_partial = True
                is_partial_shape = True
                reasons.append("aggregate_declared_total_mismatch")
                contradictions.append(f"aggregate_declared_total_mismatch:{aid}:{dto}!={included_count}")
        elif _is_whole_scope(a["declared_scope"]):
            agg_unknown = True
            reasons.append("aggregate_whole_scope_missing_denominator")
            contradictions.append(f"aggregate_whole_scope_missing_denominator:{aid}")

        a_status = (
            "blocked"
            if agg_blocked
            else ("unknown" if agg_unknown else ("partial" if agg_partial else "verified"))
        )
        if agg_blocked:
            for oid in seen_refs:
                oa_ref = obs_audit_by_id.get(oid)
                if oa_ref is not None and oa_ref["observation_status"] == "verified":
                    if not oa_ref["value_nulled"]:
                        nulled_metric_count += 1
                    oa_ref["observation_status"] = "blocked"
                    oa_ref["effective_value"] = None
                    oa_ref["value_nulled"] = True
                    oa_ref["null_reason"] = oa_ref["null_reason"] or "blocked_by_aggregate_violation"
        aggregate_audits.append(
            {
                "aggregate_id": aid,
                "metric_name": redact_identifiers(a["metric_name"])[0],
                "included_observation_count": included_count,
                "duplicate_observation_ref_count": dup_refs,
                "ghost_observation_ref_count": ghost_refs,
                "distinct_definition_digest_count": len(digs),
                "distinct_regime_count": len(regs),
                "drift_merge_blocked": drift_blocked,
                "regime_mix_blocked": regime_mix_blocked,
                "aggregate_status": a_status,
                "absence_claimable": False,
            }
        )

    # 5. Top-level completeness-shape denominator check.
    distinct_metric_keys = sorted(distinct_metric_keys_set)
    if eff_decl_metrics is not None:
        if eff_decl_metrics == 0:
            reasons.append("declared_total_metrics_zero")
            contradictions.append("declared_total_metrics_zero_contradicts_completeness")
        elif eff_decl_metrics != len(distinct_metric_keys):
            is_partial_shape = True
            reasons.append("declared_total_metrics_mismatch")
            contradictions.append(f"declared_total_metrics_mismatch:{eff_decl_metrics}!={len(distinct_metric_keys)}")
    elif _is_whole_scope(eff_scope):
        reasons.append("whole_scope_missing_denominator")
        contradictions.append("whole_scope_missing_denominator")

    refusals_sorted = sorted(set(refusals))
    missing_core = eff_rid is None or eff_surf is None or eff_node is None or as_of_dt is None
    has_unknown_obs = any(oa["observation_status"] == "unknown" for oa in observation_audits)
    has_unknown_agg = any(aa["aggregate_status"] == "unknown" for aa in aggregate_audits)
    has_nulled_honest = any(oa["observation_status"] == "nulled_honest" for oa in observation_audits)
    has_verified_obs = any(oa["observation_status"] == "verified" for oa in observation_audits)
    decl_zero = eff_decl_metrics == 0 or "aggregate_declared_total_zero" in reasons or "declared_total_rows_zero" in reasons
    missing_whole = "whole_scope_missing_denominator" in reasons or "aggregate_whole_scope_missing_denominator" in reasons

    if refusals_sorted:
        verdict = "blocked_metric_violation"
        claim_blocked = True
        partial = True
        for oa in observation_audits:
            if oa["observation_status"] == "verified":
                if not oa["value_nulled"]:
                    nulled_metric_count += 1
                oa["observation_status"] = "blocked"
                oa["effective_value"] = None
                oa["value_nulled"] = True
                oa["null_reason"] = oa["null_reason"] or "blocked_by_evaluation_refusal"
    elif (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or decl_zero
        or missing_whole
        or has_unknown_obs
        or has_unknown_agg
        or not observation_audits
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
    elif is_partial_shape or any(oa["observation_status"] == "partial" for oa in observation_audits) or any(aa["aggregate_status"] == "partial" for aa in aggregate_audits):
        verdict = "metric_partial_incomplete"
        claim_blocked = True
        partial = True
    elif has_nulled_honest and not has_verified_obs:
        verdict = "metric_nulled_honest"
        claim_blocked = False
        partial = False
    elif has_verified_obs:
        verdict = "metric_caveated_verified"
        claim_blocked = False
        partial = False
    else:
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True

    if eff_lbl is not None:
        nl = _norm_key(eff_lbl)
        if nl in FAVOURABLE_LABELS and verdict not in ("metric_caveated_verified", "metric_nulled_honest"):
            contradictions.append(f"favourable_label_{nl}_contradicts_{verdict}")
        if is_stale and nl in ("live", "fresh", "complete"):
            contradictions.append(f"stale_metrics_presented_{nl}")

    denom = {
        "definition_record_count": len(norm_defs),
        "distinct_metric_key_count": len(distinct_metric_keys),
        "definition_drift_pair_count": definition_drift_pair_count,
        "caveat_record_count": len(norm_cavs),
        "observation_record_count": len(norm_obs),
        "unique_observation_count": len(obs_by_id),
        "duplicate_observation_count": duplicate_observation_count,
        "aggregate_record_count": len(norm_aggs),
        "unique_aggregate_count": len(seen_agg_ids),
        "nulled_metric_count": nulled_metric_count,
        "regime_mismatch_count": regime_mismatch_count,
        "caveat_stripped_count": caveat_stripped_count,
        "unknown_excluded_count": unknown_excluded_count,
        "known_subset_whole_count": known_subset_whole_count,
        "definition_drift_merge_count": definition_drift_merge_count,
        "regime_mix_merge_count": regime_mix_merge_count,
        "stale_record_count": stale_record_count,
        "future_record_count": future_record_count,
        "unsealed_record_count": unsealed_record_count,
        "missing_gate_count": missing_gate_count,
    }

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveat_notes_sorted = sorted(set(caveat_notes))

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="metric_caveat_semantics",
        candidate_verdict=verdict,
        records={"definitions": definitions, "caveats": caveats, "observations": observations, "aggregates": aggregates},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
        allowed_enum_values={
            "nulling_rule_label": VALID_NULLING_RULE_LABELS,
            "regime_rule_label": VALID_REGIME_RULE_LABELS,
            "caveat_kind": VALID_CAVEAT_KINDS,
        },
        descriptive_fields=frozenset({"caveat_text", "formula_spec"}),
    )
    if _rbg_lbl_red and type(declared_label) is str:
        declared_label = _rbg_safe_lbl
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
        "distinct_metric_keys": distinct_metric_keys,
        "observation_audits": observation_audits,
        "aggregate_audits": aggregate_audits,
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "declared_total_metrics": eff_decl_metrics,
        "refusals": refusals_sorted,
        "reasons": reasons_sorted,
        "contradictions": contradictions_sorted,
        "caveats": caveat_notes_sorted,
        "label_contradicts_shape": bool(contradictions_sorted),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(METRIC_CAVEAT_LIMITATIONS),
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
        raise MetricCaveatFailure("type_error", "report must be a mapping")
    unk = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unk:
        raise MetricCaveatFailure("unknown_key", f"Unknown key(s) in report: {unk}")
    miss = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if miss:
        raise MetricCaveatFailure("missing_report_fields", f"Evaluation report missing field(s): {miss}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise MetricCaveatFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "live_connectors_executed"):
        if report[must_false] is not False:
            raise MetricCaveatFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "offline_records_only",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise MetricCaveatFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise MetricCaveatFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise MetricCaveatFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise MetricCaveatFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise MetricCaveatFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise MetricCaveatFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise MetricCaveatFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise MetricCaveatFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise MetricCaveatFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise MetricCaveatFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    for bf in ("claim_blocked", "partial", "is_stale", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise MetricCaveatFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise MetricCaveatFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES and report["surface"] != "unknown":
        raise MetricCaveatFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise MetricCaveatFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise MetricCaveatFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)

    if denom["definition_record_count"] > eff_policy["max_definitions"]:
        raise MetricCaveatFailure("rederivation_mismatch", "definition_record_count exceeds policy.max_definitions")
    if denom["caveat_record_count"] > eff_policy["max_caveats"]:
        raise MetricCaveatFailure("rederivation_mismatch", "caveat_record_count exceeds policy.max_caveats")
    if denom["observation_record_count"] > eff_policy["max_observations"]:
        raise MetricCaveatFailure("rederivation_mismatch", "observation_record_count exceeds policy.max_observations")
    if denom["aggregate_record_count"] > eff_policy["max_aggregates"]:
        raise MetricCaveatFailure("rederivation_mismatch", "aggregate_record_count exceeds policy.max_aggregates")
    if denom["unique_observation_count"] > denom["observation_record_count"]:
        raise MetricCaveatFailure("rederivation_mismatch", "unique_observation_count exceeds observation_record_count")
    if len(report["distinct_metric_keys"]) != denom["distinct_metric_key_count"]:
        raise MetricCaveatFailure("rederivation_mismatch", "distinct_metric_keys disagrees with denominator")

    oa_list = report["observation_audits"]
    aa_list = report["aggregate_audits"]
    if not isinstance(oa_list, list) or not isinstance(aa_list, list):
        raise MetricCaveatFailure("type_error", "observation_audits/aggregate_audits must be lists")

    nulled_cnt = 0
    for oa in oa_list:
        if not isinstance(oa, Mapping) or set(oa.keys()) != REQUIRED_OBSERVATION_AUDIT_KEYS:
            raise MetricCaveatFailure("missing_report_fields", "observation_audit missing/unknown keys")
        if oa["absence_claimable"] is not False:
            raise MetricCaveatFailure("invariant_violation", "observation_audit.absence_claimable must be false")
        if oa["value_present"] is False and oa["effective_value"] is not None:
            raise MetricCaveatFailure("rederivation_mismatch", "value_present=false observation cannot carry effective_value")
        if oa["value_present"] is True and oa["value_nulled"] is False and oa["effective_value"] is None:
            raise MetricCaveatFailure("rederivation_mismatch", "non-nulled value_present=true observation must carry effective_value")
        if oa["value_nulled"] is True:
            nulled_cnt += 1
            if oa["effective_value"] is not None:
                raise MetricCaveatFailure("rederivation_mismatch", "nulled observation must have effective_value=null")
        for cv in oa["attached_caveats"]:
            if not isinstance(cv, Mapping) or set(cv.keys()) != REQUIRED_ATTACHED_CAVEAT_KEYS:
                raise MetricCaveatFailure("missing_report_fields", "attached_caveat missing/unknown keys")
            if _is_placeholder_text(cv["caveat_text"]):
                raise MetricCaveatFailure("rederivation_mismatch", "placeholder caveat text cannot be attached")
            if cv["caveat_kind"] in MANDATORY_CAVEAT_KINDS and cv["severity"] != "mandatory":
                raise MetricCaveatFailure("rederivation_mismatch", "mandatory caveat kind cannot be downgraded to advisory")
        if oa["observation_status"] == "verified":
            if not (
                oa["definition_matched"] is True
                and oa["definition_digest_verified"] is True
                and oa["regime_window_ok"] is True
                and oa["value_present"] is True
                and oa["value_unit"] in VALID_VALUE_UNITS
                and oa["value_nulled"] is False
                and oa["effective_value"] is not None
                and len(oa["attached_caveats"]) > 0
                and oa["known_count"] is not None
                and oa["denominator_count"] is not None
                and oa["denominator_count"] > 0
                and oa["unknown_cause_count"] is not None
                and oa["unknown_cause_count"] * 10_000 <= oa["effective_threshold_bps"] * oa["denominator_count"]
            ):
                raise MetricCaveatFailure("rederivation_mismatch", "verified observation_audit missing required evidence")
            arith_ok, arith_detail = _check_value_arithmetic(
                raw_value=oa["effective_value"],
                value_scale=oa["value_scale"],
                value_unit=oa["value_unit"],
                known_count=oa["known_count"],
                denominator_count=oa["denominator_count"],
            )
            if not arith_ok:
                raise MetricCaveatFailure("rederivation_mismatch", f"verified observation value arithmetic mismatch: {arith_detail}")
        if oa["observation_status"] == "nulled_honest":
            if not (
                oa["value_nulled"] is True
                and oa["effective_value"] is None
                and oa["null_reason"] == "unknown_cause_share_exceeds_threshold"
                and oa["definition_digest_verified"] is True
                and len(oa["attached_caveats"]) > 0
            ):
                raise MetricCaveatFailure("rederivation_mismatch", "nulled_honest observation_audit invariants violated")

    if len(oa_list) != denom["unique_observation_count"]:
        raise MetricCaveatFailure("rederivation_mismatch", "observation_audits count disagrees with denominator")
    if nulled_cnt != denom["nulled_metric_count"]:
        raise MetricCaveatFailure("rederivation_mismatch", "nulled_metric_count disagrees with observation_audits")

    drift_cnt = 0
    reg_mix_cnt = 0
    for aa in aa_list:
        if not isinstance(aa, Mapping) or set(aa.keys()) != REQUIRED_AGGREGATE_AUDIT_KEYS:
            raise MetricCaveatFailure("missing_report_fields", "aggregate_audit missing/unknown keys")
        if aa["absence_claimable"] is not False:
            raise MetricCaveatFailure("invariant_violation", "aggregate_audit.absence_claimable must be false")
        if aa["drift_merge_blocked"] is True:
            drift_cnt += 1
        if aa["regime_mix_blocked"] is True:
            reg_mix_cnt += 1
    if len(aa_list) != denom["unique_aggregate_count"]:
        raise MetricCaveatFailure("rederivation_mismatch", "aggregate_audits count disagrees with denominator")
    if drift_cnt != denom["definition_drift_merge_count"] or reg_mix_cnt != denom["regime_mix_merge_count"]:
        raise MetricCaveatFailure("rederivation_mismatch", "aggregate drift/regime counts disagree with denominator")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise MetricCaveatFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    leaks = _scan_report_for_unmasked_identifiers(report)
    if leaks:
        raise MetricCaveatFailure("unmasked_identifier_leak", f"Unmasked identifier(s) in report: {leaks}")

    whole_missing = _is_whole_scope(report["declared_scope"]) and (
        report["declared_total_metrics"] is None or report["declared_total_metrics"] == 0
    )

    if verdict in ("metric_caveated_verified", "metric_nulled_honest"):
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["is_stale"] is not False
            or report["surface"] not in VALID_SURFACES
            or report["as_of_utc"] is None
            or report["refusals"]
            or whole_missing
            or denom["caveat_stripped_count"] > 0
            or denom["unknown_excluded_count"] > 0
            or denom["known_subset_whole_count"] > 0
            or denom["definition_drift_merge_count"] > 0
            or denom["regime_mix_merge_count"] > 0
            or denom["regime_mismatch_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["future_record_count"] > 0
            or not oa_list
            or any(oa["observation_status"] not in ("verified", "nulled_honest") for oa in oa_list)
            or any(aa["aggregate_status"] != "verified" for aa in aa_list)
            or (
                report["declared_total_metrics"] is not None
                and report["declared_total_metrics"] != denom["distinct_metric_key_count"]
            )
            or (verdict == "metric_caveated_verified" and not any(oa["observation_status"] == "verified" for oa in oa_list))
            or (verdict == "metric_nulled_honest" and not any(oa["observation_status"] == "nulled_honest" for oa in oa_list))
        ):
            raise MetricCaveatFailure("rederivation_mismatch", f"{verdict} invariants violated")
    elif report["claim_blocked"] is not True or report["partial"] is not True:
        raise MetricCaveatFailure("rederivation_mismatch", f"verdict {verdict!r} must set claim_blocked=true and partial=true")
    if verdict == "blocked_metric_violation":
        if any(oa["observation_status"] == "verified" or (oa["effective_value"] is not None) for oa in oa_list):
            raise MetricCaveatFailure("rederivation_mismatch", "blocked_metric_violation cannot retain verified observation carrying effective_value")


def verify_metric_caveat_semantics(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    definitions: Sequence[Mapping[str, Any]] | None = None,
    caveats: Sequence[Mapping[str, Any]] | None = None,
    observations: Sequence[Mapping[str, Any]] | None = None,
    aggregates: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    declared_total_metrics: int | None = None,
) -> dict[str, Any]:
    """Verify seal, cross-checks, and source re-derivation when source records are supplied."""
    _verify_report_internal_consistency(report)
    if definitions is None and caveats is None and observations is None and aggregates is None:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise MetricCaveatFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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
    expected = evaluate_metric_caveat_semantics(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        definitions=definitions,
        caveats=caveats,
        observations=observations,
        aggregates=aggregates,
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
        declared_total_metrics=declared_total_metrics if declared_total_metrics is not None else report["declared_total_metrics"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise MetricCaveatFailure(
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
            raise MetricCaveatFailure("type_error", "verify_source must be a mapping")
        v = verify_metric_caveat_semantics(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_metric_caveat_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples with caveats inseparable."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"metric_caveat_semantics:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "mcs_run_id", str(report["run_id"]))
    _add(subj, "mcs_surface", str(report["surface"]))
    _add(subj, "mcs_verdict", str(report["verdict"]))
    _add(subj, "mcs_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "mcs_partial", str(bool(report["partial"])).lower())
    _add(subj, "mcs_live_connectors_executed", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"mcs_{k}", str(d[k]))
    for oa in report["observation_audits"]:
        osj = f"{subj}:obs:{oa['observation_id']}"
        _add(osj, "mcs_metric_name", str(oa["metric_name"]))
        _add(osj, "mcs_definition_digest", str(oa["definition_digest"]))
        _add(osj, "mcs_regime_id", str(oa["regime_id"]))
        _add(osj, "mcs_observation_status", str(oa["observation_status"]))
        _add(osj, "mcs_value_nulled", str(bool(oa["value_nulled"])).lower())
        _add(osj, "mcs_effective_value", "null" if oa["effective_value"] is None else str(oa["effective_value"]))
        if oa["null_reason"] is not None:
            _add(osj, "mcs_null_reason", str(oa["null_reason"]))
        if oa["derived_unknown_share_bps"] is not None:
            _add(osj, "mcs_unknown_share_bps", str(oa["derived_unknown_share_bps"]))
        _add(osj, "mcs_caveat_bundle_digest", str(oa["caveat_bundle_digest"]))
        for cv in oa["attached_caveats"]:
            _add(osj, "mcs_caveat_id", str(cv["caveat_id"]))
            _add(osj, "mcs_caveat_text", str(cv["caveat_text"]))
        _add(osj, "mcs_obs_absence_claimable", "false")
    for aa in report["aggregate_audits"]:
        asj = f"{subj}:agg:{aa['aggregate_id']}"
        _add(asj, "mcs_aggregate_status", str(aa["aggregate_status"]))
        _add(asj, "mcs_drift_merge_blocked", str(bool(aa["drift_merge_blocked"])).lower())
        _add(asj, "mcs_regime_mix_blocked", str(bool(aa["regime_mix_blocked"])).lower())
        _add(asj, "mcs_agg_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "mcs_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "mcs_contradiction", str(c))
    _add(subj, "mcs_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "mcs_export_verification", export_verification)
    _add(subj, "mcs_absence_claimable", "false")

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
    # Value + caveat remain strictly inseparable on every projection surface.
    caveated_values = [
        {
            "observation_id": oa["observation_id"],
            "metric_name": oa["metric_name"],
            "definition_digest": oa["definition_digest"],
            "regime_id": oa["regime_id"],
            "effective_value": oa["effective_value"],
            "value_scale": oa["value_scale"],
            "value_unit": oa["value_unit"],
            "value_nulled": oa["value_nulled"],
            "null_reason": oa["null_reason"],
            "derived_unknown_share_bps": oa["derived_unknown_share_bps"],
            "attached_caveats": list(oa["attached_caveats"]),
            "caveat_bundle_digest": oa["caveat_bundle_digest"],
            "observation_status": oa["observation_status"],
            "absence_claimable": False,
        }
        for oa in report["observation_audits"]
    ]
    return {
        "surface": surface_name,
        "run_id": report["run_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "claim_blocked": report["claim_blocked"],
        "partial": report["partial"],
        "is_stale": report["is_stale"],
        "caveated_values": caveated_values,
        "aggregate_audits": list(report["aggregate_audits"]),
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
    proj["metrics_usable"] = report["verdict"] == "metric_caveated_verified" and not report["claim_blocked"]
    proj["nulled_honest"] = report["verdict"] == "metric_nulled_honest"
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="model_gateway", verify_source=verify_source)
    proj["metric_safe_to_serve"] = (
        report["verdict"] in ("metric_caveated_verified", "metric_nulled_honest") and not report["claim_blocked"]
    )
    proj["must_include_caveats"] = True
    proj["must_state_null_reason"] = report["denominator"]["nulled_metric_count"] > 0
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["caveat_stripped_count"] = report["denominator"]["caveat_stripped_count"]
    proj["unknown_excluded_count"] = report["denominator"]["unknown_excluded_count"]
    proj["known_subset_whole_count"] = report["denominator"]["known_subset_whole_count"]
    proj["definition_drift_merge_count"] = report["denominator"]["definition_drift_merge_count"]
    proj["regime_mix_merge_count"] = report["denominator"]["regime_mix_merge_count"]
    proj["regime_mismatch_count"] = report["denominator"]["regime_mismatch_count"]
    proj["nulled_metric_count"] = report["denominator"]["nulled_metric_count"]
    return proj
