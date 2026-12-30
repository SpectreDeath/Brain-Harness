"""Pure-stdlib checkpointed bounded stream ingest and exactly-once claim auditor (Medallion #8).

Original pure-stdlib implementation inspired by the *concept* of Spark Structured
Streaming ``availableNow`` bounded triggers, checkpoint offsets in landing
storage, and auditing Kafka->Bronze exactly-once claims
(``medallion-mining-2026-12-27.md`` #8; no code copied, no
Spark/Presto/Kafka/Iceberg/Flink/watsonx stack adopted, no live connectors or
streams executed; manifests parsed strictly as inert JSON data and never
executed):

- **Bounded trigger verification**: requires an allowlisted bounded trigger mode
  (``available_now``, ``bounded_batch``, ``bounded_microbatch``) carrying
  explicit bound shape (snapshot UTC timestamp and/or bounded
  ``max_messages_bound`` / ``max_duration_seconds_bound`` within policy
  ceilings). Unbounded modes or label-only bounded claims are flagged or
  refused, never read as bounded.
- **Per-partition offset & retention auditing**: checks ``offset_before``,
  ``offset_after``, ``earliest_available_offset``, ``latest_available_offset``,
  and ``messages_read`` per unique partition. Derives gaps and duplicates from
  ``offset_after - offset_before`` vs ``messages_read`` (never trusts supplied
  zero counts). Retention/offset expiry during pause makes the gap ``unknown``
  on resume, never silently skipped.
- **Checkpoint integrity & lineage**: recomputes ``checkpoint_digest`` from
  canonical ``(source_id, partition_offsets)``. Detects checkpoint regression
  or replay against ``prior_after`` checkpoint (named as replay, never fresh
  progress), cross-source / cross-partition digest mismatch, checkpoint ahead
  of written sink data, and checkpoint-after recorded before sink writes.
- **Idempotent sink evidence**: label-only claims (``idempotent_claimed=true``
  with no key schema, digest, allowlisted mode, or non-degenerate unique key
  count) are refused. Enforces ``messages_read == messages_written +
  messages_quarantined`` and quarantine accounting when failures are present.
- **Completeness-shape probes**: whole-scope / exactly-once claims require
  declared partition and expected-message denominators matching unique present
  counts in both directions; duplicates never inflate counts.
- **Policy floors**: unknown keys block at every level; ``null`` policy
  resolves strictly to bounded ``DEFAULT_POLICY``; strict types throughout
  (rejecting string-bools, bool-as-int, float/NaN/Infinity, negative/zero/huge
  bounds, invalid/future timestamps).
- **Unkeyed SHA-256 seals** (``csipl:`` / ``csick:`` / ``csipo:`` / ``csisb:`` /
  ``csirn:`` / ``csiev:``) are tamper-evident checksums, not keyed cryptographic
  signatures. Verifier, KG export, and projections cross-check internal
  consistency (explicitly labeled ``seal_and_shape_only_not_source_rederived``
  when no source records are supplied) and fully re-derive when source records
  are supplied.
- ``absence_claimable`` is strictly ``False`` on every verdict, record, audit,
  projection, and KG triple; unknown is never safe, absent, unrestricted, or
  complete.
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

POLICY_SCHEMA = "checkpointed_stream_ingest.policy/1"
CHECKPOINT_SCHEMA = "checkpointed_stream_ingest.checkpoint/1"
PARTITION_OFFSET_SCHEMA = "checkpointed_stream_ingest.partition_offset/1"
SINK_BATCH_SCHEMA = "checkpointed_stream_ingest.sink_batch/1"
RUN_SCHEMA = "checkpointed_stream_ingest.run/1"
EVALUATION_SCHEMA = "checkpointed_stream_ingest.evaluation/1"
KG_TRIPLES_SCHEMA = "checkpointed_stream_ingest.kg_triples/1"

POLICY_SEAL_PREFIX = "csipl:"
CHECKPOINT_SEAL_PREFIX = "csick:"
PARTITION_SEAL_PREFIX = "csipo:"
SINK_SEAL_PREFIX = "csisb:"
RUN_SEAL_PREFIX = "csirn:"
EVAL_SEAL_PREFIX = "csiev:"
DIGEST_PREFIX = "sha256:"

WIRED_SURFACES: tuple[str, ...] = (
    "portal_hub",
    "model_gateway",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_kafka_stream_consumer",
    "live_spark_available_now_trigger",
    "live_checkpoint_object_store",
    "live_iceberg_bronze_sink",
    "live_schema_registry_client",
)

VALID_CHECKPOINT_ROLES: frozenset[str] = frozenset({"prior_after", "before", "after"})
BOUNDED_TRIGGER_MODES: frozenset[str] = frozenset({"available_now", "bounded_batch", "bounded_microbatch"})
UNBOUNDED_TRIGGER_MODES: frozenset[str] = frozenset(
    {"continuous", "unbounded", "streaming_unbounded", "processing_time_unbounded"}
)
VALID_IDEMPOTENCY_MODES: frozenset[str] = frozenset(
    {"deterministic_key_upsert", "dedup_table_atomic", "append_only_with_key_digest"}
)
VALID_DELIVERY_GUARANTEES: frozenset[str] = frozenset({"exactly_once", "at_least_once", "best_effort"})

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
        "yes",
        "no",
        "true",
        "false",
    }
)

DEGENERATE_SCHEMA_TOKENS: frozenset[str] = frozenset(
    {
        "todo",
        "tbd",
        "fixme",
        "xxx",
        "placeholder",
        "lorem",
        "ipsum",
        "dummy",
        "temp",
        "stub",
        "fake",
        "changeme",
        "replaceme",
        "wip",
        "hack",
        "none",
        "null",
        "nil",
        "na",
        "skip",
        "skipped",
        "omit",
        "omitted",
        "blank",
        "empty",
    }
)

VERDICTS: frozenset[str] = frozenset(
    {
        "exactly_once_verified",
        "at_least_once_partial",
        "unknown_incomplete",
        "blocked_ingest_violation",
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
        "bounded",
        "idempotent",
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
        "allpartitions",
        "allrows",
        "allsources",
        "allrecords",
        "allmessages",
        "catalog",
        "wholecatalog",
        "fleet",
        "fleetwide",
        "totality",
        "total",
        "complete",
        "full",
        "whole",
        "entire",
        "everything",
    }
)

STREAM_INGEST_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (csipl:/csick:/csipo:/csisb:/csirn:/csiev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Run records, checkpoint offsets, partition counts, and sink-batch key digests are offline provenance claims, not live broker/object-store/lakehouse attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, audit, projection, and KG triple; unknown is never safe, absent, unrestricted, or complete.",
    "Pure-stdlib offline evaluator only (manifests parsed as inert JSON data, never executed); live_kafka_stream_consumer, live_spark_available_now_trigger, live_checkpoint_object_store, live_iceberg_bronze_sink, and live_schema_registry_client are de-scoped pending a separate bounds decision.",
    "No Spark, Presto/Trino, Kafka, Iceberg, Flink, Delta Lake, or watsonx dependency or code is adopted; availableNow bounded stream-ingest auditing is implemented purely as offline integer-checked receipts.",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived. Internal cross-checks verify denominator consistency against per-partition and per-sink audits, policy bounds, and verdict invariants; within policy bounds, a self-consistently re-sealed no-source forgery with swapped valid-format IDs or omitted raw records cannot be distinguished without source records (source re-derivation rejects all of them).",
    "Identifier-shaped tokens (emails, user@host, extended-TLD hostnames, /home/<user>/, /Users/<user>/, Windows user paths, URLs, MACs, UUIDs, SSNs, phones, IPs) in source IDs, partition IDs, sink key schemas, or labels are refused (identifier_shaped_token_refused) and redacted across report, KG triples, and projections.",
    "max_partitions is bounded to [1, 256], max_messages_per_run to [1, 10000000], max_run_duration_seconds to [1, 86400], max_records_per_section to [1, 512], max_record_age_seconds to [60, 604800], min_messages_for_sink_uniqueness to [2, 1000000]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_SHA256_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^csipl:[0-9a-f]{64}$")
_CHECKPOINT_SEAL_RX = re.compile(r"^csick:[0-9a-f]{64}$")
_PARTITION_SEAL_RX = re.compile(r"^csipo:[0-9a-f]{64}$")
_SINK_SEAL_RX = re.compile(r"^csisb:[0-9a-f]{64}$")
_RUN_SEAL_RX = re.compile(r"^csirn:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^csiev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

_OWN_SEAL_RX = re.compile(r"^(?:csipl|csick|csipo|csisb|csirn|csiev|sha256):[0-9a-f]{64}$")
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
MAX_PARTITIONS_FLOOR = 1
MAX_PARTITIONS_CEILING = 256
MAX_MESSAGES_FLOOR = 1
MAX_MESSAGES_CEILING = 10_000_000
MAX_RUN_DURATION_FLOOR = 1
MAX_RUN_DURATION_CEILING = 86_400
MAX_RECORDS_FLOOR = 1
MAX_RECORDS_CEILING = 512
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 604_800
MIN_SINK_UNIQUENESS_FLOOR = 2
MIN_SINK_UNIQUENESS_CEILING = 1_000_000
MAX_OFFSET_CEILING = 1_000_000_000_000

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_unbounded_trigger",
    "allow_offset_gap",
    "allow_duplicate_delivery",
    "allow_checkpoint_regression",
    "allow_checkpoint_ahead_of_sink",
    "allow_expired_offset_skip",
    "allow_label_only_idempotency",
    "allow_partial_partition_as_whole",
    "allow_unsealed_record",
    "skip_checkpoint_binding",
    "skip_verification",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_unbounded_trigger": False,
    "allow_offset_gap": False,
    "allow_duplicate_delivery": False,
    "allow_checkpoint_regression": False,
    "allow_checkpoint_ahead_of_sink": False,
    "allow_expired_offset_skip": False,
    "allow_label_only_idempotency": False,
    "allow_partial_partition_as_whole": False,
    "allow_unsealed_record": False,
    "skip_checkpoint_binding": False,
    "skip_verification": False,
    "trust_label": False,
    "max_partitions": 64,
    "max_messages_per_run": 100_000,
    "max_run_duration_seconds": 3_600,
    "max_records_per_section": 128,
    "max_record_age_seconds": 86_400,
    "min_messages_for_sink_uniqueness": 2,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_CHECKPOINT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "checkpoint_id",
        "role",
        "source_id",
        "run_id",
        "partition_offsets",
        "declared_total_partitions",
        "checkpoint_digest",
        "recorded_at_utc",
        "checkpoint_seal",
    }
)
ALLOWED_CHECKPOINT_KEYS: frozenset[str] = REQUIRED_CHECKPOINT_KEYS | frozenset({"declared_label"})

REQUIRED_PARTITION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "entry_id",
        "run_id",
        "source_id",
        "partition_id",
        "offset_before",
        "offset_after",
        "earliest_available_offset",
        "latest_available_offset",
        "messages_read",
        "messages_written",
        "messages_quarantined",
        "gap_count",
        "duplicate_count",
        "expired_offset_count",
        "recorded_at_utc",
        "partition_seal",
    }
)
ALLOWED_PARTITION_KEYS: frozenset[str] = REQUIRED_PARTITION_KEYS | frozenset({"declared_label"})

REQUIRED_SINK_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "sink_batch_id",
        "run_id",
        "source_id",
        "idempotency_mode",
        "idempotent_claimed",
        "sink_key_schema",
        "sink_key_digest",
        "unique_sink_key_count",
        "messages_written",
        "messages_quarantined",
        "failure_count",
        "write_completed_at_utc",
        "recorded_at_utc",
        "sink_seal",
    }
)
ALLOWED_SINK_KEYS: frozenset[str] = REQUIRED_SINK_KEYS | frozenset({"declared_label"})

REQUIRED_RUN_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "source_id",
        "trigger_mode",
        "trigger_label_claimed_bounded",
        "max_messages_bound",
        "max_duration_seconds_bound",
        "available_now_snapshot_utc",
        "claimed_delivery_guarantee",
        "declared_scope",
        "declared_total_partitions",
        "declared_expected_messages",
        "declared_messages_read",
        "declared_messages_written",
        "declared_messages_quarantined",
        "declared_gap_count",
        "declared_duplicate_count",
        "run_started_at_utc",
        "run_stopped_at_utc",
        "recorded_at_utc",
        "run_seal",
    }
)
ALLOWED_RUN_KEYS: frozenset[str] = REQUIRED_RUN_KEYS | frozenset({"declared_label"})

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "checkpoint_record_count",
        "partition_record_count",
        "unique_partition_count",
        "duplicate_partition_record_count",
        "declared_total_partitions",
        "sink_batch_record_count",
        "unique_sink_batch_count",
        "duplicate_sink_batch_record_count",
        "messages_read",
        "messages_written",
        "messages_quarantined",
        "offset_span_total",
        "gap_count",
        "duplicate_count",
        "expired_offset_count",
        "regression_count",
        "checkpoint_ahead_count",
        "stale_record_count",
        "future_record_count",
        "unsealed_record_count",
        "missing_gate_count",
    }
)

REQUIRED_PARTITION_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "entry_id",
        "partition_id",
        "offset_before",
        "offset_after",
        "offset_span",
        "earliest_available_offset",
        "latest_available_offset",
        "messages_read",
        "messages_written",
        "messages_quarantined",
        "derived_gap_count",
        "derived_duplicate_count",
        "derived_expired_offset_count",
        "expired_offset_gap_unknown",
        "regression_detected",
        "ahead_of_sink_detected",
        "partition_status",
        "absence_claimable",
    }
)

REQUIRED_SINK_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "sink_batch_id",
        "idempotency_mode",
        "idempotent_claimed",
        "sink_key_schema",
        "sink_key_digest_present",
        "unique_sink_key_count",
        "messages_written",
        "messages_quarantined",
        "failure_count",
        "write_completed_at_utc",
        "sink_status",
        "absence_claimable",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "source_id",
        "as_of_utc",
        "policy",
        "policy_hash",
        "verdict",
        "derived_delivery_guarantee",
        "claimed_delivery_guarantee",
        "claim_blocked",
        "partial",
        "replay_detected",
        "is_stale",
        "trigger_mode",
        "trigger_bounded",
        "idempotent_sink_verified",
        "prior_checkpoint_digest",
        "checkpoint_before_digest",
        "checkpoint_after_digest",
        "partition_audits",
        "sink_audits",
        "denominator",
        "declared_label",
        "declared_scope",
        "declared_total_partitions",
        "declared_expected_messages",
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


class StreamIngestFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_checkpoint_digest(
    *,
    source_id: str,
    partition_offsets: Mapping[str, int],
) -> str:
    body = {
        "source_id": source_id,
        "partition_offsets": {k: partition_offsets[k] for k in sorted(partition_offsets.keys())},
    }
    return DIGEST_PREFIX + _sha256_hex(canonical_json(body))


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise StreamIngestFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_nonfinite(token: str) -> Any:
    raise StreamIngestFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw: str) -> Any:
    if not isinstance(raw, str):
        raise StreamIngestFailure("type_error", "JSON input must be a str")
    if len(raw.encode("utf-8")) > MAX_JSON_BYTES:
        raise StreamIngestFailure("out_of_bounds", f"JSON exceeds {MAX_JSON_BYTES} bytes")
    try:
        return json.loads(raw, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_nonfinite)
    except StreamIngestFailure:
        raise
    except (ValueError, RecursionError) as exc:
        raise StreamIngestFailure("invalid_json", f"Invalid JSON payload: {exc}") from exc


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
    return _norm_key(stripped) in PLACEHOLDER_TEXT_TOKENS


def _is_valid_sink_key_schema(text: str | None) -> bool:
    if _is_placeholder_text(text):
        return False
    assert text is not None
    stripped = text.strip()
    if len(stripped) < 3:
        return False
    if sum(1 for ch in stripped if ch.isascii() and ch.isalpha()) < 2:
        return False
    alnum = re.sub(r"[^a-zA-Z0-9]", "", stripped).lower()
    if len(set(alnum)) < 2:
        return False
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", stripped.lower()) if tok]
    if not tokens or any(tok in DEGENERATE_SCHEMA_TOKENS for tok in tokens):
        return False
    return True


def _is_degenerate_sha256(digest: str | None) -> bool:
    if digest is None or not _SHA256_DIGEST_RX.match(digest):
        return True
    hx = digest.split(":", 1)[1]
    if len(set(hx)) < 4:
        return True
    if any(hx == hx[:p] * (64 // p) for p in (1, 2, 4, 8)):
        return True
    return False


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
        raise StreamIngestFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int | None = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        if isinstance(val, float) and not math.isfinite(val):
            raise StreamIngestFailure("non_finite_constant", f"{field} must be finite strict int")
        raise StreamIngestFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise StreamIngestFailure("out_of_bounds", f"{field}={val} below floor {lo}")
    if hi is not None and val > hi:
        raise StreamIngestFailure("out_of_bounds", f"{field}={val} exceeds ceiling {hi}")
    return val


def _check_opt_int(val: Any, field: str, *, lo: int = 0, hi: int | None = MAX_OFFSET_CEILING) -> int | None:
    if val is None:
        return None
    return _require_strict_int(val, field, lo=lo, hi=hi)


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise StreamIngestFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if not _SAFE_ID_RX.match(val):
        raise StreamIngestFailure("invalid_id", f"{field} failed clean ASCII id check: {val!r}")
    return val


def _check_opt_text(val: Any, field: str, *, max_len: int = 256, allow_empty: bool = False) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise StreamIngestFailure("type_error", f"{field} must be str or null")
    if len(val) > max_len or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise StreamIngestFailure("invalid_text", f"{field} must be bounded printable ASCII")
    if not allow_empty and not val.strip():
        raise StreamIngestFailure("invalid_text", f"{field} cannot be blank/whitespace")
    return val.strip()


def _check_opt_sha256(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise StreamIngestFailure("type_error", f"{field} must be str or null")
    if not _SHA256_DIGEST_RX.match(val):
        raise StreamIngestFailure("invalid_digest", f"{field} must match sha256:<64 hex>")
    return val


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise StreamIngestFailure("invalid_timestamp", f"{field} must match YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise StreamIngestFailure("invalid_timestamp", f"{field} invalid calendar timestamp: {val!r}") from exc


def _check_partition_offsets_map(val: Any, field: str, *, max_partitions: int = MAX_PARTITIONS_CEILING) -> dict[str, int] | None:
    if val is None:
        return None
    if not isinstance(val, Mapping):
        raise StreamIngestFailure("type_error", f"{field} must be a mapping or null")
    if len(val) > max_partitions:
        raise StreamIngestFailure("out_of_bounds", f"{field} exceeds max_partitions={max_partitions}")
    out: dict[str, int] = {}
    for k, v in sorted(val.items()):
        pid = _check_clean_id(k, f"{field}.key")
        out[pid] = _require_strict_int(v, f"{field}[{pid}]", lo=0, hi=MAX_OFFSET_CEILING)
    return out


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize policy; ``None`` resolves strictly to bounded ``DEFAULT_POLICY``."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise StreamIngestFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise StreamIngestFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise StreamIngestFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise StreamIngestFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
    for fk in POLICY_FLOOR_FLAG_KEYS:
        if fk in policy:
            if policy[fk] is None:
                raise StreamIngestFailure("null_policy_field", f"policy.{fk} cannot be null")
            bv = _require_strict_bool(policy[fk], f"policy.{fk}")
            if bv is not False:
                raise StreamIngestFailure("policy_floor_violation", f"policy.{fk} cannot be weakened to true")
            out[fk] = False
    bounds_spec = (
        ("max_partitions", MAX_PARTITIONS_FLOOR, MAX_PARTITIONS_CEILING),
        ("max_messages_per_run", MAX_MESSAGES_FLOOR, MAX_MESSAGES_CEILING),
        ("max_run_duration_seconds", MAX_RUN_DURATION_FLOOR, MAX_RUN_DURATION_CEILING),
        ("max_records_per_section", MAX_RECORDS_FLOOR, MAX_RECORDS_CEILING),
        ("max_record_age_seconds", MAX_RECORD_AGE_FLOOR, MAX_RECORD_AGE_CEILING),
        ("min_messages_for_sink_uniqueness", MIN_SINK_UNIQUENESS_FLOOR, MIN_SINK_UNIQUENESS_CEILING),
    )
    for key, lo, hi in bounds_spec:
        if key in policy:
            if policy[key] is None:
                raise StreamIngestFailure("null_policy_field", f"policy.{key} cannot be null")
            out[key] = _require_strict_int(policy[key], f"policy.{key}", lo=lo, hi=hi)
    return out


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def compute_checkpoint_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "checkpoint_seal"}
    return CHECKPOINT_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_partition_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "partition_seal"}
    return PARTITION_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_sink_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "sink_seal"}
    return SINK_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_run_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "run_seal"}
    return RUN_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_evaluation_seal(rep: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rep.items() if k != "evaluation_seal"}
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def build_checkpoint_record(
    *,
    checkpoint_id: str,
    role: str,
    source_id: str,
    run_id: str,
    partition_offsets: Mapping[str, int] | None,
    recorded_at_utc: str,
    declared_total_partitions: int | None = None,
    checkpoint_digest: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "checkpoint.recorded_at_utc")
    sid = _check_clean_id(source_id, "checkpoint.source_id")
    po = _check_partition_offsets_map(partition_offsets, "checkpoint.partition_offsets")
    eff_dig = (
        compute_checkpoint_digest(source_id=sid, partition_offsets=po)
        if (checkpoint_digest is None and po is not None)
        else _check_opt_sha256(checkpoint_digest, "checkpoint.checkpoint_digest")
    )
    rec: dict[str, Any] = {
        "schema": CHECKPOINT_SCHEMA,
        "checkpoint_id": _check_clean_id(checkpoint_id, "checkpoint.checkpoint_id"),
        "role": _check_opt_text(role, "checkpoint.role", max_len=64, allow_empty=True),
        "source_id": sid,
        "run_id": _check_clean_id(run_id, "checkpoint.run_id"),
        "partition_offsets": po,
        "declared_total_partitions": _check_opt_int(
            declared_total_partitions, "checkpoint.declared_total_partitions", lo=0, hi=MAX_PARTITIONS_CEILING
        ),
        "checkpoint_digest": eff_dig,
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "checkpoint.declared_label", max_len=128),
    }
    rec["checkpoint_seal"] = compute_checkpoint_seal(rec)
    return rec


def build_partition_offset_record(
    *,
    entry_id: str,
    run_id: str,
    source_id: str,
    partition_id: str,
    offset_before: int | None,
    offset_after: int | None,
    messages_read: int | None,
    recorded_at_utc: str,
    earliest_available_offset: int | None = None,
    latest_available_offset: int | None = None,
    messages_written: int | None = None,
    messages_quarantined: int | None = None,
    gap_count: int | None = None,
    duplicate_count: int | None = None,
    expired_offset_count: int | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "partition.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": PARTITION_OFFSET_SCHEMA,
        "entry_id": _check_clean_id(entry_id, "partition.entry_id"),
        "run_id": _check_clean_id(run_id, "partition.run_id"),
        "source_id": _check_clean_id(source_id, "partition.source_id"),
        "partition_id": _check_clean_id(partition_id, "partition.partition_id"),
        "offset_before": _check_opt_int(offset_before, "partition.offset_before"),
        "offset_after": _check_opt_int(offset_after, "partition.offset_after"),
        "earliest_available_offset": _check_opt_int(earliest_available_offset, "partition.earliest_available_offset"),
        "latest_available_offset": _check_opt_int(latest_available_offset, "partition.latest_available_offset"),
        "messages_read": _check_opt_int(messages_read, "partition.messages_read"),
        "messages_written": _check_opt_int(messages_written, "partition.messages_written"),
        "messages_quarantined": _check_opt_int(messages_quarantined, "partition.messages_quarantined"),
        "gap_count": _check_opt_int(gap_count, "partition.gap_count"),
        "duplicate_count": _check_opt_int(duplicate_count, "partition.duplicate_count"),
        "expired_offset_count": _check_opt_int(expired_offset_count, "partition.expired_offset_count"),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "partition.declared_label", max_len=128),
    }
    rec["partition_seal"] = compute_partition_seal(rec)
    return rec


def build_sink_batch_record(
    *,
    sink_batch_id: str,
    run_id: str,
    source_id: str,
    idempotency_mode: str | None,
    idempotent_claimed: bool,
    sink_key_schema: str | None,
    sink_key_digest: str | None,
    unique_sink_key_count: int | None,
    messages_written: int | None,
    recorded_at_utc: str,
    messages_quarantined: int | None = 0,
    failure_count: int | None = 0,
    write_completed_at_utc: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "sink.recorded_at_utc")
    if write_completed_at_utc is not None:
        parse_iso_utc(write_completed_at_utc, "sink.write_completed_at_utc")
    rec: dict[str, Any] = {
        "schema": SINK_BATCH_SCHEMA,
        "sink_batch_id": _check_clean_id(sink_batch_id, "sink.sink_batch_id"),
        "run_id": _check_clean_id(run_id, "sink.run_id"),
        "source_id": _check_clean_id(source_id, "sink.source_id"),
        "idempotency_mode": _check_opt_text(idempotency_mode, "sink.idempotency_mode", max_len=64, allow_empty=True),
        "idempotent_claimed": _require_strict_bool(idempotent_claimed, "sink.idempotent_claimed"),
        "sink_key_schema": _check_opt_text(sink_key_schema, "sink.sink_key_schema", max_len=128, allow_empty=True),
        "sink_key_digest": _check_opt_sha256(sink_key_digest, "sink.sink_key_digest"),
        "unique_sink_key_count": _check_opt_int(unique_sink_key_count, "sink.unique_sink_key_count"),
        "messages_written": _check_opt_int(messages_written, "sink.messages_written"),
        "messages_quarantined": _check_opt_int(messages_quarantined, "sink.messages_quarantined"),
        "failure_count": _check_opt_int(failure_count, "sink.failure_count"),
        "write_completed_at_utc": write_completed_at_utc,
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "sink.declared_label", max_len=128),
    }
    rec["sink_seal"] = compute_sink_seal(rec)
    return rec


def build_ingest_run_record(
    *,
    run_id: str,
    source_id: str,
    trigger_mode: str | None,
    trigger_label_claimed_bounded: bool,
    claimed_delivery_guarantee: str | None,
    run_started_at_utc: str,
    run_stopped_at_utc: str,
    recorded_at_utc: str,
    max_messages_bound: int | None = None,
    max_duration_seconds_bound: int | None = None,
    available_now_snapshot_utc: str | None = None,
    declared_scope: str | None = None,
    declared_total_partitions: int | None = None,
    declared_expected_messages: int | None = None,
    declared_messages_read: int | None = None,
    declared_messages_written: int | None = None,
    declared_messages_quarantined: int | None = None,
    declared_gap_count: int | None = None,
    declared_duplicate_count: int | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(run_started_at_utc, "run.run_started_at_utc")
    parse_iso_utc(run_stopped_at_utc, "run.run_stopped_at_utc")
    parse_iso_utc(recorded_at_utc, "run.recorded_at_utc")
    if available_now_snapshot_utc is not None:
        parse_iso_utc(available_now_snapshot_utc, "run.available_now_snapshot_utc")
    rec: dict[str, Any] = {
        "schema": RUN_SCHEMA,
        "run_id": _check_clean_id(run_id, "run.run_id"),
        "source_id": _check_clean_id(source_id, "run.source_id"),
        "trigger_mode": _check_opt_text(trigger_mode, "run.trigger_mode", max_len=64, allow_empty=True),
        "trigger_label_claimed_bounded": _require_strict_bool(
            trigger_label_claimed_bounded, "run.trigger_label_claimed_bounded"
        ),
        "max_messages_bound": _check_opt_int(max_messages_bound, "run.max_messages_bound", lo=1, hi=MAX_MESSAGES_CEILING),
        "max_duration_seconds_bound": _check_opt_int(
            max_duration_seconds_bound, "run.max_duration_seconds_bound", lo=1, hi=MAX_RUN_DURATION_CEILING
        ),
        "available_now_snapshot_utc": available_now_snapshot_utc,
        "claimed_delivery_guarantee": _check_opt_text(
            claimed_delivery_guarantee, "run.claimed_delivery_guarantee", max_len=64, allow_empty=True
        ),
        "declared_scope": _check_opt_text(declared_scope, "run.declared_scope", max_len=128),
        "declared_total_partitions": _check_opt_int(
            declared_total_partitions, "run.declared_total_partitions", lo=0, hi=MAX_PARTITIONS_CEILING
        ),
        "declared_expected_messages": _check_opt_int(declared_expected_messages, "run.declared_expected_messages", lo=0),
        "declared_messages_read": _check_opt_int(declared_messages_read, "run.declared_messages_read", lo=0),
        "declared_messages_written": _check_opt_int(declared_messages_written, "run.declared_messages_written", lo=0),
        "declared_messages_quarantined": _check_opt_int(
            declared_messages_quarantined, "run.declared_messages_quarantined", lo=0
        ),
        "declared_gap_count": _check_opt_int(declared_gap_count, "run.declared_gap_count", lo=0),
        "declared_duplicate_count": _check_opt_int(declared_duplicate_count, "run.declared_duplicate_count", lo=0),
        "run_started_at_utc": run_started_at_utc,
        "run_stopped_at_utc": run_stopped_at_utc,
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "run.declared_label", max_len=128),
    }
    rec["run_seal"] = compute_run_seal(rec)
    return rec


def _normalize_run(raw: Mapping[str, Any] | None) -> tuple[dict[str, Any] | None, int]:
    if raw is None:
        return None, 0
    if not isinstance(raw, Mapping):
        raise StreamIngestFailure("type_error", "run must be a mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_RUN_KEYS)
    if unk:
        raise StreamIngestFailure("unknown_key", f"Unknown key(s) in run: {unk}")
    miss = sorted(REQUIRED_RUN_KEYS - set(raw.keys()))
    if miss:
        raise StreamIngestFailure("missing_field", f"Missing key(s) in run: {miss}")
    if raw["schema"] != RUN_SCHEMA:
        raise StreamIngestFailure("invalid_schema", f"run.schema must be {RUN_SCHEMA!r}")
    for tf in ("run_started_at_utc", "run_stopped_at_utc", "recorded_at_utc", "available_now_snapshot_utc"):
        if raw[tf] is not None:
            parse_iso_utc(raw[tf], f"run.{tf}")
    unsealed = 0
    seal = raw["run_seal"]
    if seal is None:
        unsealed = 1
    else:
        if not isinstance(seal, str) or not _RUN_SEAL_RX.match(seal):
            raise StreamIngestFailure("invalid_run_seal", "run.run_seal malformed")
        if compute_run_seal(raw) != seal:
            raise StreamIngestFailure("forged_run_seal", "run.run_seal mismatch")
    tm_raw = _check_opt_text(raw["trigger_mode"], "run.trigger_mode", max_len=64, allow_empty=True)
    dg_raw = _check_opt_text(raw["claimed_delivery_guarantee"], "run.claimed_delivery_guarantee", max_len=64, allow_empty=True)
    out = {
        "run_id": _check_clean_id(raw["run_id"], "run.run_id"),
        "source_id": _check_clean_id(raw["source_id"], "run.source_id"),
        "trigger_mode": tm_raw if (tm_raw in BOUNDED_TRIGGER_MODES or tm_raw in UNBOUNDED_TRIGGER_MODES) else "unknown",
        "raw_trigger_mode": tm_raw,
        "trigger_label_claimed_bounded": _require_strict_bool(
            raw["trigger_label_claimed_bounded"], "run.trigger_label_claimed_bounded"
        ),
        "max_messages_bound": _check_opt_int(raw["max_messages_bound"], "run.max_messages_bound", lo=1, hi=MAX_MESSAGES_CEILING),
        "max_duration_seconds_bound": _check_opt_int(
            raw["max_duration_seconds_bound"], "run.max_duration_seconds_bound", lo=1, hi=MAX_RUN_DURATION_CEILING
        ),
        "available_now_snapshot_utc": raw["available_now_snapshot_utc"],
        "claimed_delivery_guarantee": dg_raw if dg_raw in VALID_DELIVERY_GUARANTEES else "unknown",
        "raw_claimed_delivery_guarantee": dg_raw,
        "declared_scope": _check_opt_text(raw["declared_scope"], "run.declared_scope", max_len=128),
        "declared_total_partitions": _check_opt_int(
            raw["declared_total_partitions"], "run.declared_total_partitions", lo=0, hi=MAX_PARTITIONS_CEILING
        ),
        "declared_expected_messages": _check_opt_int(raw["declared_expected_messages"], "run.declared_expected_messages", lo=0),
        "declared_messages_read": _check_opt_int(raw["declared_messages_read"], "run.declared_messages_read", lo=0),
        "declared_messages_written": _check_opt_int(raw["declared_messages_written"], "run.declared_messages_written", lo=0),
        "declared_messages_quarantined": _check_opt_int(
            raw["declared_messages_quarantined"], "run.declared_messages_quarantined", lo=0
        ),
        "declared_gap_count": _check_opt_int(raw["declared_gap_count"], "run.declared_gap_count", lo=0),
        "declared_duplicate_count": _check_opt_int(raw["declared_duplicate_count"], "run.declared_duplicate_count", lo=0),
        "run_started_at_utc": raw["run_started_at_utc"],
        "run_stopped_at_utc": raw["run_stopped_at_utc"],
        "recorded_at_utc": raw["recorded_at_utc"],
        "declared_label": _check_opt_text(raw.get("declared_label"), "run.declared_label", max_len=128),
        "run_seal": seal,
    }
    return out, unsealed


def _normalize_checkpoints(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise StreamIngestFailure("type_error", "checkpoints must be a sequence or null")
    if len(raw_list) > max_records:
        raise StreamIngestFailure("out_of_bounds", f"checkpoints exceeds max_records_per_section={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise StreamIngestFailure("type_error", f"checkpoints[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_CHECKPOINT_KEYS)
        if unk:
            raise StreamIngestFailure("unknown_key", f"Unknown key(s) in checkpoints[{idx}]: {unk}")
        miss = sorted(REQUIRED_CHECKPOINT_KEYS - set(raw.keys()))
        if miss:
            raise StreamIngestFailure("missing_field", f"Missing key(s) in checkpoints[{idx}]: {miss}")
        if raw["schema"] != CHECKPOINT_SCHEMA:
            raise StreamIngestFailure("invalid_schema", f"checkpoints[{idx}].schema must be {CHECKPOINT_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"checkpoints[{idx}].recorded_at_utc")
        seal = raw["checkpoint_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _CHECKPOINT_SEAL_RX.match(seal):
                raise StreamIngestFailure("invalid_checkpoint_seal", f"checkpoints[{idx}].checkpoint_seal malformed")
            if compute_checkpoint_seal(raw) != seal:
                raise StreamIngestFailure("forged_checkpoint_seal", f"checkpoints[{idx}].checkpoint_seal mismatch")
        role_raw = _check_opt_text(raw["role"], f"checkpoints[{idx}].role", max_len=64, allow_empty=True)
        out.append(
            {
                "checkpoint_id": _check_clean_id(raw["checkpoint_id"], f"checkpoints[{idx}].checkpoint_id"),
                "role": role_raw if role_raw in VALID_CHECKPOINT_ROLES else "unknown",
                "raw_role": role_raw,
                "source_id": _check_clean_id(raw["source_id"], f"checkpoints[{idx}].source_id"),
                "run_id": _check_clean_id(raw["run_id"], f"checkpoints[{idx}].run_id"),
                "partition_offsets": _check_partition_offsets_map(
                    raw["partition_offsets"], f"checkpoints[{idx}].partition_offsets"
                ),
                "declared_total_partitions": _check_opt_int(
                    raw["declared_total_partitions"],
                    f"checkpoints[{idx}].declared_total_partitions",
                    lo=0,
                    hi=MAX_PARTITIONS_CEILING,
                ),
                "checkpoint_digest": _check_opt_sha256(
                    raw["checkpoint_digest"], f"checkpoints[{idx}].checkpoint_digest"
                ),
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(
                    raw.get("declared_label"), f"checkpoints[{idx}].declared_label", max_len=128
                ),
                "checkpoint_seal": seal,
            }
        )
    out.sort(key=lambda c: (c["role"], c["recorded_at_utc"] or "", c["checkpoint_id"]))
    return out, unsealed


def _normalize_partitions(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise StreamIngestFailure("type_error", "partition_offsets must be a sequence or null")
    if len(raw_list) > max_records:
        raise StreamIngestFailure("out_of_bounds", f"partition_offsets exceeds max_records_per_section={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise StreamIngestFailure("type_error", f"partition_offsets[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_PARTITION_KEYS)
        if unk:
            raise StreamIngestFailure("unknown_key", f"Unknown key(s) in partition_offsets[{idx}]: {unk}")
        miss = sorted(REQUIRED_PARTITION_KEYS - set(raw.keys()))
        if miss:
            raise StreamIngestFailure("missing_field", f"Missing key(s) in partition_offsets[{idx}]: {miss}")
        if raw["schema"] != PARTITION_OFFSET_SCHEMA:
            raise StreamIngestFailure("invalid_schema", f"partition_offsets[{idx}].schema must be {PARTITION_OFFSET_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"partition_offsets[{idx}].recorded_at_utc")
        seal = raw["partition_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _PARTITION_SEAL_RX.match(seal):
                raise StreamIngestFailure("invalid_partition_seal", f"partition_offsets[{idx}].partition_seal malformed")
            if compute_partition_seal(raw) != seal:
                raise StreamIngestFailure("forged_partition_seal", f"partition_offsets[{idx}].partition_seal mismatch")
        out.append(
            {
                "entry_id": _check_clean_id(raw["entry_id"], f"partition_offsets[{idx}].entry_id"),
                "run_id": _check_clean_id(raw["run_id"], f"partition_offsets[{idx}].run_id"),
                "source_id": _check_clean_id(raw["source_id"], f"partition_offsets[{idx}].source_id"),
                "partition_id": _check_clean_id(raw["partition_id"], f"partition_offsets[{idx}].partition_id"),
                "offset_before": _check_opt_int(raw["offset_before"], f"partition_offsets[{idx}].offset_before"),
                "offset_after": _check_opt_int(raw["offset_after"], f"partition_offsets[{idx}].offset_after"),
                "earliest_available_offset": _check_opt_int(
                    raw["earliest_available_offset"], f"partition_offsets[{idx}].earliest_available_offset"
                ),
                "latest_available_offset": _check_opt_int(
                    raw["latest_available_offset"], f"partition_offsets[{idx}].latest_available_offset"
                ),
                "messages_read": _check_opt_int(raw["messages_read"], f"partition_offsets[{idx}].messages_read"),
                "messages_written": _check_opt_int(raw["messages_written"], f"partition_offsets[{idx}].messages_written"),
                "messages_quarantined": _check_opt_int(
                    raw["messages_quarantined"], f"partition_offsets[{idx}].messages_quarantined"
                ),
                "gap_count": _check_opt_int(raw["gap_count"], f"partition_offsets[{idx}].gap_count"),
                "duplicate_count": _check_opt_int(raw["duplicate_count"], f"partition_offsets[{idx}].duplicate_count"),
                "expired_offset_count": _check_opt_int(
                    raw["expired_offset_count"], f"partition_offsets[{idx}].expired_offset_count"
                ),
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(
                    raw.get("declared_label"), f"partition_offsets[{idx}].declared_label", max_len=128
                ),
                "partition_seal": seal,
            }
        )
    out.sort(key=lambda p: (p["partition_id"], p["entry_id"]))
    return out, unsealed


def _normalize_sinks(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise StreamIngestFailure("type_error", "sink_batches must be a sequence or null")
    if len(raw_list) > max_records:
        raise StreamIngestFailure("out_of_bounds", f"sink_batches exceeds max_records_per_section={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise StreamIngestFailure("type_error", f"sink_batches[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SINK_KEYS)
        if unk:
            raise StreamIngestFailure("unknown_key", f"Unknown key(s) in sink_batches[{idx}]: {unk}")
        miss = sorted(REQUIRED_SINK_KEYS - set(raw.keys()))
        if miss:
            raise StreamIngestFailure("missing_field", f"Missing key(s) in sink_batches[{idx}]: {miss}")
        if raw["schema"] != SINK_BATCH_SCHEMA:
            raise StreamIngestFailure("invalid_schema", f"sink_batches[{idx}].schema must be {SINK_BATCH_SCHEMA!r}")
        for tf in ("write_completed_at_utc", "recorded_at_utc"):
            if raw[tf] is not None:
                parse_iso_utc(raw[tf], f"sink_batches[{idx}].{tf}")
        seal = raw["sink_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _SINK_SEAL_RX.match(seal):
                raise StreamIngestFailure("invalid_sink_seal", f"sink_batches[{idx}].sink_seal malformed")
            if compute_sink_seal(raw) != seal:
                raise StreamIngestFailure("forged_sink_seal", f"sink_batches[{idx}].sink_seal mismatch")
        mode_raw = _check_opt_text(raw["idempotency_mode"], f"sink_batches[{idx}].idempotency_mode", max_len=64, allow_empty=True)
        out.append(
            {
                "sink_batch_id": _check_clean_id(raw["sink_batch_id"], f"sink_batches[{idx}].sink_batch_id"),
                "run_id": _check_clean_id(raw["run_id"], f"sink_batches[{idx}].run_id"),
                "source_id": _check_clean_id(raw["source_id"], f"sink_batches[{idx}].source_id"),
                "idempotency_mode": mode_raw if mode_raw in VALID_IDEMPOTENCY_MODES else "unknown",
                "raw_idempotency_mode": mode_raw,
                "idempotent_claimed": _require_strict_bool(
                    raw["idempotent_claimed"], f"sink_batches[{idx}].idempotent_claimed"
                ),
                "sink_key_schema": _check_opt_text(
                    raw["sink_key_schema"], f"sink_batches[{idx}].sink_key_schema", max_len=128, allow_empty=True
                ),
                "sink_key_digest": _check_opt_sha256(raw["sink_key_digest"], f"sink_batches[{idx}].sink_key_digest"),
                "unique_sink_key_count": _check_opt_int(
                    raw["unique_sink_key_count"], f"sink_batches[{idx}].unique_sink_key_count"
                ),
                "messages_written": _check_opt_int(raw["messages_written"], f"sink_batches[{idx}].messages_written"),
                "messages_quarantined": _check_opt_int(
                    raw["messages_quarantined"], f"sink_batches[{idx}].messages_quarantined"
                ),
                "failure_count": _check_opt_int(raw["failure_count"], f"sink_batches[{idx}].failure_count"),
                "write_completed_at_utc": raw["write_completed_at_utc"],
                "recorded_at_utc": raw["recorded_at_utc"],
                "declared_label": _check_opt_text(
                    raw.get("declared_label"), f"sink_batches[{idx}].declared_label", max_len=128
                ),
                "sink_seal": seal,
            }
        )
    out.sort(key=lambda s: s["sink_batch_id"])
    return out, unsealed


def _scan_report_for_unmasked_identifiers(report: Mapping[str, Any]) -> list[str]:
    leaks: list[str] = []
    for f in ("source_id",):
        val = report.get(f)
        if isinstance(val, str):
            _, hits = redact_identifiers(val)
            if hits:
                leaks.append(f"{f}:{','.join(hits)}")
    for idx, pa in enumerate(report.get("partition_audits") or ()):
        if isinstance(pa, Mapping):
            val = pa.get("partition_id")
            if isinstance(val, str):
                _, hits = redact_identifiers(val)
                if hits:
                    leaks.append(f"partition_audits[{idx}].partition_id:{','.join(hits)}")
    for idx, sa in enumerate(report.get("sink_audits") or ()):
        if isinstance(sa, Mapping):
            val = sa.get("sink_key_schema")
            if isinstance(val, str):
                _, hits = redact_identifiers(val)
                if hits:
                    leaks.append(f"sink_audits[{idx}].sink_key_schema:{','.join(hits)}")
    for idx, c in enumerate(report.get("contradictions") or ()):
        if isinstance(c, str):
            _, hits = redact_identifiers(c)
            if hits:
                leaks.append(f"contradictions[{idx}]:{','.join(hits)}")
    return leaks


def evaluate_stream_ingest(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    run: Mapping[str, Any] | None = None,
    checkpoints: Sequence[Mapping[str, Any]] | None = None,
    partition_offsets: Sequence[Mapping[str, Any]] | None = None,
    sink_batches: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Audit an offline checkpointed bounded stream ingest run and its exactly-once claim."""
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
            raise StreamIngestFailure("unsupported_surface", f"Surface {s_clean!r} is de-scoped (offline records only)")
        if s_clean not in VALID_SURFACES:
            raise StreamIngestFailure("unsupported_surface", f"Unknown surface {s_clean!r}")
        eff_surf = s_clean

    as_of_dt: datetime | None = None
    if as_of_utc is None:
        reasons.append("missing_as_of_utc")
    else:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise StreamIngestFailure("future_timestamp", "as_of_utc exceeds current UTC time beyond allowed skew")

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_node is None:
        reasons.append("missing_node_id")

    norm_run, run_unsealed = _normalize_run(run)
    norm_cks, ck_unsealed = _normalize_checkpoints(checkpoints, max_records=eff_policy["max_records_per_section"])
    norm_parts, part_unsealed = _normalize_partitions(partition_offsets, max_records=eff_policy["max_records_per_section"])
    norm_sinks, sink_unsealed = _normalize_sinks(sink_batches, max_records=eff_policy["max_records_per_section"])

    unsealed_record_count = run_unsealed + ck_unsealed + part_unsealed + sink_unsealed
    if run_unsealed:
        reasons.append("unsealed_run_record")
    if ck_unsealed:
        reasons.append("unsealed_checkpoint_record")
    if part_unsealed:
        reasons.append("unsealed_partition_record")
    if sink_unsealed:
        reasons.append("unsealed_sink_record")

    missing_gate_count = 0
    stale_record_count = 0
    future_record_count = 0
    regression_count = 0
    checkpoint_ahead_count = 0
    duplicate_partition_record_count = 0
    duplicate_sink_batch_record_count = 0
    total_gap_count = 0
    total_duplicate_count = 0
    total_expired_offset_count = 0
    total_offset_span = 0
    total_messages_read = 0
    total_messages_written = 0
    total_messages_quarantined = 0
    replay_detected = False
    is_stale = False
    is_partial_shape = False
    has_expiry_unknown = False
    trigger_bounded = False
    idempotent_sink_verified = False
    has_unknown_sink = False
    has_partial_sink = False

    def _check_freshness(ts_str: str | None, label: str) -> datetime | None:
        nonlocal future_record_count, stale_record_count, is_stale, missing_gate_count
        if ts_str is None:
            missing_gate_count += 1
            reasons.append(f"missing_timestamp_{label}")
            return None
        dt = parse_iso_utc(ts_str, label)
        if as_of_dt is not None:
            if (dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                future_record_count += 1
                refusals.append("future_record_refused")
                contradictions.append(f"future_timestamp:{label}")
            elif (as_of_dt - dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                stale_record_count += 1
                reasons.append(f"stale_record_{label}")
        return dt

    # 1. Inspect run record & bounded trigger shape.
    source_id = "unknown"
    eff_source_raw: str | None = None
    eff_run_id_match: str | None = eff_rid
    trigger_mode = "unknown"
    claimed_guarantee = "unknown"
    decl_total_parts: int | None = None
    decl_expected_msgs: int | None = None
    run_start_dt: datetime | None = None
    run_stop_dt: datetime | None = None
    eff_scope_combined = eff_scope

    if norm_run is None:
        missing_gate_count += 1
        reasons.append("missing_run_record")
    else:
        eff_source_raw = norm_run["source_id"]
        source_id, sh = redact_identifiers(norm_run["source_id"])
        if sh:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_source_id:{','.join(sh)}")
        if eff_rid is not None and norm_run["run_id"] != eff_rid:
            refusals.append("run_id_mismatch_refused")
            contradictions.append(f"run_id_mismatch:{eff_rid}!={norm_run['run_id']}")
        eff_run_id_match = norm_run["run_id"]
        if eff_scope_combined is None:
            eff_scope_combined = norm_run["declared_scope"]
        decl_total_parts = norm_run["declared_total_partitions"]
        decl_expected_msgs = norm_run["declared_expected_messages"]
        claimed_guarantee = norm_run["claimed_delivery_guarantee"]
        if claimed_guarantee == "unknown":
            missing_gate_count += 1
            reasons.append("unknown_claimed_delivery_guarantee")
            contradictions.append(f"unknown_delivery_guarantee:{norm_run['raw_claimed_delivery_guarantee']}")

        trigger_mode = norm_run["trigger_mode"]
        run_start_dt = _check_freshness(norm_run["run_started_at_utc"], "run.run_started_at_utc")
        run_stop_dt = _check_freshness(norm_run["run_stopped_at_utc"], "run.run_stopped_at_utc")
        _check_freshness(norm_run["recorded_at_utc"], "run.recorded_at_utc")
        if run_start_dt is not None and run_stop_dt is not None and run_stop_dt < run_start_dt:
            refusals.append("inverted_run_window_refused")
            contradictions.append("run_stopped_before_started")
        if (
            run_start_dt is not None
            and run_stop_dt is not None
            and (run_stop_dt - run_start_dt).total_seconds() > eff_policy["max_run_duration_seconds"]
        ):
            refusals.append("run_duration_exceeds_policy_ceiling_refused")
            contradictions.append("run_duration_exceeds_policy_ceiling")

        # Trigger bound shape & value enforcement (label/presence alone is no evidence).
        has_msg_bound = norm_run["max_messages_bound"] is not None
        has_dur_bound = norm_run["max_duration_seconds_bound"] is not None
        has_snap_bound = norm_run["available_now_snapshot_utc"] is not None
        if norm_run["available_now_snapshot_utc"] is not None:
            snap_dt = _check_freshness(norm_run["available_now_snapshot_utc"], "run.available_now_snapshot_utc")
            if snap_dt is not None and run_stop_dt is not None and snap_dt > run_stop_dt:
                refusals.append("snapshot_after_run_stop_refused")
                contradictions.append("available_now_snapshot_after_run_stop")
        if norm_run["max_messages_bound"] is not None and norm_run["max_messages_bound"] > eff_policy["max_messages_per_run"]:
            refusals.append("bound_exceeds_policy_ceiling_refused")
            contradictions.append("max_messages_bound_exceeds_policy")
        if (
            norm_run["max_duration_seconds_bound"] is not None
            and norm_run["max_duration_seconds_bound"] > eff_policy["max_run_duration_seconds"]
        ):
            refusals.append("bound_exceeds_policy_ceiling_refused")
            contradictions.append("max_duration_bound_exceeds_policy")
        if (
            run_start_dt is not None
            and run_stop_dt is not None
            and norm_run["max_duration_seconds_bound"] is not None
            and (run_stop_dt - run_start_dt).total_seconds() > norm_run["max_duration_seconds_bound"]
        ):
            refusals.append("max_duration_bound_exceeded_refused")
            contradictions.append(
                f"run_duration_exceeds_bound:{int((run_stop_dt - run_start_dt).total_seconds())}>{norm_run['max_duration_seconds_bound']}"
            )

        if trigger_mode in UNBOUNDED_TRIGGER_MODES:
            if norm_run["trigger_label_claimed_bounded"]:
                refusals.append("unbounded_trigger_labelled_bounded_refused")
                contradictions.append(f"unbounded_trigger_labelled_bounded:{trigger_mode}")
            else:
                missing_gate_count += 1
                reasons.append("unbounded_trigger_flagged")
                contradictions.append(f"unbounded_trigger:{trigger_mode}")
        elif trigger_mode == "available_now":
            if has_snap_bound or has_msg_bound or has_dur_bound:
                trigger_bounded = True
            elif norm_run["trigger_label_claimed_bounded"]:
                refusals.append("bounded_trigger_without_bound_shape_refused")
                contradictions.append("available_now_missing_bound_shape")
            else:
                missing_gate_count += 1
                reasons.append("bounded_trigger_missing_bound_shape")
        elif trigger_mode in ("bounded_batch", "bounded_microbatch"):
            if has_msg_bound or has_dur_bound:
                trigger_bounded = True
            elif norm_run["trigger_label_claimed_bounded"]:
                refusals.append("bounded_trigger_without_bound_shape_refused")
                contradictions.append(f"{trigger_mode}_missing_bound_shape")
            else:
                missing_gate_count += 1
                reasons.append("bounded_trigger_missing_bound_shape")
        else:
            missing_gate_count += 1
            reasons.append("unknown_trigger_mode")
            contradictions.append(f"unknown_trigger_mode:{norm_run['raw_trigger_mode']}")
            if norm_run["trigger_label_claimed_bounded"]:
                refusals.append("bounded_trigger_without_bound_shape_refused")

    # 2. Index checkpoints, recompute digests, check source/partition binding & regression/replay.
    prior_ck: dict[str, Any] | None = None
    before_ck: dict[str, Any] | None = None
    after_ck: dict[str, Any] | None = None
    seen_ck_ids: set[str] = set()
    for c in norm_cks:
        cid = c["checkpoint_id"]
        if cid in seen_ck_ids:
            refusals.append("duplicate_checkpoint_id_refused")
            contradictions.append(f"duplicate_checkpoint_id:{cid}")
            continue
        seen_ck_ids.add(cid)
        _, ch = redact_identifiers(c["source_id"])
        if ch:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_checkpoint_source:{','.join(ch)}")
        _check_freshness(c["recorded_at_utc"], f"checkpoint.{cid}")
        if c["role"] == "unknown":
            missing_gate_count += 1
            reasons.append("unknown_checkpoint_role")
            contradictions.append(f"unknown_checkpoint_role:{cid}:{c['raw_role']}")
            continue
        if eff_source_raw is not None and c["source_id"] != eff_source_raw:
            refusals.append("cross_source_checkpoint_binding_refused")
            contradictions.append(f"cross_source_checkpoint:{cid}")
        if c["partition_offsets"] is None:
            missing_gate_count += 1
            reasons.append(f"missing_checkpoint_offsets_{c['role']}")
        elif c["checkpoint_digest"] is None:
            missing_gate_count += 1
            reasons.append(f"missing_checkpoint_digest_{c['role']}")
        else:
            recomputed = compute_checkpoint_digest(
                source_id=c["source_id"], partition_offsets=c["partition_offsets"]
            )
            if c["checkpoint_digest"] != recomputed:
                refusals.append("checkpoint_digest_binding_mismatch_refused")
                contradictions.append(f"checkpoint_digest_mismatch:{cid}")
        if c["role"] == "prior_after":
            if prior_ck is not None:
                refusals.append("duplicate_checkpoint_role_refused")
                contradictions.append("duplicate_prior_after_checkpoint")
            else:
                prior_ck = c
        elif c["role"] == "before":
            if eff_run_id_match is not None and c["run_id"] != eff_run_id_match:
                refusals.append("cross_run_checkpoint_binding_refused")
                contradictions.append(f"cross_run_checkpoint_before:{cid}")
            if before_ck is not None:
                refusals.append("duplicate_checkpoint_role_refused")
                contradictions.append("duplicate_before_checkpoint")
            else:
                before_ck = c
        elif c["role"] == "after":
            if eff_run_id_match is not None and c["run_id"] != eff_run_id_match:
                refusals.append("cross_run_checkpoint_binding_refused")
                contradictions.append(f"cross_run_checkpoint_after:{cid}")
            if after_ck is not None:
                refusals.append("duplicate_checkpoint_role_refused")
                contradictions.append("duplicate_after_checkpoint")
            else:
                after_ck = c

    if before_ck is None:
        missing_gate_count += 1
        reasons.append("missing_checkpoint_before")
    if after_ck is None:
        missing_gate_count += 1
        reasons.append("missing_checkpoint_after")

    # Cross-run resume check: before checkpoint vs prior_after checkpoint.
    if prior_ck is not None and before_ck is not None:
        p_off = prior_ck["partition_offsets"]
        b_off = before_ck["partition_offsets"]
        if prior_ck["recorded_at_utc"] is not None and before_ck["recorded_at_utc"] is not None:
            if parse_iso_utc(before_ck["recorded_at_utc"], "before") < parse_iso_utc(prior_ck["recorded_at_utc"], "prior"):
                refusals.append("checkpoint_lineage_order_refused")
                contradictions.append("checkpoint_before_predates_prior_after")
        if p_off is not None and b_off is not None:
            if set(p_off.keys()) != set(b_off.keys()):
                refusals.append("resume_checkpoint_mismatch_refused")
                contradictions.append("resume_checkpoint_partition_set_mismatch")
            else:
                regressed_any = any(b_off[pid] < p_off[pid] for pid in sorted(p_off.keys()))
                if regressed_any:
                    replay_detected = True
                    regression_count += 1
                    refusals.append("checkpoint_regression_replay_refused")
                    contradictions.append("checkpoint_before_regressed_below_prior_after")
                elif before_ck["checkpoint_digest"] != prior_ck["checkpoint_digest"]:
                    refusals.append("resume_checkpoint_mismatch_refused")
                    contradictions.append("resume_checkpoint_digest_mismatch")

    # Compare before vs after checkpoint partition sets & regression.
    if before_ck is not None and after_ck is not None:
        b_off = before_ck["partition_offsets"]
        a_off = after_ck["partition_offsets"]
        if before_ck["recorded_at_utc"] is not None and after_ck["recorded_at_utc"] is not None:
            if parse_iso_utc(after_ck["recorded_at_utc"], "after") < parse_iso_utc(before_ck["recorded_at_utc"], "before"):
                refusals.append("checkpoint_lineage_order_refused")
                contradictions.append("checkpoint_after_predates_before")
        if run_start_dt is not None and after_ck["recorded_at_utc"] is not None:
            if parse_iso_utc(after_ck["recorded_at_utc"], "after") < run_start_dt:
                refusals.append("checkpoint_lineage_order_refused")
                contradictions.append("checkpoint_after_predates_run_start")
        if b_off is not None and a_off is not None:
            if set(b_off.keys()) != set(a_off.keys()):
                refusals.append("checkpoint_partition_set_mismatch_refused")
                contradictions.append("checkpoint_before_after_partition_set_mismatch")
            else:
                for pid in sorted(b_off.keys()):
                    if a_off[pid] < b_off[pid]:
                        replay_detected = True
                        regression_count += 1
                        refusals.append("checkpoint_regression_replay_refused")
                        contradictions.append(f"checkpoint_after_regressed:{pid}:{a_off[pid]}<{b_off[pid]}")

    # 3. Audit per-partition offsets, retention expiry, gaps, duplicates, and sink accounting.
    seen_pids: set[str] = set()
    seen_entry_ids: set[str] = set()
    partition_audits: list[dict[str, Any]] = []
    part_written_sum: int | None = 0 if norm_parts else None
    part_quar_sum: int | None = 0 if norm_parts else None

    for p in norm_parts:
        eid = p["entry_id"]
        raw_pid = p["partition_id"]
        red_pid, ph = redact_identifiers(raw_pid)
        if ph:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_partition_id:{','.join(ph)}")
        if eid in seen_entry_ids or raw_pid in seen_pids:
            duplicate_partition_record_count += 1
            refusals.append("duplicate_partition_record_refused")
            contradictions.append(f"duplicate_partition_record:{raw_pid}")
            continue
        seen_entry_ids.add(eid)
        seen_pids.add(raw_pid)
        _check_freshness(p["recorded_at_utc"], f"partition.{raw_pid}")

        p_blocked = False
        p_unknown = False
        p_partial = False
        p_reg = False
        p_ahead = False
        p_exp_unknown = False
        p_gap = 0
        p_dup = 0
        p_exp = 0
        p_span: int | None = None

        if eff_source_raw is not None and p["source_id"] != eff_source_raw:
            p_blocked = True
            refusals.append("cross_source_partition_binding_refused")
            contradictions.append(f"cross_source_partition:{raw_pid}")
        if eff_run_id_match is not None and p["run_id"] != eff_run_id_match:
            p_blocked = True
            refusals.append("cross_run_partition_binding_refused")
            contradictions.append(f"cross_run_partition:{raw_pid}")

        ob = p["offset_before"]
        oa = p["offset_after"]
        ea = p["earliest_available_offset"]
        la = p["latest_available_offset"]
        mr = p["messages_read"]
        mw = p["messages_written"]
        mq = p["messages_quarantined"]

        if ob is None or oa is None:
            p_unknown = True
            missing_gate_count += 1
            reasons.append("missing_offset_bounds")
            contradictions.append(f"missing_offset_bounds:{raw_pid}")
        else:
            if before_ck is not None and before_ck["partition_offsets"] is not None:
                if raw_pid not in before_ck["partition_offsets"] or before_ck["partition_offsets"][raw_pid] != ob:
                    p_blocked = True
                    refusals.append("checkpoint_offset_binding_mismatch_refused")
                    contradictions.append(f"checkpoint_before_offset_mismatch:{raw_pid}")
            if after_ck is not None and after_ck["partition_offsets"] is not None:
                if raw_pid not in after_ck["partition_offsets"] or after_ck["partition_offsets"][raw_pid] != oa:
                    p_blocked = True
                    refusals.append("checkpoint_offset_binding_mismatch_refused")
                    contradictions.append(f"checkpoint_after_offset_mismatch:{raw_pid}")
            if oa < ob:
                p_reg = True
                p_blocked = True
                replay_detected = True
                regression_count += 1
                refusals.append("checkpoint_regression_replay_refused")
                contradictions.append(f"partition_offset_regression:{raw_pid}:{oa}<{ob}")
            else:
                p_span = oa - ob
                total_offset_span += p_span

            if la is not None and oa > la:
                p_ahead = True
                p_blocked = True
                checkpoint_ahead_count += 1
                refusals.append("checkpoint_ahead_of_available_refused")
                contradictions.append(f"checkpoint_ahead_of_available:{raw_pid}:{oa}>{la}")

            if ea is not None and ob < ea:
                p_exp = ea - ob
                total_expired_offset_count += p_exp
                p_exp_unknown = True
                has_expiry_unknown = True
                p_unknown = True
                reasons.append("offset_expiry_gap_unknown")
                contradictions.append(f"offset_expired_on_resume:{raw_pid}:{ob}<{ea}")
                if p["expired_offset_count"] is not None and p["expired_offset_count"] != p_exp:
                    p_blocked = True
                    refusals.append("expired_offset_skipped_refused")
                    contradictions.append(f"expired_offset_count_mismatch:{raw_pid}:{p['expired_offset_count']}!={p_exp}")
            elif p["expired_offset_count"] is not None and p["expired_offset_count"] > 0:
                p_exp = p["expired_offset_count"]
                total_expired_offset_count += p_exp
                p_exp_unknown = True
                has_expiry_unknown = True
                p_unknown = True
                reasons.append("offset_expiry_gap_unknown")

        if mr is None:
            p_unknown = True
            missing_gate_count += 1
            reasons.append("missing_messages_read")
        else:
            total_messages_read += mr
            if p_span is not None:
                if mr < p_span:
                    p_gap = p_span - mr
                    total_gap_count += p_gap
                    p_partial = True
                    is_partial_shape = True
                    reasons.append("offset_gap_detected")
                    contradictions.append(f"offset_gap:{raw_pid}:span={p_span},read={mr}")
                    if p["gap_count"] is None or p["gap_count"] == 0 or p["gap_count"] != p_gap:
                        p_blocked = True
                        refusals.append("gap_count_mismatch_refused")
                        contradictions.append(f"gap_count_mismatch:{raw_pid}:{p['gap_count']}!={p_gap}")
                elif mr > p_span:
                    p_dup = mr - p_span
                    total_duplicate_count += p_dup
                    p_partial = True
                    is_partial_shape = True
                    reasons.append("duplicate_delivery_detected")
                    contradictions.append(f"duplicate_delivery:{raw_pid}:span={p_span},read={mr}")
                    if p["duplicate_count"] is None or p["duplicate_count"] == 0 or p["duplicate_count"] != p_dup:
                        p_blocked = True
                        refusals.append("duplicate_count_mismatch_refused")
                        contradictions.append(f"duplicate_count_mismatch:{raw_pid}:{p['duplicate_count']}!={p_dup}")
                else:
                    if p["gap_count"] is None or p["duplicate_count"] is None:
                        if p_span > 0:
                            p_unknown = True
                            missing_gate_count += 1
                            reasons.append("missing_gap_or_duplicate_count")
                    else:
                        if p["gap_count"] > 0:
                            p_gap = p["gap_count"]
                            total_gap_count += p_gap
                            p_partial = True
                            is_partial_shape = True
                            reasons.append("offset_gap_detected")
                        if p["duplicate_count"] > 0:
                            p_dup = p["duplicate_count"]
                            total_duplicate_count += p_dup
                            p_partial = True
                            is_partial_shape = True
                            reasons.append("duplicate_delivery_detected")

        if mw is not None and part_written_sum is not None:
            part_written_sum += mw
        else:
            part_written_sum = None
        if mq is not None and part_quar_sum is not None:
            part_quar_sum += mq
        else:
            part_quar_sum = None

        if mw is not None and mq is not None and mr is not None:
            if mw + mq < mr:
                p_ahead = True
                p_blocked = True
                checkpoint_ahead_count += 1
                refusals.append("checkpoint_ahead_of_sink_refused")
                contradictions.append(f"checkpoint_ahead_of_sink:{raw_pid}:{mw}+{mq}<{mr}")
            elif mw + mq > mr:
                p_partial = True
                is_partial_shape = True
                reasons.append("read_write_quarantine_mismatch")
                contradictions.append(f"double_counted_sink:{raw_pid}:{mw}+{mq}>{mr}")

        p_status = (
            "blocked"
            if p_blocked
            else ("unknown" if p_unknown else ("at_least_once_partial" if p_partial else "contiguous_verified"))
        )
        partition_audits.append(
            {
                "entry_id": eid,
                "partition_id": red_pid,
                "offset_before": ob,
                "offset_after": oa,
                "offset_span": p_span,
                "earliest_available_offset": ea,
                "latest_available_offset": la,
                "messages_read": mr,
                "messages_written": mw,
                "messages_quarantined": mq,
                "derived_gap_count": p_gap,
                "derived_duplicate_count": p_dup,
                "derived_expired_offset_count": p_exp,
                "expired_offset_gap_unknown": p_exp_unknown,
                "regression_detected": p_reg,
                "ahead_of_sink_detected": p_ahead,
                "partition_status": p_status,
                "absence_claimable": False,
            }
        )

    # Check checkpoint partition keys match audited partitions.
    if after_ck is not None and after_ck["partition_offsets"] is not None:
        ck_pids = set(after_ck["partition_offsets"].keys())
        if seen_pids and ck_pids != seen_pids:
            refusals.append("checkpoint_partition_set_mismatch_refused")
            contradictions.append("checkpoint_after_partition_mismatch_vs_audited_partitions")

    # 4. Audit sink batches (idempotent sink key evidence, write completion order, quarantine accounting).
    seen_sink_ids: set[str] = set()
    sink_audits: list[dict[str, Any]] = []
    sink_ok_all = bool(norm_sinks)

    for s in norm_sinks:
        sid = s["sink_batch_id"]
        if sid in seen_sink_ids:
            duplicate_sink_batch_record_count += 1
            refusals.append("duplicate_sink_batch_refused")
            contradictions.append(f"duplicate_sink_batch:{sid}")
            continue
        seen_sink_ids.add(sid)
        _check_freshness(s["recorded_at_utc"], f"sink.{sid}")

        s_blocked = False
        s_unknown = False
        s_partial = False
        red_ks = None
        if s["sink_key_schema"] is not None:
            red_ks, kh = redact_identifiers(s["sink_key_schema"])
            if kh:
                s_blocked = True
                refusals.append("identifier_shaped_token_refused")
                contradictions.append(f"identifier_shaped_sink_key_schema:{','.join(kh)}")

        if eff_source_raw is not None and s["source_id"] != eff_source_raw:
            s_blocked = True
            refusals.append("cross_source_sink_binding_refused")
            contradictions.append(f"cross_source_sink:{sid}")
        if eff_run_id_match is not None and s["run_id"] != eff_run_id_match:
            s_blocked = True
            refusals.append("cross_run_sink_binding_refused")
            contradictions.append(f"cross_run_sink:{sid}")

        # Write completion timestamp ordering against checkpoint-after (probe #5).
        if s["write_completed_at_utc"] is None:
            s_unknown = True
            missing_gate_count += 1
            reasons.append("missing_sink_write_completed_at")
        else:
            w_dt = _check_freshness(s["write_completed_at_utc"], f"sink.{sid}.write_completed_at_utc")
            if w_dt is not None and after_ck is not None and after_ck["recorded_at_utc"] is not None:
                after_dt = parse_iso_utc(after_ck["recorded_at_utc"], "checkpoint.after")
                if after_dt < w_dt:
                    s_blocked = True
                    refusals.append("checkpoint_before_sink_write_refused")
                    contradictions.append(f"checkpoint_after_before_sink_write:{sid}")
            if w_dt is not None and run_start_dt is not None and w_dt < run_start_dt:
                s_blocked = True
                refusals.append("sink_write_before_run_start_refused")
                contradictions.append(f"sink_write_before_run_start:{sid}")

        mw = s["messages_written"]
        mq = s["messages_quarantined"]
        fc = s["failure_count"]
        uk = s["unique_sink_key_count"]
        if mw is None or mq is None:
            s_unknown = True
            missing_gate_count += 1
            reasons.append("missing_sink_message_counts")
        else:
            total_messages_written += mw
            total_messages_quarantined += mq

        if fc is not None and fc > 0 and (mq is None or mq < fc):
            s_blocked = True
            refusals.append("dropped_quarantine_refused")
            contradictions.append(f"dropped_quarantine:{sid}:failures={fc},quarantined={mq}")
        if mq is not None and mq > 0 and (fc is None or fc == 0):
            s_blocked = True
            refusals.append("quarantine_without_failure_count_refused")
            contradictions.append(f"quarantine_without_failure_count:{sid}:quarantined={mq},failures={fc}")
        if mw == 0 and (mq is None or mq == 0) and (fc is None or fc == 0):
            if s["idempotent_claimed"]:
                s_blocked = True
                refusals.append("ghost_zero_sink_refused")
                contradictions.append(f"ghost_zero_sink_batch:{sid}")
            else:
                s_unknown = True
                missing_gate_count += 1
                reasons.append("ghost_zero_sink_batch")

        # Idempotent sink evidence (no label-only pass, no placeholder schema, no degenerate digest/key count).
        mode_ok = s["idempotency_mode"] in VALID_IDEMPOTENCY_MODES
        schema_ok = _is_valid_sink_key_schema(s["sink_key_schema"])
        if s["sink_key_schema"] is not None and not schema_ok:
            contradictions.append(f"degenerate_sink_key_schema:{sid}")
            if s["idempotent_claimed"]:
                s_blocked = True
                refusals.append("degenerate_sink_key_schema_refused")
        digest_degenerate = s["sink_key_digest"] is not None and _is_degenerate_sha256(s["sink_key_digest"])
        digest_ok = s["sink_key_digest"] is not None and not digest_degenerate
        if digest_degenerate:
            contradictions.append(f"degenerate_sink_key_digest:{sid}")
            if s["idempotent_claimed"]:
                s_blocked = True
                refusals.append("degenerate_sink_key_digest_refused")
        if mw is not None and mw >= eff_policy["min_messages_for_sink_uniqueness"]:
            if uk is None or uk == 0 or uk == 1:
                uk_ok = False
                if s["idempotent_claimed"]:
                    s_blocked = True
                    refusals.append("degenerate_sink_key_count_refused")
                    contradictions.append(f"degenerate_sink_key_count:{sid}:uk={uk},written={mw}")
                else:
                    s_unknown = True
                    missing_gate_count += 1
                    reasons.append("degenerate_sink_key_count")
            elif uk != mw:
                uk_ok = False
                s_partial = True
                is_partial_shape = True
                reasons.append("sink_key_count_mismatch")
                contradictions.append(f"sink_key_count_mismatch:{sid}:uk={uk},written={mw}")
            else:
                uk_ok = True
        elif mw == 0:
            uk_ok = uk in (0, None)
        else:
            uk_ok = uk is not None and uk == mw

        if not (mode_ok and schema_ok and digest_ok):
            if s["idempotent_claimed"]:
                s_blocked = True
                refusals.append("label_only_idempotency_refused")
                contradictions.append(f"label_only_idempotency:{sid}")
            else:
                s_unknown = True
                missing_gate_count += 1
                reasons.append("missing_idempotent_sink_evidence")

        if s_blocked:
            sink_ok_all = False
            s_status = "blocked"
        elif s_unknown:
            sink_ok_all = False
            has_unknown_sink = True
            s_status = "unknown"
        elif s_partial or not uk_ok:
            sink_ok_all = False
            has_partial_sink = True
            s_status = "partial"
        else:
            s_status = "verified"

        sink_audits.append(
            {
                "sink_batch_id": sid,
                "idempotency_mode": s["idempotency_mode"],
                "idempotent_claimed": s["idempotent_claimed"],
                "sink_key_schema": red_ks,
                "sink_key_digest_present": digest_ok,
                "unique_sink_key_count": uk,
                "messages_written": mw,
                "messages_quarantined": mq,
                "failure_count": fc,
                "write_completed_at_utc": s["write_completed_at_utc"],
                "sink_status": s_status,
                "absence_claimable": False,
            }
        )

    idempotent_sink_verified = bool(norm_sinks) and sink_ok_all
    if not norm_sinks:
        missing_gate_count += 1
        reasons.append("missing_sink_batch_evidence")

    # 5. Run-level reconciliation: messages_read == messages_written + messages_quarantined and bound value checks.
    if norm_run is not None and norm_run["max_messages_bound"] is not None and total_messages_read > norm_run["max_messages_bound"]:
        refusals.append("max_messages_bound_exceeded_refused")
        contradictions.append(f"max_messages_read_exceeds_bound:{total_messages_read}>{norm_run['max_messages_bound']}")
    if norm_parts and norm_sinks:
        if part_written_sum is not None and part_written_sum != total_messages_written:
            refusals.append("partition_sink_written_mismatch_refused")
            contradictions.append(f"partition_vs_sink_written:{part_written_sum}!={total_messages_written}")
        if part_quar_sum is not None and part_quar_sum != total_messages_quarantined:
            refusals.append("partition_sink_quarantined_mismatch_refused")
            contradictions.append(f"partition_vs_sink_quarantined:{part_quar_sum}!={total_messages_quarantined}")
        if total_messages_written + total_messages_quarantined < total_messages_read:
            checkpoint_ahead_count += 1
            refusals.append("checkpoint_ahead_of_sink_refused")
            contradictions.append(
                f"checkpoint_ahead_of_sink_total:{total_messages_written}+{total_messages_quarantined}<{total_messages_read}"
            )
        elif total_messages_written + total_messages_quarantined > total_messages_read:
            is_partial_shape = True
            reasons.append("read_write_quarantine_mismatch")
            contradictions.append(
                f"read_write_quarantine_mismatch:{total_messages_written}+{total_messages_quarantined}>{total_messages_read}"
            )

    # Supplied run-level declared counts must never disagree with derived counts.
    if norm_run is not None:
        supplied_checks = (
            ("declared_messages_read", total_messages_read),
            ("declared_messages_written", total_messages_written),
            ("declared_messages_quarantined", total_messages_quarantined),
            ("declared_gap_count", total_gap_count),
            ("declared_duplicate_count", total_duplicate_count),
        )
        for field, derived in supplied_checks:
            val = norm_run[field]
            if val is not None and val != derived:
                refusals.append("supplied_count_mismatch_refused")
                contradictions.append(f"{field}_mismatch:{val}!={derived}")

    # 6. Completeness-shape denominator probes (#1 & #2): partition total & expected messages.
    unique_part_count = len(seen_pids)
    if decl_total_parts is not None:
        if decl_total_parts == 0:
            reasons.append("declared_total_partitions_zero")
            contradictions.append("declared_total_partitions_zero")
        elif decl_total_parts != unique_part_count:
            is_partial_shape = True
            reasons.append("declared_total_partitions_mismatch")
            contradictions.append(f"declared_total_partitions_mismatch:{decl_total_parts}!={unique_part_count}")
            if _is_whole_scope(eff_scope_combined) and unique_part_count < decl_total_parts:
                refusals.append("subset_presented_whole_refused")
                contradictions.append("partition_subset_presented_as_whole")
    else:
        if _is_whole_scope(eff_scope_combined) or claimed_guarantee == "exactly_once":
            reasons.append("whole_scope_missing_partition_denominator")
            contradictions.append("missing_declared_total_partitions")

    if decl_expected_msgs is not None:
        if decl_expected_msgs == 0 and total_messages_read > 0:
            is_partial_shape = True
            reasons.append("declared_expected_messages_mismatch")
            contradictions.append(f"declared_expected_messages_zero_with_reads:{total_messages_read}")
        elif decl_expected_msgs == 0:
            reasons.append("declared_expected_messages_zero")
            contradictions.append("declared_expected_messages_zero")
        elif decl_expected_msgs != total_messages_read:
            is_partial_shape = True
            reasons.append("declared_expected_messages_mismatch")
            contradictions.append(f"declared_expected_messages_mismatch:{decl_expected_msgs}!={total_messages_read}")
    elif _is_whole_scope(eff_scope_combined) or claimed_guarantee == "exactly_once":
        reasons.append("missing_expected_messages_denominator")
        contradictions.append("missing_declared_expected_messages")

    refusals_sorted = sorted(set(refusals))
    missing_core = eff_rid is None or eff_surf is None or eff_node is None or as_of_dt is None or norm_run is None
    has_unknown_part = any(pa["partition_status"] == "unknown" for pa in partition_audits)
    has_partial_part = any(pa["partition_status"] == "at_least_once_partial" for pa in partition_audits)
    decl_zero = decl_total_parts == 0 or (decl_expected_msgs == 0 and total_messages_read == 0)
    missing_denom = (
        "whole_scope_missing_partition_denominator" in reasons
        or "missing_expected_messages_denominator" in reasons
    )

    if refusals_sorted:
        verdict = "blocked_ingest_violation"
        derived_guarantee = "blocked"
        claim_blocked = True
        partial = True
        for pa in partition_audits:
            if pa["partition_status"] == "contiguous_verified":
                pa["partition_status"] = "blocked"
        for sa in sink_audits:
            if sa["sink_status"] == "verified":
                sa["sink_status"] = "blocked"
    elif (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or has_expiry_unknown
        or has_unknown_part
        or has_unknown_sink
        or not partition_audits
        or not sink_audits
        or not trigger_bounded
        or decl_zero
        or missing_denom
    ):
        verdict = "unknown_incomplete"
        derived_guarantee = "unknown"
        claim_blocked = True
        partial = True
    elif (
        is_partial_shape
        or has_partial_part
        or has_partial_sink
        or total_gap_count > 0
        or total_duplicate_count > 0
        or not idempotent_sink_verified
        or total_messages_written + total_messages_quarantined != total_messages_read
    ):
        verdict = "at_least_once_partial"
        derived_guarantee = "at_least_once"
        claim_blocked = True
        partial = True
    else:
        verdict = "exactly_once_verified"
        derived_guarantee = "exactly_once"
        claim_blocked = False
        partial = False

    if claimed_guarantee == "exactly_once" and verdict != "exactly_once_verified":
        contradictions.append(f"claimed_exactly_once_contradicts_{verdict}")
    if eff_lbl is not None:
        nl = _norm_key(eff_lbl)
        if nl in FAVOURABLE_LABELS and verdict != "exactly_once_verified":
            contradictions.append(f"favourable_label_{nl}_contradicts_{verdict}")
        if is_stale and nl in ("live", "fresh", "complete"):
            contradictions.append(f"stale_ingest_presented_{nl}")

    denom = {
        "checkpoint_record_count": len(norm_cks),
        "partition_record_count": len(norm_parts),
        "unique_partition_count": unique_part_count,
        "duplicate_partition_record_count": duplicate_partition_record_count,
        "declared_total_partitions": decl_total_parts if decl_total_parts is not None else 0,
        "sink_batch_record_count": len(norm_sinks),
        "unique_sink_batch_count": len(seen_sink_ids),
        "duplicate_sink_batch_record_count": duplicate_sink_batch_record_count,
        "messages_read": total_messages_read,
        "messages_written": total_messages_written,
        "messages_quarantined": total_messages_quarantined,
        "offset_span_total": total_offset_span,
        "gap_count": total_gap_count,
        "duplicate_count": total_duplicate_count,
        "expired_offset_count": total_expired_offset_count,
        "regression_count": regression_count,
        "checkpoint_ahead_count": checkpoint_ahead_count,
        "stale_record_count": stale_record_count,
        "future_record_count": future_record_count,
        "unsealed_record_count": unsealed_record_count,
        "missing_gate_count": missing_gate_count,
    }

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveats_sorted = sorted(set(caveats))

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="checkpointed_stream_ingest",
        candidate_verdict=verdict,
        records={"run": run, "checkpoints": checkpoints, "partition_offsets": partition_offsets, "sink_batches": sink_batches},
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
        "source_id": source_id,
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "derived_delivery_guarantee": derived_guarantee,
        "claimed_delivery_guarantee": claimed_guarantee,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "replay_detected": replay_detected,
        "is_stale": is_stale,
        "trigger_mode": trigger_mode,
        "trigger_bounded": trigger_bounded,
        "idempotent_sink_verified": idempotent_sink_verified,
        "prior_checkpoint_digest": prior_ck["checkpoint_digest"] if prior_ck is not None else None,
        "checkpoint_before_digest": before_ck["checkpoint_digest"] if before_ck is not None else None,
        "checkpoint_after_digest": after_ck["checkpoint_digest"] if after_ck is not None else None,
        "partition_audits": partition_audits,
        "sink_audits": sink_audits,
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope_combined,
        "declared_total_partitions": decl_total_parts,
        "declared_expected_messages": decl_expected_msgs,
        "refusals": refusals_sorted,
        "reasons": reasons_sorted,
        "contradictions": contradictions_sorted,
        "caveats": caveats_sorted,
        "label_contradicts_shape": bool(contradictions_sorted),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(STREAM_INGEST_LIMITATIONS),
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
        raise StreamIngestFailure("type_error", "report must be a mapping")
    unk = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unk:
        raise StreamIngestFailure("unknown_key", f"Unknown key(s) in report: {unk}")
    miss = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if miss:
        raise StreamIngestFailure("missing_report_fields", f"Evaluation report missing field(s): {miss}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise StreamIngestFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "live_connectors_executed"):
        if report[must_false] is not False:
            raise StreamIngestFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "offline_records_only",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise StreamIngestFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise StreamIngestFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise StreamIngestFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise StreamIngestFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise StreamIngestFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise StreamIngestFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise StreamIngestFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise StreamIngestFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise StreamIngestFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise StreamIngestFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    for bf in ("claim_blocked", "partial", "replay_detected", "is_stale", "trigger_bounded", "idempotent_sink_verified", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise StreamIngestFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise StreamIngestFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES and report["surface"] != "unknown":
        raise StreamIngestFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise StreamIngestFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise StreamIngestFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)

    pa_list = report["partition_audits"]
    sa_list = report["sink_audits"]
    if not isinstance(pa_list, list) or not isinstance(sa_list, list):
        raise StreamIngestFailure("type_error", "partition_audits/sink_audits must be lists")

    sum_read = 0
    sum_span = 0
    sum_gap = 0
    sum_dup = 0
    sum_exp = 0
    for pa in pa_list:
        if not isinstance(pa, Mapping) or set(pa.keys()) != REQUIRED_PARTITION_AUDIT_KEYS:
            raise StreamIngestFailure("missing_report_fields", "partition_audit missing/unknown keys")
        if pa["absence_claimable"] is not False:
            raise StreamIngestFailure("invariant_violation", "partition_audit.absence_claimable must be false")
        if pa["messages_read"] is not None:
            sum_read += pa["messages_read"]
        if pa["offset_span"] is not None:
            sum_span += pa["offset_span"]
        sum_gap += pa["derived_gap_count"]
        sum_dup += pa["derived_duplicate_count"]
        sum_exp += pa["derived_expired_offset_count"]

    sum_written = 0
    sum_quar = 0
    for sa in sa_list:
        if not isinstance(sa, Mapping) or set(sa.keys()) != REQUIRED_SINK_AUDIT_KEYS:
            raise StreamIngestFailure("missing_report_fields", "sink_audit missing/unknown keys")
        if sa["absence_claimable"] is not False:
            raise StreamIngestFailure("invariant_violation", "sink_audit.absence_claimable must be false")
        if sa["messages_written"] is not None:
            sum_written += sa["messages_written"]
        if sa["messages_quarantined"] is not None:
            sum_quar += sa["messages_quarantined"]

    if len(pa_list) != denom["unique_partition_count"]:
        raise StreamIngestFailure("rederivation_mismatch", "partition_audits count disagrees with denominator")
    if len(sa_list) != denom["unique_sink_batch_count"]:
        raise StreamIngestFailure("rederivation_mismatch", "sink_audits count disagrees with denominator")
    if sum_read != denom["messages_read"] or sum_span != denom["offset_span_total"]:
        raise StreamIngestFailure("rederivation_mismatch", "partition read/span disagrees with denominator")
    if sum_gap != denom["gap_count"] or sum_dup != denom["duplicate_count"] or sum_exp != denom["expired_offset_count"]:
        raise StreamIngestFailure("rederivation_mismatch", "gap/duplicate/expired counts disagree with partition_audits")
    if sum_written != denom["messages_written"] or sum_quar != denom["messages_quarantined"]:
        raise StreamIngestFailure("rederivation_mismatch", "sink written/quarantined disagrees with denominator")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise StreamIngestFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    leaks = _scan_report_for_unmasked_identifiers(report)
    if leaks:
        raise StreamIngestFailure("unmasked_identifier_leak", f"Unmasked identifier(s) in report: {leaks}")

    if verdict == "exactly_once_verified":
        if (
            report["derived_delivery_guarantee"] != "exactly_once"
            or report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["replay_detected"] is not False
            or report["is_stale"] is not False
            or report["trigger_bounded"] is not True
            or report["idempotent_sink_verified"] is not True
            or report["surface"] not in VALID_SURFACES
            or report["as_of_utc"] is None
            or report["refusals"]
            or report["declared_total_partitions"] is None
            or report["declared_total_partitions"] <= 0
            or report["declared_total_partitions"] != denom["unique_partition_count"]
            or report["declared_expected_messages"] is None
            or report["declared_expected_messages"] != denom["messages_read"]
            or denom["messages_written"] + denom["messages_quarantined"] != denom["messages_read"]
            or denom["offset_span_total"] != denom["messages_read"]
            or denom["gap_count"] > 0
            or denom["duplicate_count"] > 0
            or denom["expired_offset_count"] > 0
            or denom["regression_count"] > 0
            or denom["checkpoint_ahead_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["future_record_count"] > 0
            or not pa_list
            or not sa_list
            or any(pa["partition_status"] != "contiguous_verified" for pa in pa_list)
            or any(sa["sink_status"] != "verified" for sa in sa_list)
            or any(
                not sa["sink_key_digest_present"]
                or not _is_valid_sink_key_schema(sa["sink_key_schema"])
                or (
                    sa["messages_quarantined"] is not None
                    and sa["messages_quarantined"] > 0
                    and (sa["failure_count"] is None or sa["failure_count"] == 0)
                )
                or (
                    sa["messages_written"] == 0
                    and sa["messages_quarantined"] in (0, None)
                    and sa["failure_count"] in (0, None)
                )
                for sa in sa_list
            )
        ):
            raise StreamIngestFailure("rederivation_mismatch", "exactly_once_verified invariants violated")
    else:
        if report["claim_blocked"] is not True or report["partial"] is not True:
            raise StreamIngestFailure("rederivation_mismatch", f"verdict {verdict!r} must set claim_blocked=true and partial=true")
        if verdict == "blocked_ingest_violation":
            if any(pa["partition_status"] == "contiguous_verified" for pa in pa_list):
                raise StreamIngestFailure("rederivation_mismatch", "blocked_ingest_violation cannot retain contiguous_verified partition")
            if any(sa["sink_status"] == "verified" for sa in sa_list):
                raise StreamIngestFailure("rederivation_mismatch", "blocked_ingest_violation cannot retain verified sink batch")


def verify_stream_ingest(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    run: Mapping[str, Any] | None = None,
    checkpoints: Sequence[Mapping[str, Any]] | None = None,
    partition_offsets: Sequence[Mapping[str, Any]] | None = None,
    sink_batches: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, cross-checks, and source re-derivation when source records are supplied."""
    _verify_report_internal_consistency(report)
    if run is None and checkpoints is None and partition_offsets is None and sink_batches is None:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise StreamIngestFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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
    expected = evaluate_stream_ingest(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        run=run,
        checkpoints=checkpoints,
        partition_offsets=partition_offsets,
        sink_batches=sink_batches,
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise StreamIngestFailure(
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
            raise StreamIngestFailure("type_error", "verify_source must be a mapping")
        v = verify_stream_ingest(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_stream_ingest_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples verbatim."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"checkpointed_stream_ingest:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "csi_run_id", str(report["run_id"]))
    _add(subj, "csi_surface", str(report["surface"]))
    _add(subj, "csi_source_id", str(report["source_id"]))
    _add(subj, "csi_verdict", str(report["verdict"]))
    _add(subj, "csi_derived_delivery_guarantee", str(report["derived_delivery_guarantee"]))
    _add(subj, "csi_claimed_delivery_guarantee", str(report["claimed_delivery_guarantee"]))
    _add(subj, "csi_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "csi_partial", str(bool(report["partial"])).lower())
    _add(subj, "csi_replay_detected", str(bool(report["replay_detected"])).lower())
    _add(subj, "csi_trigger_mode", str(report["trigger_mode"]))
    _add(subj, "csi_trigger_bounded", str(bool(report["trigger_bounded"])).lower())
    _add(subj, "csi_idempotent_sink_verified", str(bool(report["idempotent_sink_verified"])).lower())
    _add(subj, "csi_live_connectors_executed", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"csi_{k}", str(d[k]))
    for pa in report["partition_audits"]:
        psj = f"{subj}:partition:{pa['partition_id']}"
        _add(psj, "csi_partition_status", str(pa["partition_status"]))
        _add(psj, "csi_offset_before", "null" if pa["offset_before"] is None else str(pa["offset_before"]))
        _add(psj, "csi_offset_after", "null" if pa["offset_after"] is None else str(pa["offset_after"]))
        _add(psj, "csi_messages_read", "null" if pa["messages_read"] is None else str(pa["messages_read"]))
        _add(psj, "csi_derived_gap_count", str(pa["derived_gap_count"]))
        _add(psj, "csi_derived_duplicate_count", str(pa["derived_duplicate_count"]))
        _add(psj, "csi_expired_offset_gap_unknown", str(bool(pa["expired_offset_gap_unknown"])).lower())
        _add(psj, "csi_part_absence_claimable", "false")
    for sa in report["sink_audits"]:
        ssj = f"{subj}:sink:{sa['sink_batch_id']}"
        _add(ssj, "csi_sink_status", str(sa["sink_status"]))
        _add(ssj, "csi_idempotency_mode", str(sa["idempotency_mode"]))
        _add(ssj, "csi_sink_key_digest_present", str(bool(sa["sink_key_digest_present"])).lower())
        _add(ssj, "csi_sink_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "csi_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "csi_contradiction", str(c))
    _add(subj, "csi_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "csi_export_verification", export_verification)
    _add(subj, "csi_absence_claimable", "false")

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
        "source_id": report["source_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "derived_delivery_guarantee": report["derived_delivery_guarantee"],
        "claimed_delivery_guarantee": report["claimed_delivery_guarantee"],
        "claim_blocked": report["claim_blocked"],
        "partial": report["partial"],
        "replay_detected": report["replay_detected"],
        "is_stale": report["is_stale"],
        "trigger_bounded": report["trigger_bounded"],
        "idempotent_sink_verified": report["idempotent_sink_verified"],
        "partition_audits": list(report["partition_audits"]),
        "sink_audits": list(report["sink_audits"]),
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
    proj["ingest_exactly_once_usable"] = report["verdict"] == "exactly_once_verified" and not report["claim_blocked"]
    proj["replay_quarantined"] = report["replay_detected"]
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="model_gateway", verify_source=verify_source)
    proj["safe_to_claim_exactly_once"] = report["verdict"] == "exactly_once_verified" and not report["claim_blocked"]
    proj["must_disclose_partial_or_replay"] = report["partial"] or report["replay_detected"]
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["gap_count"] = report["denominator"]["gap_count"]
    proj["duplicate_count"] = report["denominator"]["duplicate_count"]
    proj["expired_offset_count"] = report["denominator"]["expired_offset_count"]
    proj["regression_count"] = report["denominator"]["regression_count"]
    proj["checkpoint_ahead_count"] = report["denominator"]["checkpoint_ahead_count"]
    return proj
