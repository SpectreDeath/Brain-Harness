"""Pure-stdlib snapshot as-of query and before/after diff evaluator (Medallion #5).

Original pure-stdlib implementation inspired by the *concept* of Iceberg
snapshot-per-write registries, atomic metastore current-pointer commits,
``FOR VERSION AS OF`` time-travel queries, and no-snapshot-on-no-change writes
(``medallion-mining-2026-12-27.md`` #5 — no code copied, no
Spark/Presto/Kafka/Iceberg/watsonx stack adopted, no live connectors or streams
executed; manifests parsed strictly as inert JSON data and never executed):

- **Snapshot registry & atomic pointer commit model**: every snapshot records
  ``source_id``, ``snapshot_id``, ``parent_id``, ``created_at_utc``,
  ``row_count``, ``unique_key_count``, ``snapshot_digest``, ``status``
  (strictly allowlisted ``active`` / ``expired`` / ``compacted``), and optional
  canonical ``entries`` (``[{key, row_hash}, ...]``). Current pointers are
  explicit atomic commit records (offline model) naming ``previous_snapshot_id``
  and ``snapshot_id``. Parent chains are checked for missing parents, cycles,
  and child-before-parent timestamp inversions; future snapshots are refused.
- **As-of query resolution**: ``at_time`` selects the latest non-future snapshot
  at or before ``requested_as_of_utc`` per source; ``at_version`` resolves the
  explicitly requested ``snapshot_id`` per source. Missing, expired, or
  compacted snapshots resolve strictly to ``unknown`` — NEVER silently served
  from the current pointer. Mixed-age sources are always named per source with
  ``mixed_age_sources=True`` and ``single_instant_consistent=False``; claiming
  single-instant consistency over mixed-age sources is refused.
- **Derived before/after diff**: when two snapshots carry ``entries``, the
  before/after diff (added/removed/changed/unchanged keys and counts) is
  derived deterministically and reconciled against both snapshots' row counts.
  Caller-supplied diffs are never trusted and any disagreement is refused.
- **No-change write discipline**: identical digest/row-count child snapshots
  and write events creating a snapshot when nothing changed are refused
  (``no_change_snapshot_fabricated_refused``). Honest no-change write events
  with ``snapshot_created=False`` yield ``snapshot_noop_verified``.
- **Completeness-shape & evidence probes**: whole-catalog/fleetwide claims
  without ``declared_total_sources`` (or ``== 0``) read ``unknown_incomplete``;
  declared denominator mismatches in either direction are flagged and block
  completion; mode/status/commit_mode fields use exact allowlists (``none``,
  ``skip``, ``TODO``, ``n/a``, and alias variants resolve to ``unknown``);
  absent/degenerate ``unique_key_count`` blocks claims.
- **Identifier screening**: emails, ``user@host``, extended-TLD hostnames,
  ``/home/<user>/``, ``/Users/<user>/``, Windows user paths, URLs, MACs,
  UUIDs, SSNs, phones, and IPs in snapshot entry keys or diff keys are refused
  and redacted on every surface (report, KG, projections).
- **Unkeyed SHA-256 seals** (``snppl:`` / ``snpsn:`` / ``snppt:`` / ``snpwe:`` /
  ``snpqy:`` / ``snpev:``) are tamper-evident checksums, not keyed cryptographic
  signatures. Verifier, KG export, and projections cross-check internal
  consistency (explicitly labeled ``seal_and_shape_only_not_source_rederived``
  when no source records are supplied) and fully re-derive when source records
  are supplied.
- ``absence_claimable`` is strictly ``False`` on every verdict, record, source
  resolution, diff audit, projection, and KG triple.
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

POLICY_SCHEMA = "snapshot_asof.policy/1"
SNAPSHOT_SCHEMA = "snapshot_asof.snapshot/1"
POINTER_SCHEMA = "snapshot_asof.pointer/1"
WRITE_EVENT_SCHEMA = "snapshot_asof.write_event/1"
QUERY_SCHEMA = "snapshot_asof.query/1"
EVALUATION_SCHEMA = "snapshot_asof.evaluation/1"
KG_TRIPLES_SCHEMA = "snapshot_asof.kg_triples/1"

POLICY_SEAL_PREFIX = "snppl:"
SNAPSHOT_SEAL_PREFIX = "snpsn:"
POINTER_SEAL_PREFIX = "snppt:"
WRITE_EVENT_SEAL_PREFIX = "snpwe:"
QUERY_SEAL_PREFIX = "snpqy:"
EVAL_SEAL_PREFIX = "snpev:"
DIGEST_PREFIX = "sha256:"

WIRED_SURFACES: tuple[str, ...] = (
    "portal_hub",
    "model_gateway",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_iceberg_rest_catalog",
    "live_delta_transaction_log",
    "live_nessie_branch_catalog",
    "live_spark_time_travel_query",
    "live_kafka_compacted_topic_log",
)

SNAPSHOT_STATUSES: frozenset[str] = frozenset({"active", "expired", "compacted"})
QUERY_MODES: frozenset[str] = frozenset({"at_time", "at_version", "diff_snapshots"})
COMMIT_MODES: frozenset[str] = frozenset({"atomic_cas", "atomic_rename"})
VERDICTS: frozenset[str] = frozenset(
    {
        "snapshot_asof_verified",
        "snapshot_noop_verified",
        "snapshot_partial_incomplete",
        "unknown_incomplete",
        "blocked_snapshot_violation",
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
        "atomic",
        "consistent",
        "synchronized",
        "synchronised",
        "singleinstant",
        "simultaneous",
        "all",
        "catalog",
        "fleetwide",
        "whole",
        "totality",
        "absent",
        "noop",
    }
)

SINGLE_INSTANT_LABELS: frozenset[str] = frozenset(
    {
        "atomic",
        "consistent",
        "synchronized",
        "synchronised",
        "singleinstant",
        "simultaneous",
        "sameinstant",
        "snapshotconsistent",
    }
)

WHOLE_SCOPE_TOKENS: frozenset[str] = frozenset(
    {
        "all",
        "allsources",
        "alldatasets",
        "alltables",
        "allsnapshots",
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
        "fullcatalog",
        "whole",
        "entire",
        "everything",
        "replace",
        "replaceall",
        "lakewide",
        "hubwide",
    }
)

SNAPSHOT_ASOF_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (snppl:/snpsn:/snppt:/snpwe:/snpqy:/snpev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Snapshot registries, atomic pointer commit records, write events, entry hashes, and timestamps are offline provenance claims, not live metastore or object-store attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, source resolution, diff audit, projection, and KG triple; missing, expired, or compacted snapshots always resolve to unknown, never silently to current data.",
    "Pure-stdlib offline evaluator only (manifests parsed as inert JSON data, never executed); live_iceberg_rest_catalog, live_delta_transaction_log, live_nessie_branch_catalog, live_spark_time_travel_query, and live_kafka_compacted_topic_log are de-scoped pending a separate bounds decision.",
    "No Spark, Presto/Trino, Kafka, Iceberg, Nessie, Flink, Delta Lake, or watsonx dependency or code is adopted; snapshot-per-write and atomic pointer commit semantics are evaluated purely as offline receipts.",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived. Internal cross-checks verify age_spread_seconds, mixed_age_sources, source_resolutions freshness/pointer presence, diff_audit counts, denominator bounds against policy ceilings, and minimum snapshot_record_count; however, within policy bounds, a self-consistently re-sealed no-source forgery carrying an inflated snapshot_record_count (above the referenced resolution/diff minimum), a valid-format fresh forged created_at_utc, a ghost snapshot_id, or a swapped query_id/declared_scope cannot be distinguished without source records (source re-derivation rejects all of them).",
    "Identifier-shaped entry keys (emails, user@host, extended-TLD hostnames, /home/<user>/, /Users/<user>/, Windows user paths, URLs, MACs, UUIDs, SSNs, phones, IPs) are refused (identifier_shaped_entry_key_refused) and redacted across report, KG triples, and projections.",
    "max_sources is bounded to [1, 256], max_snapshots to [1, 1024], max_entries_per_snapshot to [1, 10000], max_write_events to [1, 1024], max_record_age_seconds to [60, 604800]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_SHA256_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^snppl:[0-9a-f]{64}$")
_SNAPSHOT_SEAL_RX = re.compile(r"^snpsn:[0-9a-f]{64}$")
_POINTER_SEAL_RX = re.compile(r"^snppt:[0-9a-f]{64}$")
_WRITE_EVENT_SEAL_RX = re.compile(r"^snpwe:[0-9a-f]{64}$")
_QUERY_SEAL_RX = re.compile(r"^snpqy:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^snpev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

_OWN_SEAL_RX = re.compile(r"^(?:snppl|snpsn|snppt|snpwe|snpqy|snpev|sha256):[0-9a-f]{64}$")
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
MAX_SOURCES_FLOOR = 1
MAX_SOURCES_CEILING = 256
MAX_SNAPSHOTS_FLOOR = 1
MAX_SNAPSHOTS_CEILING = 1_024
MAX_ENTRIES_FLOOR = 1
MAX_ENTRIES_CEILING = 10_000
MAX_WRITE_EVENTS_FLOOR = 1
MAX_WRITE_EVENTS_CEILING = 1_024
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 604_800
MAX_ROW_COUNT_CEILING = 10_000_000

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_missing_as_current",
    "allow_expired_snapshot",
    "allow_mixed_age_as_single_instant",
    "allow_supplied_diff_trust",
    "allow_no_change_snapshot",
    "allow_broken_parent_chain",
    "allow_future_snapshot",
    "allow_subset_as_catalog",
    "allow_unsealed_record",
    "skip_record_seal",
    "skip_verification",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_missing_as_current": False,
    "allow_expired_snapshot": False,
    "allow_mixed_age_as_single_instant": False,
    "allow_supplied_diff_trust": False,
    "allow_no_change_snapshot": False,
    "allow_broken_parent_chain": False,
    "allow_future_snapshot": False,
    "allow_subset_as_catalog": False,
    "allow_unsealed_record": False,
    "skip_record_seal": False,
    "skip_verification": False,
    "trust_label": False,
    "max_sources": 64,
    "max_snapshots": 256,
    "max_entries_per_snapshot": 1_000,
    "max_write_events": 256,
    "max_record_age_seconds": 86_400,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_ENTRY_KEYS: frozenset[str] = frozenset({"key", "row_hash"})
REQUIRED_SNAPSHOT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "source_id",
        "snapshot_id",
        "parent_id",
        "created_at_utc",
        "row_count",
        "unique_key_count",
        "snapshot_digest",
        "status",
        "snapshot_seal",
    }
)
ALLOWED_SNAPSHOT_KEYS: frozenset[str] = REQUIRED_SNAPSHOT_KEYS | frozenset({"entries", "declared_label"})

REQUIRED_POINTER_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "source_id",
        "snapshot_id",
        "previous_snapshot_id",
        "committed_at_utc",
        "commit_mode",
        "pointer_seal",
    }
)
ALLOWED_POINTER_KEYS: frozenset[str] = REQUIRED_POINTER_KEYS

REQUIRED_WRITE_EVENT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "source_id",
        "write_id",
        "before_digest",
        "after_digest",
        "previous_snapshot_id",
        "resulting_snapshot_id",
        "snapshot_created",
        "recorded_at_utc",
        "write_event_seal",
    }
)
ALLOWED_WRITE_EVENT_KEYS: frozenset[str] = REQUIRED_WRITE_EVENT_KEYS

REQUIRED_SUPPLIED_DIFF_KEYS: frozenset[str] = frozenset(
    {"added_count", "removed_count", "changed_count", "unchanged_count"}
)
ALLOWED_SUPPLIED_DIFF_KEYS: frozenset[str] = REQUIRED_SUPPLIED_DIFF_KEYS | frozenset(
    {"before_row_count", "after_row_count"}
)

REQUIRED_QUERY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "query_id",
        "query_mode",
        "sources",
        "query_seal",
    }
)
ALLOWED_QUERY_KEYS: frozenset[str] = REQUIRED_QUERY_KEYS | frozenset(
    {
        "requested_as_of_utc",
        "requested_versions",
        "diff_source_id",
        "diff_from_snapshot_id",
        "diff_to_snapshot_id",
        "supplied_diff",
        "single_instant_claim",
        "declared_total_sources",
        "declared_label",
        "declared_scope",
    }
)

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "requested_source_count",
        "resolved_active_count",
        "resolved_unknown_count",
        "expired_or_compacted_count",
        "missing_snapshot_count",
        "snapshot_record_count",
        "pointer_record_count",
        "write_event_count",
        "noop_write_count",
        "no_change_snapshot_fabricated_count",
        "broken_parent_chain_count",
        "future_snapshot_count",
        "supplied_diff_mismatch_count",
        "unsealed_record_count",
        "missing_gate_count",
    }
)

REQUIRED_DIFF_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "status",
        "source_id",
        "from_snapshot_id",
        "to_snapshot_id",
        "before_row_count",
        "after_row_count",
        "added_count",
        "removed_count",
        "changed_count",
        "unchanged_count",
        "added_keys",
        "removed_keys",
        "changed_keys",
        "reconciled",
        "no_change_diff",
        "supplied_diff_checked",
        "supplied_diff_matched",
        "absence_claimable",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "query_id",
        "query_mode",
        "as_of_utc",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "is_stale",
        "mixed_age_sources",
        "single_instant_consistent",
        "age_spread_seconds",
        "no_new_snapshot",
        "source_resolutions",
        "diff_audit",
        "denominator",
        "declared_label",
        "declared_scope",
        "declared_total_sources",
        "catalog_wide_verified",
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


class SnapshotAsOfFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def digest_text(obj: Any) -> str:
    return DIGEST_PREFIX + _sha256_hex(canonical_json(obj))


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise SnapshotAsOfFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_nonfinite(token: str) -> Any:
    raise SnapshotAsOfFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw: str) -> Any:
    if not isinstance(raw, str):
        raise SnapshotAsOfFailure("type_error", "JSON input must be a str")
    if len(raw.encode("utf-8")) > MAX_JSON_BYTES:
        raise SnapshotAsOfFailure("out_of_bounds", f"JSON exceeds {MAX_JSON_BYTES} bytes")
    try:
        return json.loads(raw, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_nonfinite)
    except SnapshotAsOfFailure:
        raise
    except (ValueError, RecursionError) as exc:
        raise SnapshotAsOfFailure("invalid_json", f"Invalid JSON payload: {exc}") from exc


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def _is_whole_scope(scope: str | None) -> bool:
    if scope is None:
        return False
    return _norm_key(scope) in WHOLE_SCOPE_TOKENS or is_fleet_whole_scope(scope)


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


def _scan_report_for_unmasked_identifiers(report: Mapping[str, Any]) -> list[str]:
    leaks: list[str] = []
    da = report.get("diff_audit")
    if isinstance(da, Mapping):
        for kf in ("added_keys", "removed_keys", "changed_keys"):
            for idx, k in enumerate(da.get(kf) or ()):
                if isinstance(k, str):
                    _, hits = redact_identifiers(k)
                    if hits:
                        leaks.append(f"diff_audit.{kf}[{idx}]:{','.join(hits)}")
    for idx, c in enumerate(report.get("contradictions") or ()):
        if isinstance(c, str):
            _, hits = redact_identifiers(c)
            if hits:
                leaks.append(f"contradictions[{idx}]:{','.join(hits)}")
    return leaks


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise SnapshotAsOfFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int | None = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        if isinstance(val, float) and not math.isfinite(val):
            raise SnapshotAsOfFailure("non_finite_constant", f"{field} must be finite strict int")
        raise SnapshotAsOfFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise SnapshotAsOfFailure("out_of_bounds", f"{field}={val} below floor {lo}")
    if hi is not None and val > hi:
        raise SnapshotAsOfFailure("out_of_bounds", f"{field}={val} exceeds ceiling {hi}")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise SnapshotAsOfFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if not _SAFE_ID_RX.match(val):
        raise SnapshotAsOfFailure("invalid_id", f"{field} failed clean ASCII id check: {val!r}")
    return val


def _check_opt_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _check_clean_id(val, field)


def _check_opt_text(val: Any, field: str, *, max_len: int = 128) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise SnapshotAsOfFailure("type_error", f"{field} must be str or null")
    if len(val) > max_len or not val.strip() or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise SnapshotAsOfFailure("invalid_text", f"{field} must be bounded printable ASCII")
    return val.strip()


def _check_opt_sha256(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise SnapshotAsOfFailure("type_error", f"{field} must be str or null")
    if not _SHA256_DIGEST_RX.match(val):
        raise SnapshotAsOfFailure("invalid_digest", f"{field} must match sha256:<64 hex>")
    return val


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise SnapshotAsOfFailure("invalid_timestamp", f"{field} must match YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise SnapshotAsOfFailure("invalid_timestamp", f"{field} invalid calendar timestamp: {val!r}") from exc


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize policy; ``None`` resolves strictly to bounded ``DEFAULT_POLICY``."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise SnapshotAsOfFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise SnapshotAsOfFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise SnapshotAsOfFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise SnapshotAsOfFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
    for fk in POLICY_FLOOR_FLAG_KEYS:
        if fk in policy:
            if policy[fk] is None:
                raise SnapshotAsOfFailure("null_policy_field", f"policy.{fk} cannot be null")
            bv = _require_strict_bool(policy[fk], f"policy.{fk}")
            if bv is not False:
                raise SnapshotAsOfFailure("policy_floor_violation", f"policy.{fk} cannot be weakened to true")
            out[fk] = False
    bounds_spec = (
        ("max_sources", MAX_SOURCES_FLOOR, MAX_SOURCES_CEILING),
        ("max_snapshots", MAX_SNAPSHOTS_FLOOR, MAX_SNAPSHOTS_CEILING),
        ("max_entries_per_snapshot", MAX_ENTRIES_FLOOR, MAX_ENTRIES_CEILING),
        ("max_write_events", MAX_WRITE_EVENTS_FLOOR, MAX_WRITE_EVENTS_CEILING),
        ("max_record_age_seconds", MAX_RECORD_AGE_FLOOR, MAX_RECORD_AGE_CEILING),
    )
    for key, lo, hi in bounds_spec:
        if key in policy:
            if policy[key] is None:
                raise SnapshotAsOfFailure("null_policy_field", f"policy.{key} cannot be null")
            out[key] = _require_strict_int(policy[key], f"policy.{key}", lo=lo, hi=hi)
    return out


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def compute_entries_digest(entries: Sequence[Mapping[str, Any]]) -> str:
    canon = sorted(
        ({"key": str(e["key"]), "row_hash": str(e["row_hash"])} for e in entries),
        key=lambda x: (x["key"], x["row_hash"]),
    )
    return DIGEST_PREFIX + _sha256_hex(canonical_json(canon))


def compute_snapshot_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "snapshot_seal"}
    return SNAPSHOT_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_pointer_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "pointer_seal"}
    return POINTER_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_write_event_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "write_event_seal"}
    return WRITE_EVENT_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_query_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "query_seal"}
    return QUERY_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_evaluation_seal(rep: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rep.items() if k != "evaluation_seal"}
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def _normalize_entries(
    raw_entries: Sequence[Mapping[str, Any]],
    field: str,
    *,
    max_entries: int,
) -> list[dict[str, str]]:
    if isinstance(raw_entries, (str, bytes)) or not isinstance(raw_entries, Sequence):
        raise SnapshotAsOfFailure("type_error", f"{field} must be a sequence")
    if len(raw_entries) > max_entries:
        raise SnapshotAsOfFailure("out_of_bounds", f"{field} exceeds max_entries_per_snapshot={max_entries}")
    out: list[dict[str, str]] = []
    for idx, e in enumerate(raw_entries):
        if not isinstance(e, Mapping):
            raise SnapshotAsOfFailure("type_error", f"{field}[{idx}] must be a mapping")
        unk = sorted(set(e.keys()) - REQUIRED_ENTRY_KEYS)
        if unk:
            raise SnapshotAsOfFailure("unknown_key", f"Unknown key(s) in {field}[{idx}]: {unk}")
        miss = sorted(REQUIRED_ENTRY_KEYS - set(e.keys()))
        if miss:
            raise SnapshotAsOfFailure("missing_field", f"Missing key(s) in {field}[{idx}]: {miss}")
        ek = e["key"]
        if not isinstance(ek, str) or not ek.strip() or len(ek) > 256 or any(ord(ch) < 32 or ord(ch) > 126 for ch in ek):
            raise SnapshotAsOfFailure("invalid_text", f"{field}[{idx}].key must be bounded printable ASCII")
        rh = _check_opt_sha256(e["row_hash"], f"{field}[{idx}].row_hash")
        if rh is None:
            raise SnapshotAsOfFailure("invalid_digest", f"{field}[{idx}].row_hash cannot be null")
        out.append({"key": ek.strip(), "row_hash": rh})
    out.sort(key=lambda x: (x["key"], x["row_hash"]))
    return out


def build_snapshot_record(
    *,
    source_id: str,
    snapshot_id: str,
    parent_id: str | None = None,
    created_at_utc: str,
    entries: Sequence[Mapping[str, Any]] | None = None,
    row_count: int | None = None,
    unique_key_count: int | None = None,
    snapshot_digest: str | None = None,
    status: str = "active",
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Build and seal an offline snapshot registry entry."""
    parse_iso_utc(created_at_utc, "snapshot.created_at_utc")
    src = _check_clean_id(source_id, "snapshot.source_id")
    sid = _check_clean_id(snapshot_id, "snapshot.snapshot_id")
    pid = _check_opt_id(parent_id, "snapshot.parent_id")
    st_raw = _check_opt_text(status, "snapshot.status", max_len=32)
    norm_entries: list[dict[str, str]] | None = None
    if entries is not None:
        norm_entries = _normalize_entries(entries, "snapshot.entries", max_entries=MAX_ENTRIES_CEILING)
        eff_rc = len(norm_entries) if row_count is None else _require_strict_int(row_count, "snapshot.row_count", lo=0, hi=MAX_ROW_COUNT_CEILING)
        eff_uk = len({e["key"] for e in norm_entries}) if unique_key_count is None else _require_strict_int(unique_key_count, "snapshot.unique_key_count", lo=0, hi=MAX_ROW_COUNT_CEILING)
        eff_dig = compute_entries_digest(norm_entries) if snapshot_digest is None else _check_opt_sha256(snapshot_digest, "snapshot.snapshot_digest")
    else:
        eff_rc = _require_strict_int(row_count, "snapshot.row_count", lo=0, hi=MAX_ROW_COUNT_CEILING) if row_count is not None else None
        eff_uk = _require_strict_int(unique_key_count, "snapshot.unique_key_count", lo=0, hi=MAX_ROW_COUNT_CEILING) if unique_key_count is not None else None
        eff_dig = _check_opt_sha256(snapshot_digest, "snapshot.snapshot_digest")
    rec: dict[str, Any] = {
        "schema": SNAPSHOT_SCHEMA,
        "source_id": src,
        "snapshot_id": sid,
        "parent_id": pid,
        "created_at_utc": created_at_utc,
        "row_count": eff_rc,
        "unique_key_count": eff_uk,
        "snapshot_digest": eff_dig,
        "status": st_raw.lower() if st_raw is not None else None,
        "entries": norm_entries,
        "declared_label": _check_opt_text(declared_label, "snapshot.declared_label", max_len=128),
    }
    rec["snapshot_seal"] = compute_snapshot_seal(rec)
    return rec


def build_pointer_record(
    *,
    source_id: str,
    snapshot_id: str | None,
    previous_snapshot_id: str | None,
    committed_at_utc: str,
    commit_mode: str = "atomic_cas",
) -> dict[str, Any]:
    """Build and seal an atomic current-pointer commit record (offline model)."""
    parse_iso_utc(committed_at_utc, "pointer.committed_at_utc")
    cm = _check_opt_text(commit_mode, "pointer.commit_mode", max_len=32)
    rec: dict[str, Any] = {
        "schema": POINTER_SCHEMA,
        "source_id": _check_clean_id(source_id, "pointer.source_id"),
        "snapshot_id": _check_opt_id(snapshot_id, "pointer.snapshot_id"),
        "previous_snapshot_id": _check_opt_id(previous_snapshot_id, "pointer.previous_snapshot_id"),
        "committed_at_utc": committed_at_utc,
        "commit_mode": cm,
    }
    rec["pointer_seal"] = compute_pointer_seal(rec)
    return rec


def build_write_event(
    *,
    source_id: str,
    write_id: str,
    before_digest: str,
    after_digest: str,
    previous_snapshot_id: str | None,
    resulting_snapshot_id: str | None,
    snapshot_created: bool,
    recorded_at_utc: str,
) -> dict[str, Any]:
    """Build and seal a write-event record asserting whether a new snapshot was created."""
    parse_iso_utc(recorded_at_utc, "write_event.recorded_at_utc")
    bd = _check_opt_sha256(before_digest, "write_event.before_digest")
    ad = _check_opt_sha256(after_digest, "write_event.after_digest")
    if bd is None or ad is None:
        raise SnapshotAsOfFailure("invalid_digest", "write_event digests cannot be null")
    rec: dict[str, Any] = {
        "schema": WRITE_EVENT_SCHEMA,
        "source_id": _check_clean_id(source_id, "write_event.source_id"),
        "write_id": _check_clean_id(write_id, "write_event.write_id"),
        "before_digest": bd,
        "after_digest": ad,
        "previous_snapshot_id": _check_opt_id(previous_snapshot_id, "write_event.previous_snapshot_id"),
        "resulting_snapshot_id": _check_opt_id(resulting_snapshot_id, "write_event.resulting_snapshot_id"),
        "snapshot_created": _require_strict_bool(snapshot_created, "write_event.snapshot_created"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["write_event_seal"] = compute_write_event_seal(rec)
    return rec


def build_asof_query(
    *,
    query_id: str,
    query_mode: str,
    sources: Sequence[str],
    requested_as_of_utc: str | None = None,
    requested_versions: Mapping[str, str] | None = None,
    diff_source_id: str | None = None,
    diff_from_snapshot_id: str | None = None,
    diff_to_snapshot_id: str | None = None,
    supplied_diff: Mapping[str, Any] | None = None,
    single_instant_claim: bool = False,
    declared_total_sources: int | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Build and seal an offline as-of query record."""
    if requested_as_of_utc is not None:
        parse_iso_utc(requested_as_of_utc, "query.requested_as_of_utc")
    if isinstance(sources, (str, bytes)) or not isinstance(sources, Sequence):
        raise SnapshotAsOfFailure("type_error", "query.sources must be a sequence of source ids")
    norm_sources = sorted({_check_clean_id(s, f"query.sources[{i}]") for i, s in enumerate(sources)})
    norm_vers: dict[str, str] | None = None
    if requested_versions is not None:
        if not isinstance(requested_versions, Mapping):
            raise SnapshotAsOfFailure("type_error", "query.requested_versions must be a mapping or null")
        norm_vers = {
            _check_clean_id(k, "query.requested_versions.key"): _check_clean_id(v, f"query.requested_versions[{k}]")
            for k, v in sorted(requested_versions.items())
        }
    norm_sup_diff: dict[str, int] | None = None
    if supplied_diff is not None:
        norm_sup_diff = _validate_supplied_diff(supplied_diff)
    qm_raw = _check_opt_text(query_mode, "query.query_mode", max_len=64)
    rec: dict[str, Any] = {
        "schema": QUERY_SCHEMA,
        "query_id": _check_clean_id(query_id, "query.query_id"),
        "query_mode": qm_raw,
        "sources": norm_sources,
        "requested_as_of_utc": requested_as_of_utc,
        "requested_versions": norm_vers,
        "diff_source_id": _check_opt_id(diff_source_id, "query.diff_source_id"),
        "diff_from_snapshot_id": _check_opt_id(diff_from_snapshot_id, "query.diff_from_snapshot_id"),
        "diff_to_snapshot_id": _check_opt_id(diff_to_snapshot_id, "query.diff_to_snapshot_id"),
        "supplied_diff": norm_sup_diff,
        "single_instant_claim": _require_strict_bool(single_instant_claim, "query.single_instant_claim"),
        "declared_total_sources": (
            _require_strict_int(declared_total_sources, "query.declared_total_sources", lo=0, hi=MAX_SOURCES_CEILING)
            if declared_total_sources is not None
            else None
        ),
        "declared_label": _check_opt_text(declared_label, "query.declared_label", max_len=128),
        "declared_scope": _check_opt_text(declared_scope, "query.declared_scope", max_len=128),
    }
    rec["query_seal"] = compute_query_seal(rec)
    return rec


def _validate_supplied_diff(raw: Mapping[str, Any]) -> dict[str, int]:
    if not isinstance(raw, Mapping):
        raise SnapshotAsOfFailure("type_error", "supplied_diff must be a mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_SUPPLIED_DIFF_KEYS)
    if unk:
        raise SnapshotAsOfFailure("unknown_key", f"Unknown key(s) in supplied_diff: {unk}")
    miss = sorted(REQUIRED_SUPPLIED_DIFF_KEYS - set(raw.keys()))
    if miss:
        raise SnapshotAsOfFailure("missing_field", f"Missing key(s) in supplied_diff: {miss}")
    return {
        k: _require_strict_int(raw[k], f"supplied_diff.{k}", lo=0, hi=MAX_ROW_COUNT_CEILING)
        for k in sorted(raw.keys())
    }


def _normalize_snapshots(raw_list: Sequence[Mapping[str, Any]] | None, *, max_snapshots: int, max_entries: int) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise SnapshotAsOfFailure("type_error", "snapshots must be a sequence or null")
    if len(raw_list) > max_snapshots:
        raise SnapshotAsOfFailure("out_of_bounds", f"snapshots exceeds max_snapshots={max_snapshots}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise SnapshotAsOfFailure("type_error", f"snapshots[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SNAPSHOT_KEYS)
        if unk:
            raise SnapshotAsOfFailure("unknown_key", f"Unknown key(s) in snapshots[{idx}]: {unk}")
        miss = sorted(REQUIRED_SNAPSHOT_KEYS - set(raw.keys()))
        if miss:
            raise SnapshotAsOfFailure("missing_field", f"Missing key(s) in snapshots[{idx}]: {miss}")
        if raw["schema"] != SNAPSHOT_SCHEMA:
            raise SnapshotAsOfFailure("invalid_schema", f"snapshots[{idx}].schema must be {SNAPSHOT_SCHEMA!r}")
        src = _check_clean_id(raw["source_id"], f"snapshots[{idx}].source_id")
        sid = _check_clean_id(raw["snapshot_id"], f"snapshots[{idx}].snapshot_id")
        pid = _check_opt_id(raw["parent_id"], f"snapshots[{idx}].parent_id")
        cts = raw["created_at_utc"]
        if cts is not None:
            parse_iso_utc(cts, f"snapshots[{idx}].created_at_utc")
        rc = (
            _require_strict_int(raw["row_count"], f"snapshots[{idx}].row_count", lo=0, hi=MAX_ROW_COUNT_CEILING)
            if raw["row_count"] is not None
            else None
        )
        uk = (
            _require_strict_int(raw["unique_key_count"], f"snapshots[{idx}].unique_key_count", lo=0, hi=MAX_ROW_COUNT_CEILING)
            if raw["unique_key_count"] is not None
            else None
        )
        sdig = _check_opt_sha256(raw["snapshot_digest"], f"snapshots[{idx}].snapshot_digest")
        st_raw = _check_opt_text(raw["status"], f"snapshots[{idx}].status", max_len=32)
        st_norm = st_raw if (st_raw is not None and st_raw in SNAPSHOT_STATUSES) else "unknown"
        entries_raw = raw.get("entries")
        norm_entries = (
            _normalize_entries(entries_raw, f"snapshots[{idx}].entries", max_entries=max_entries)
            if entries_raw is not None
            else None
        )
        seal = raw["snapshot_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _SNAPSHOT_SEAL_RX.match(seal):
                raise SnapshotAsOfFailure("invalid_snapshot_seal", f"snapshots[{idx}].snapshot_seal malformed")
            if compute_snapshot_seal(raw) != seal:
                raise SnapshotAsOfFailure("forged_snapshot_seal", f"snapshots[{idx}].snapshot_seal mismatch")
        out.append(
            {
                "source_id": src,
                "snapshot_id": sid,
                "parent_id": pid,
                "created_at_utc": cts,
                "row_count": rc,
                "unique_key_count": uk,
                "snapshot_digest": sdig,
                "status": st_norm,
                "raw_status": st_raw,
                "entries": norm_entries,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"snapshots[{idx}].declared_label", max_len=128),
                "snapshot_seal": seal,
            }
        )
    out.sort(key=lambda s: (s["source_id"], s["created_at_utc"] or "", s["snapshot_id"]))
    return out, unsealed


def _normalize_pointers(raw_list: Sequence[Mapping[str, Any]] | None, *, max_sources: int) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise SnapshotAsOfFailure("type_error", "current_pointers must be a sequence or null")
    if len(raw_list) > max_sources:
        raise SnapshotAsOfFailure("out_of_bounds", f"current_pointers exceeds max_sources={max_sources}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise SnapshotAsOfFailure("type_error", f"current_pointers[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_POINTER_KEYS)
        if unk:
            raise SnapshotAsOfFailure("unknown_key", f"Unknown key(s) in current_pointers[{idx}]: {unk}")
        miss = sorted(REQUIRED_POINTER_KEYS - set(raw.keys()))
        if miss:
            raise SnapshotAsOfFailure("missing_field", f"Missing key(s) in current_pointers[{idx}]: {miss}")
        if raw["schema"] != POINTER_SCHEMA:
            raise SnapshotAsOfFailure("invalid_schema", f"current_pointers[{idx}].schema must be {POINTER_SCHEMA!r}")
        src = _check_clean_id(raw["source_id"], f"current_pointers[{idx}].source_id")
        sid = _check_opt_id(raw["snapshot_id"], f"current_pointers[{idx}].snapshot_id")
        psid = _check_opt_id(raw["previous_snapshot_id"], f"current_pointers[{idx}].previous_snapshot_id")
        cts = raw["committed_at_utc"]
        if cts is not None:
            parse_iso_utc(cts, f"current_pointers[{idx}].committed_at_utc")
        cm_raw = _check_opt_text(raw["commit_mode"], f"current_pointers[{idx}].commit_mode", max_len=32)
        cm_norm = cm_raw if (cm_raw is not None and cm_raw in COMMIT_MODES) else "unknown"
        seal = raw["pointer_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _POINTER_SEAL_RX.match(seal):
                raise SnapshotAsOfFailure("invalid_pointer_seal", f"current_pointers[{idx}].pointer_seal malformed")
            if compute_pointer_seal(raw) != seal:
                raise SnapshotAsOfFailure("forged_pointer_seal", f"current_pointers[{idx}].pointer_seal mismatch")
        out.append(
            {
                "source_id": src,
                "snapshot_id": sid,
                "previous_snapshot_id": psid,
                "committed_at_utc": cts,
                "commit_mode": cm_norm,
                "pointer_seal": seal,
            }
        )
    out.sort(key=lambda p: (p["source_id"], p["committed_at_utc"] or ""))
    return out, unsealed


def _normalize_write_events(raw_list: Sequence[Mapping[str, Any]] | None, *, max_events: int) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise SnapshotAsOfFailure("type_error", "write_events must be a sequence or null")
    if len(raw_list) > max_events:
        raise SnapshotAsOfFailure("out_of_bounds", f"write_events exceeds max_write_events={max_events}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise SnapshotAsOfFailure("type_error", f"write_events[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_WRITE_EVENT_KEYS)
        if unk:
            raise SnapshotAsOfFailure("unknown_key", f"Unknown key(s) in write_events[{idx}]: {unk}")
        miss = sorted(REQUIRED_WRITE_EVENT_KEYS - set(raw.keys()))
        if miss:
            raise SnapshotAsOfFailure("missing_field", f"Missing key(s) in write_events[{idx}]: {miss}")
        if raw["schema"] != WRITE_EVENT_SCHEMA:
            raise SnapshotAsOfFailure("invalid_schema", f"write_events[{idx}].schema must be {WRITE_EVENT_SCHEMA!r}")
        src = _check_clean_id(raw["source_id"], f"write_events[{idx}].source_id")
        wid = _check_clean_id(raw["write_id"], f"write_events[{idx}].write_id")
        bd = _check_opt_sha256(raw["before_digest"], f"write_events[{idx}].before_digest")
        ad = _check_opt_sha256(raw["after_digest"], f"write_events[{idx}].after_digest")
        if bd is None or ad is None:
            raise SnapshotAsOfFailure("invalid_digest", f"write_events[{idx}] digests cannot be null")
        psid = _check_opt_id(raw["previous_snapshot_id"], f"write_events[{idx}].previous_snapshot_id")
        rsid = _check_opt_id(raw["resulting_snapshot_id"], f"write_events[{idx}].resulting_snapshot_id")
        sc = _require_strict_bool(raw["snapshot_created"], f"write_events[{idx}].snapshot_created")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"write_events[{idx}].recorded_at_utc")
        seal = raw["write_event_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _WRITE_EVENT_SEAL_RX.match(seal):
                raise SnapshotAsOfFailure("invalid_write_event_seal", f"write_events[{idx}].write_event_seal malformed")
            if compute_write_event_seal(raw) != seal:
                raise SnapshotAsOfFailure("forged_write_event_seal", f"write_events[{idx}].write_event_seal mismatch")
        out.append(
            {
                "source_id": src,
                "write_id": wid,
                "before_digest": bd,
                "after_digest": ad,
                "previous_snapshot_id": psid,
                "resulting_snapshot_id": rsid,
                "snapshot_created": sc,
                "recorded_at_utc": rts,
                "write_event_seal": seal,
            }
        )
    out.sort(key=lambda w: (w["source_id"], w["recorded_at_utc"] or "", w["write_id"]))
    return out, unsealed


def _normalize_query(raw: Mapping[str, Any], *, max_sources: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise SnapshotAsOfFailure("type_error", "query must be a mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_QUERY_KEYS)
    if unk:
        raise SnapshotAsOfFailure("unknown_key", f"Unknown key(s) in query: {unk}")
    miss = sorted(REQUIRED_QUERY_KEYS - set(raw.keys()))
    if miss:
        raise SnapshotAsOfFailure("missing_field", f"Missing key(s) in query: {miss}")
    if raw["schema"] != QUERY_SCHEMA:
        raise SnapshotAsOfFailure("invalid_schema", f"query.schema must be {QUERY_SCHEMA!r}")
    qid = _check_clean_id(raw["query_id"], "query.query_id")
    qm_raw = _check_opt_text(raw["query_mode"], "query.query_mode", max_len=64)
    qm_norm = qm_raw if (qm_raw is not None and qm_raw in QUERY_MODES) else "unknown"
    raw_srcs = raw["sources"]
    if isinstance(raw_srcs, (str, bytes)) or not isinstance(raw_srcs, Sequence):
        raise SnapshotAsOfFailure("type_error", "query.sources must be a sequence")
    if len(raw_srcs) > max_sources:
        raise SnapshotAsOfFailure("out_of_bounds", f"query.sources exceeds max_sources={max_sources}")
    sources_list = [_check_clean_id(s, f"query.sources[{i}]") for i, s in enumerate(raw_srcs)]
    req_asof = raw.get("requested_as_of_utc")
    if req_asof is not None:
        parse_iso_utc(req_asof, "query.requested_as_of_utc")
    req_vers_raw = raw.get("requested_versions")
    req_vers: dict[str, str] | None = None
    if req_vers_raw is not None:
        if not isinstance(req_vers_raw, Mapping):
            raise SnapshotAsOfFailure("type_error", "query.requested_versions must be a mapping or null")
        req_vers = {
            _check_clean_id(k, "query.requested_versions.key"): _check_clean_id(v, f"query.requested_versions[{k}]")
            for k, v in sorted(req_vers_raw.items())
        }
    sup_diff_raw = raw.get("supplied_diff")
    sup_diff = _validate_supplied_diff(sup_diff_raw) if sup_diff_raw is not None else None
    sic = _require_strict_bool(raw["single_instant_claim"], "query.single_instant_claim") if "single_instant_claim" in raw else False
    decl_tot = (
        _require_strict_int(raw["declared_total_sources"], "query.declared_total_sources", lo=0, hi=MAX_SOURCES_CEILING)
        if raw.get("declared_total_sources") is not None
        else None
    )
    seal = raw["query_seal"]
    sealed_ok = False
    if seal is not None:
        if not isinstance(seal, str) or not _QUERY_SEAL_RX.match(seal):
            raise SnapshotAsOfFailure("invalid_query_seal", "query.query_seal must match snpqy:<64 hex>")
        if compute_query_seal(raw) != seal:
            raise SnapshotAsOfFailure("forged_query_seal", "query.query_seal mismatch against canonical body")
        sealed_ok = True
    return (
        {
            "query_id": qid,
            "query_mode": qm_norm,
            "raw_query_mode": qm_raw,
            "sources": sources_list,
            "requested_as_of_utc": req_asof,
            "requested_versions": req_vers,
            "diff_source_id": _check_opt_id(raw.get("diff_source_id"), "query.diff_source_id"),
            "diff_from_snapshot_id": _check_opt_id(raw.get("diff_from_snapshot_id"), "query.diff_from_snapshot_id"),
            "diff_to_snapshot_id": _check_opt_id(raw.get("diff_to_snapshot_id"), "query.diff_to_snapshot_id"),
            "supplied_diff": sup_diff,
            "single_instant_claim": sic,
            "declared_total_sources": decl_tot,
            "declared_label": _check_opt_text(raw.get("declared_label"), "query.declared_label", max_len=128),
            "declared_scope": _check_opt_text(raw.get("declared_scope"), "query.declared_scope", max_len=128),
            "query_seal": seal,
        },
        sealed_ok,
    )


def _empty_diff_audit(status: str = "not_requested") -> dict[str, Any]:
    return {
        "status": status,
        "source_id": None,
        "from_snapshot_id": None,
        "to_snapshot_id": None,
        "before_row_count": None,
        "after_row_count": None,
        "added_count": 0,
        "removed_count": 0,
        "changed_count": 0,
        "unchanged_count": 0,
        "added_keys": [],
        "removed_keys": [],
        "changed_keys": [],
        "reconciled": False,
        "no_change_diff": False,
        "supplied_diff_checked": False,
        "supplied_diff_matched": None,
        "absence_claimable": False,
    }


def evaluate_snapshot_asof(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    snapshots: Sequence[Mapping[str, Any]] | None = None,
    current_pointers: Sequence[Mapping[str, Any]] | None = None,
    write_events: Sequence[Mapping[str, Any]] | None = None,
    query: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate an offline snapshot as-of query, pointer commit, no-change write, and derived diff."""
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
            raise SnapshotAsOfFailure("unsupported_surface", f"Surface {s_clean!r} is de-scoped (offline records only)")
        if s_clean not in VALID_SURFACES:
            raise SnapshotAsOfFailure("unsupported_surface", f"Unknown surface {s_clean!r}")
        eff_surf = s_clean

    as_of_dt: datetime | None = None
    if as_of_utc is None:
        reasons.append("missing_as_of_utc")
    else:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise SnapshotAsOfFailure("future_timestamp", "as_of_utc exceeds current UTC time beyond allowed skew")

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_node is None:
        reasons.append("missing_node_id")

    unsealed_record_count = 0
    missing_gate_count = 0
    broken_parent_chain_count = 0
    future_snapshot_count = 0
    no_change_snapshot_fabricated_count = 0
    supplied_diff_mismatch_count = 0
    noop_write_count = 0
    is_stale = False
    mixed_age_sources = False
    single_instant_consistent = True
    age_spread_seconds = 0
    no_new_snapshot = False
    is_partial_shape = False

    norm_snaps, snap_unsealed = _normalize_snapshots(
        snapshots,
        max_snapshots=eff_policy["max_snapshots"],
        max_entries=eff_policy["max_entries_per_snapshot"],
    )
    unsealed_record_count += snap_unsealed
    if snap_unsealed:
        reasons.append("unsealed_snapshot_record")

    norm_ptrs, ptr_unsealed = _normalize_pointers(current_pointers, max_sources=eff_policy["max_sources"])
    unsealed_record_count += ptr_unsealed
    if ptr_unsealed:
        reasons.append("unsealed_pointer_record")

    norm_writes, we_unsealed = _normalize_write_events(write_events, max_events=eff_policy["max_write_events"])
    unsealed_record_count += we_unsealed
    if we_unsealed:
        reasons.append("unsealed_write_event")

    q_obj: dict[str, Any] | None = None
    q_sealed = False
    if query is None:
        reasons.append("missing_query")
    else:
        q_obj, q_sealed = _normalize_query(query, max_sources=eff_policy["max_sources"])
        if not q_sealed:
            unsealed_record_count += 1
            reasons.append("unsealed_query_record")

    eff_declared_label = eff_lbl if eff_lbl is not None else (q_obj["declared_label"] if q_obj is not None else None)
    eff_declared_scope = eff_scope if eff_scope is not None else (q_obj["declared_scope"] if q_obj is not None else None)

    # Index snapshots by (source_id, snapshot_id) and validate registry integrity.
    snap_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    snaps_by_source: dict[str, list[dict[str, Any]]] = {}
    dup_snap_ids: set[tuple[str, str]] = set()
    for s in norm_snaps:
        sk = (s["source_id"], s["snapshot_id"])
        if sk in snap_by_key:
            dup_snap_ids.add(sk)
            refusals.append("duplicate_snapshot_id_refused")
            contradictions.append(f"duplicate_snapshot_id:{s['source_id']}:{s['snapshot_id']}")
            continue
        snap_by_key[sk] = s
        snaps_by_source.setdefault(s["source_id"], []).append(s)

    # Per-snapshot shape, digest, row_count, unique_key_count, identifier, future, and status checks.
    for s in norm_snaps:
        src = s["source_id"]
        sid = s["snapshot_id"]
        if s["status"] == "unknown":
            missing_gate_count += 1
            reasons.append("unknown_snapshot_status")
            contradictions.append(f"unknown_snapshot_status:{src}:{sid}")
        if s["created_at_utc"] is None:
            missing_gate_count += 1
            is_stale = True
            reasons.append("missing_snapshot_timestamp")
        elif as_of_dt is not None:
            s_dt = parse_iso_utc(s["created_at_utc"], "snapshot.created_at_utc")
            if (s_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                future_snapshot_count += 1
                refusals.append("future_snapshot_refused")
                contradictions.append(f"future_snapshot:{src}:{sid}")
        if s["snapshot_digest"] is None:
            missing_gate_count += 1
            reasons.append("missing_snapshot_digest")
        if s["row_count"] is None:
            missing_gate_count += 1
            reasons.append("missing_snapshot_row_count")
        if s["entries"] is not None:
            seen_keys: dict[str, int] = {}
            for e in s["entries"]:
                _, ek_hits = redact_identifiers(e["key"])
                if ek_hits:
                    refusals.append("identifier_shaped_entry_key_refused")
                    contradictions.append(f"identifier_shaped_entry_key:{','.join(ek_hits)}")
                seen_keys[e["key"]] = seen_keys.get(e["key"], 0) + 1
            dup_ek = [k for k, cnt in seen_keys.items() if cnt > 1]
            if dup_ek:
                refusals.append("duplicate_snapshot_entry_key_refused")
                contradictions.append(f"duplicate_entry_keys:{src}:{sid}:{len(dup_ek)}")
            derived_dig = compute_entries_digest(s["entries"])
            if s["snapshot_digest"] is not None and s["snapshot_digest"] != derived_dig:
                refusals.append("snapshot_digest_mismatch_refused")
                contradictions.append(f"snapshot_digest_mismatch:{src}:{sid}")
            if s["row_count"] is not None and s["row_count"] != len(s["entries"]):
                refusals.append("snapshot_row_count_mismatch_refused")
                contradictions.append(f"snapshot_row_count_mismatch:{src}:{sid}:{s['row_count']}!={len(s['entries'])}")
            derived_uk = len(seen_keys)
            if s["unique_key_count"] is None:
                missing_gate_count += 1
                reasons.append("missing_unique_key_count")
            elif s["unique_key_count"] != derived_uk:
                refusals.append("unique_key_count_mismatch_refused")
                contradictions.append(f"unique_key_count_mismatch:{src}:{sid}:{s['unique_key_count']}!={derived_uk}")
        # Degenerate supporting count probe (probe #4).
        rc = s["row_count"]
        uk = s["unique_key_count"]
        if rc is not None and rc > 0:
            if uk is None:
                missing_gate_count += 1
                reasons.append("missing_unique_key_count")
            elif uk == 0:
                refusals.append("degenerate_unique_key_count_refused")
                contradictions.append(f"unique_key_count_zero_with_rows:{src}:{sid}")
            elif rc > 1 and uk == 1:
                refusals.append("degenerate_unique_key_count_refused")
                contradictions.append(f"unique_key_count_one_over_many_rows:{src}:{sid}")

    # Parent chain validation (missing parent, cycle, child-before-parent, no-change child snapshot).
    for (src, sid), s in sorted(snap_by_key.items()):
        pid = s["parent_id"]
        if pid is None:
            continue
        if pid == sid:
            broken_parent_chain_count += 1
            refusals.append("broken_parent_chain_refused")
            contradictions.append(f"self_parent_cycle:{src}:{sid}")
            continue
        parent = snap_by_key.get((src, pid))
        if parent is None:
            broken_parent_chain_count += 1
            refusals.append("broken_parent_chain_refused")
            contradictions.append(f"missing_parent_snapshot:{src}:{sid}->{pid}")
            continue
        # Detect cycle by walking up ancestors.
        visited: set[str] = {sid}
        cur: str | None = pid
        cycle_found = False
        while cur is not None:
            if cur in visited:
                cycle_found = True
                break
            visited.add(cur)
            anc = snap_by_key.get((src, cur))
            cur = anc["parent_id"] if anc is not None else None
        if cycle_found:
            broken_parent_chain_count += 1
            refusals.append("broken_parent_chain_refused")
            contradictions.append(f"parent_chain_cycle:{src}:{sid}")
            continue
        if s["created_at_utc"] is not None and parent["created_at_utc"] is not None:
            c_dt = parse_iso_utc(s["created_at_utc"], "child.created_at_utc")
            p_dt = parse_iso_utc(parent["created_at_utc"], "parent.created_at_utc")
            if c_dt < p_dt:
                broken_parent_chain_count += 1
                refusals.append("parent_child_time_order_refused")
                contradictions.append(f"child_before_parent:{src}:{sid}<{pid}")
        if (
            s["snapshot_digest"] is not None
            and parent["snapshot_digest"] is not None
            and s["snapshot_digest"] == parent["snapshot_digest"]
            and s["row_count"] == parent["row_count"]
        ):
            no_change_snapshot_fabricated_count += 1
            refusals.append("no_change_snapshot_fabricated_refused")
            contradictions.append(f"no_change_snapshot_fabricated:{src}:{sid}")

    # Atomic pointer commit validation (latest pointer per source).
    active_non_future_by_source: dict[str, list[tuple[datetime | None, dict[str, Any]]]] = {}
    for s in norm_snaps:
        if s["status"] != "active":
            continue
        s_dt_opt: datetime | None = None
        if s["created_at_utc"] is not None:
            s_dt_opt = parse_iso_utc(s["created_at_utc"], "snapshot.created_at_utc")
            if as_of_dt is not None and (s_dt_opt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                continue
        active_non_future_by_source.setdefault(s["source_id"], []).append((s_dt_opt, s))

    ptr_by_source: dict[str, dict[str, Any]] = {}
    for p in norm_ptrs:
        src = p["source_id"]
        if src in ptr_by_source:
            refusals.append("duplicate_current_pointer_refused")
            contradictions.append(f"duplicate_current_pointer:{src}")
            continue
        ptr_by_source[src] = p
        if p["commit_mode"] == "unknown":
            missing_gate_count += 1
            reasons.append("unknown_commit_mode")
            contradictions.append(f"unknown_commit_mode:{src}")
        if p["committed_at_utc"] is None:
            missing_gate_count += 1
            reasons.append("missing_pointer_timestamp")
        elif as_of_dt is not None:
            p_dt = parse_iso_utc(p["committed_at_utc"], "pointer.committed_at_utc")
            if (p_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                refusals.append("future_pointer_refused")
                contradictions.append(f"future_pointer_commit:{src}")
        if p["snapshot_id"] is None:
            missing_gate_count += 1
            reasons.append("missing_pointer_snapshot_id")
        elif (src, p["snapshot_id"]) not in snap_by_key:
            refusals.append("dangling_current_pointer_refused")
            contradictions.append(f"dangling_current_pointer:{src}:{p['snapshot_id']}")
        else:
            tgt_s = snap_by_key[(src, p["snapshot_id"])]
            if p["committed_at_utc"] is not None and tgt_s["created_at_utc"] is not None:
                p_dt = parse_iso_utc(p["committed_at_utc"], "pointer.committed_at_utc")
                s_dt = parse_iso_utc(tgt_s["created_at_utc"], "snapshot.created_at_utc")
                if p_dt < s_dt:
                    broken_parent_chain_count += 1
                    refusals.append("pointer_commit_time_order_refused")
                    contradictions.append(f"pointer_committed_before_snapshot:{src}:{p['snapshot_id']}")
            if tgt_s["status"] != "active":
                missing_gate_count += 1
                reasons.append("stale_current_pointer")
                contradictions.append(f"pointer_target_not_active:{src}:{p['snapshot_id']}")
            else:
                tgt_dt = (
                    parse_iso_utc(tgt_s["created_at_utc"], "snapshot.created_at_utc")
                    if tgt_s["created_at_utc"] is not None
                    else None
                )
                newer_id: str | None = None
                for other_dt, other_s in active_non_future_by_source.get(src, []):
                    if other_s["snapshot_id"] == tgt_s["snapshot_id"]:
                        continue
                    if other_s["parent_id"] == tgt_s["snapshot_id"]:
                        newer_id = other_s["snapshot_id"]
                        break
                    if tgt_dt is not None and other_dt is not None and other_dt > tgt_dt:
                        newer_id = other_s["snapshot_id"]
                        break
                if newer_id is not None:
                    missing_gate_count += 1
                    reasons.append("stale_current_pointer")
                    contradictions.append(f"stale_current_pointer:{src}:{p['snapshot_id']}<{newer_id}")
        if p["previous_snapshot_id"] is not None and (src, p["previous_snapshot_id"]) not in snap_by_key:
            broken_parent_chain_count += 1
            refusals.append("broken_pointer_history_refused")
            contradictions.append(f"missing_previous_pointer_snapshot:{src}:{p['previous_snapshot_id']}")

    # Write-event no-change discipline and digest-binding validation.
    for w in norm_writes:
        src = w["source_id"]
        if w["recorded_at_utc"] is not None and as_of_dt is not None:
            w_dt = parse_iso_utc(w["recorded_at_utc"], "write_event.recorded_at_utc")
            if (w_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                refusals.append("future_write_event_refused")
                contradictions.append(f"future_write_event:{src}:{w['write_id']}")
        unchanged_write = w["before_digest"] == w["after_digest"]
        if unchanged_write:
            if w["snapshot_created"] or (
                w["resulting_snapshot_id"] is not None and w["resulting_snapshot_id"] != w["previous_snapshot_id"]
            ):
                no_change_snapshot_fabricated_count += 1
                refusals.append("no_change_snapshot_fabricated_refused")
                contradictions.append(f"no_change_write_created_snapshot:{src}:{w['write_id']}")
            elif w["previous_snapshot_id"] is None:
                missing_gate_count += 1
                reasons.append("unbound_write_event_digest")
                contradictions.append(f"noop_write_missing_previous_snapshot:{src}:{w['write_id']}")
            elif (src, w["previous_snapshot_id"]) not in snap_by_key:
                refusals.append("dangling_write_snapshot_refused")
                contradictions.append(f"missing_noop_write_snapshot:{src}:{w['previous_snapshot_id']}")
            else:
                prev_snap = snap_by_key[(src, w["previous_snapshot_id"])]
                if prev_snap["snapshot_digest"] is None:
                    missing_gate_count += 1
                    reasons.append("unbound_write_event_digest")
                    contradictions.append(f"noop_write_standing_digest_missing:{src}:{w['write_id']}")
                elif (
                    prev_snap["snapshot_digest"] != w["before_digest"]
                    or prev_snap["snapshot_digest"] != w["after_digest"]
                ):
                    refusals.append("write_event_digest_mismatch_refused")
                    contradictions.append(f"noop_write_digest_unbound:{src}:{w['write_id']}")
                else:
                    noop_write_count += 1
                    no_new_snapshot = True
        else:
            if not w["snapshot_created"] or w["resulting_snapshot_id"] is None:
                refusals.append("changed_write_missing_snapshot_refused")
                contradictions.append(f"changed_write_without_snapshot:{src}:{w['write_id']}")
            elif (src, w["resulting_snapshot_id"]) not in snap_by_key:
                refusals.append("dangling_write_snapshot_refused")
                contradictions.append(f"missing_write_resulting_snapshot:{src}:{w['resulting_snapshot_id']}")
            else:
                res_snap = snap_by_key[(src, w["resulting_snapshot_id"])]
                if res_snap["snapshot_digest"] is not None and res_snap["snapshot_digest"] != w["after_digest"]:
                    refusals.append("write_event_digest_mismatch_refused")
                    contradictions.append(f"changed_write_after_digest_mismatch:{src}:{w['write_id']}")
            if w["previous_snapshot_id"] is not None:
                if (src, w["previous_snapshot_id"]) not in snap_by_key:
                    refusals.append("dangling_write_snapshot_refused")
                    contradictions.append(f"missing_write_previous_snapshot:{src}:{w['previous_snapshot_id']}")
                else:
                    prev_snap = snap_by_key[(src, w["previous_snapshot_id"])]
                    if prev_snap["snapshot_digest"] is not None and prev_snap["snapshot_digest"] != w["before_digest"]:
                        refusals.append("write_event_digest_mismatch_refused")
                        contradictions.append(f"changed_write_before_digest_mismatch:{src}:{w['write_id']}")

    # Resolve query per source (NEVER serve current pointer when snapshot missing/expired/compacted!).
    source_resolutions: list[dict[str, Any]] = []
    diff_audit = _empty_diff_audit("not_requested")
    query_id = q_obj["query_id"] if q_obj is not None else "unknown"
    query_mode = q_obj["query_mode"] if q_obj is not None else "unknown"
    requested_sources: list[str] = []
    resolved_active_count = 0
    resolved_unknown_count = 0
    expired_or_compacted_count = 0
    missing_snapshot_count = 0
    resolved_timestamps: list[datetime] = []

    if q_obj is not None:
        if query_mode == "unknown":
            missing_gate_count += 1
            reasons.append("unknown_query_mode")
            contradictions.append(f"unknown_query_mode:{q_obj['raw_query_mode']}")

        # Detect duplicate requested sources.
        seen_req: set[str] = set()
        dup_req: set[str] = set()
        for src in q_obj["sources"]:
            if src in seen_req:
                dup_req.add(src)
            seen_req.add(src)
        if dup_req:
            refusals.append("duplicate_query_source_refused")
            contradictions.append(f"duplicate_query_sources:{len(dup_req)}")
        requested_sources = sorted(seen_req)

        if not requested_sources and query_mode != "diff_snapshots":
            missing_gate_count += 1
            reasons.append("empty_query_sources")

        # Validate whole-scope denominator probes (probes #1 and #2).
        decl_tot = q_obj["declared_total_sources"]
        present_source_count = len(requested_sources)
        if decl_tot is not None:
            if decl_tot == 0:
                reasons.append("declared_total_sources_zero")
                contradictions.append("declared_total_sources_zero_contradicts_completeness")
            elif decl_tot != present_source_count:
                is_partial_shape = True
                reasons.append("declared_total_sources_mismatch")
                contradictions.append(f"declared_total_sources_mismatch:{decl_tot}!={present_source_count}")
        elif _is_whole_scope(eff_declared_scope):
            reasons.append("whole_scope_missing_denominator")
            contradictions.append("whole_scope_missing_denominator")

        # Check subset vs known catalog sources when claiming whole scope.
        all_known_sources = set(snaps_by_source.keys()) | set(ptr_by_source.keys())
        if _is_whole_scope(eff_declared_scope) and all_known_sources and not set(all_known_sources).issubset(set(requested_sources)):
            refusals.append("subset_as_catalog_refused")
            contradictions.append("subset_sources_presented_as_whole_catalog")

        if query_mode in ("at_time", "at_version"):
            for src in requested_sources:
                if src not in ptr_by_source:
                    missing_gate_count += 1
                    reasons.append("missing_current_pointer")
                    contradictions.append(f"missing_current_pointer:{src}")

        if query_mode == "at_time":
            if q_obj["requested_as_of_utc"] is None:
                missing_gate_count += 1
                reasons.append("missing_requested_as_of_utc")
                req_dt: datetime | None = None
            else:
                req_dt = parse_iso_utc(q_obj["requested_as_of_utc"], "query.requested_as_of_utc")
                if as_of_dt is not None and (req_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                    future_snapshot_count += 1
                    refusals.append("future_as_of_query_refused")
                    contradictions.append("requested_as_of_utc_in_future")
            for src in requested_sources:
                cur_ptr = ptr_by_source.get(src)
                cur_ptr_sid = cur_ptr["snapshot_id"] if cur_ptr is not None else None
                candidates = []
                if req_dt is not None:
                    for s in snaps_by_source.get(src, []):
                        if s["created_at_utc"] is None:
                            continue
                        s_dt = parse_iso_utc(s["created_at_utc"], "snapshot.created_at_utc")
                        if as_of_dt is not None and (s_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                            continue
                        if s_dt <= req_dt:
                            candidates.append((s_dt, s))
                candidates.sort(key=lambda pair: (pair[0], pair[1]["snapshot_id"]))
                if not candidates:
                    missing_snapshot_count += 1
                    resolved_unknown_count += 1
                    reasons.append("as_of_snapshot_missing")
                    source_resolutions.append(
                        {
                            "source_id": src,
                            "resolution_status": "unknown_missing",
                            "snapshot_id": None,
                            "created_at_utc": None,
                            "snapshot_status": "unknown",
                            "snapshot_digest": None,
                            "row_count": None,
                            "current_pointer_snapshot_id": cur_ptr_sid,
                            "served_current_fallback": False,
                            "absence_claimable": False,
                        }
                    )
                else:
                    s_dt, chosen = candidates[-1]
                    if chosen["status"] in ("expired", "compacted"):
                        expired_or_compacted_count += 1
                        resolved_unknown_count += 1
                        reasons.append("snapshot_expired_or_compacted")
                        source_resolutions.append(
                            {
                                "source_id": src,
                                "resolution_status": f"unknown_{chosen['status']}",
                                "snapshot_id": chosen["snapshot_id"],
                                "created_at_utc": chosen["created_at_utc"],
                                "snapshot_status": chosen["status"],
                                "snapshot_digest": chosen["snapshot_digest"],
                                "row_count": chosen["row_count"],
                                "current_pointer_snapshot_id": cur_ptr_sid,
                                "served_current_fallback": False,
                                "absence_claimable": False,
                            }
                        )
                    elif chosen["status"] != "active":
                        resolved_unknown_count += 1
                        source_resolutions.append(
                            {
                                "source_id": src,
                                "resolution_status": "unknown_status",
                                "snapshot_id": chosen["snapshot_id"],
                                "created_at_utc": chosen["created_at_utc"],
                                "snapshot_status": chosen["status"],
                                "snapshot_digest": chosen["snapshot_digest"],
                                "row_count": chosen["row_count"],
                                "current_pointer_snapshot_id": cur_ptr_sid,
                                "served_current_fallback": False,
                                "absence_claimable": False,
                            }
                        )
                    else:
                        if as_of_dt is not None and (as_of_dt - s_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                            is_stale = True
                            reasons.append("stale_resolved_snapshot")
                        resolved_active_count += 1
                        resolved_timestamps.append(s_dt)
                        source_resolutions.append(
                            {
                                "source_id": src,
                                "resolution_status": "resolved_active",
                                "snapshot_id": chosen["snapshot_id"],
                                "created_at_utc": chosen["created_at_utc"],
                                "snapshot_status": "active",
                                "snapshot_digest": chosen["snapshot_digest"],
                                "row_count": chosen["row_count"],
                                "current_pointer_snapshot_id": cur_ptr_sid,
                                "served_current_fallback": False,
                                "absence_claimable": False,
                            }
                        )

        elif query_mode == "at_version":
            req_vers = q_obj["requested_versions"] or {}
            if not req_vers:
                missing_gate_count += 1
                reasons.append("missing_requested_versions")
            for src in requested_sources:
                cur_ptr = ptr_by_source.get(src)
                cur_ptr_sid = cur_ptr["snapshot_id"] if cur_ptr is not None else None
                want_sid = req_vers.get(src)
                if want_sid is None:
                    missing_snapshot_count += 1
                    resolved_unknown_count += 1
                    reasons.append("missing_requested_version_for_source")
                    source_resolutions.append(
                        {
                            "source_id": src,
                            "resolution_status": "unknown_missing",
                            "snapshot_id": None,
                            "created_at_utc": None,
                            "snapshot_status": "unknown",
                            "snapshot_digest": None,
                            "row_count": None,
                            "current_pointer_snapshot_id": cur_ptr_sid,
                            "served_current_fallback": False,
                            "absence_claimable": False,
                        }
                    )
                    continue
                chosen = snap_by_key.get((src, want_sid))
                if chosen is None:
                    missing_snapshot_count += 1
                    resolved_unknown_count += 1
                    reasons.append("as_of_snapshot_missing")
                    source_resolutions.append(
                        {
                            "source_id": src,
                            "resolution_status": "unknown_missing",
                            "snapshot_id": want_sid,
                            "created_at_utc": None,
                            "snapshot_status": "unknown",
                            "snapshot_digest": None,
                            "row_count": None,
                            "current_pointer_snapshot_id": cur_ptr_sid,
                            "served_current_fallback": False,
                            "absence_claimable": False,
                        }
                    )
                elif chosen["status"] in ("expired", "compacted"):
                    expired_or_compacted_count += 1
                    resolved_unknown_count += 1
                    reasons.append("snapshot_expired_or_compacted")
                    source_resolutions.append(
                        {
                            "source_id": src,
                            "resolution_status": f"unknown_{chosen['status']}",
                            "snapshot_id": chosen["snapshot_id"],
                            "created_at_utc": chosen["created_at_utc"],
                            "snapshot_status": chosen["status"],
                            "snapshot_digest": chosen["snapshot_digest"],
                            "row_count": chosen["row_count"],
                            "current_pointer_snapshot_id": cur_ptr_sid,
                            "served_current_fallback": False,
                            "absence_claimable": False,
                        }
                    )
                elif chosen["status"] != "active":
                    resolved_unknown_count += 1
                    source_resolutions.append(
                        {
                            "source_id": src,
                            "resolution_status": "unknown_status",
                            "snapshot_id": chosen["snapshot_id"],
                            "created_at_utc": chosen["created_at_utc"],
                            "snapshot_status": chosen["status"],
                            "snapshot_digest": chosen["snapshot_digest"],
                            "row_count": chosen["row_count"],
                            "current_pointer_snapshot_id": cur_ptr_sid,
                            "served_current_fallback": False,
                            "absence_claimable": False,
                        }
                    )
                else:
                    if chosen["created_at_utc"] is not None:
                        s_dt = parse_iso_utc(chosen["created_at_utc"], "snapshot.created_at_utc")
                        if as_of_dt is not None and (as_of_dt - s_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                            is_stale = True
                            reasons.append("stale_resolved_snapshot")
                        resolved_timestamps.append(s_dt)
                    resolved_active_count += 1
                    source_resolutions.append(
                        {
                            "source_id": src,
                            "resolution_status": "resolved_active",
                            "snapshot_id": chosen["snapshot_id"],
                            "created_at_utc": chosen["created_at_utc"],
                            "snapshot_status": "active",
                            "snapshot_digest": chosen["snapshot_digest"],
                            "row_count": chosen["row_count"],
                            "current_pointer_snapshot_id": cur_ptr_sid,
                            "served_current_fallback": False,
                            "absence_claimable": False,
                        }
                    )

        # Mixed-age source detection (never presented as one instant!).
        if len(resolved_timestamps) >= 2:
            lo_ts = min(resolved_timestamps)
            hi_ts = max(resolved_timestamps)
            age_spread_seconds = int((hi_ts - lo_ts).total_seconds())
            if age_spread_seconds > 0:
                mixed_age_sources = True
                single_instant_consistent = False
                caveats.append("mixed_age_sources_named")

        label_norm = _norm_key(eff_declared_label) if eff_declared_label is not None else ""
        claims_single_instant = q_obj["single_instant_claim"] or (label_norm in SINGLE_INSTANT_LABELS)
        if mixed_age_sources and claims_single_instant:
            refusals.append("mixed_age_presented_as_single_instant_refused")
            contradictions.append(f"mixed_age_sources_spread_{age_spread_seconds}s_presented_single_instant")

        # Derived before/after diff (whenever diff fields are specified or query_mode == diff_snapshots).
        wants_diff = (
            query_mode == "diff_snapshots"
            or q_obj["diff_source_id"] is not None
            or q_obj["diff_from_snapshot_id"] is not None
            or q_obj["diff_to_snapshot_id"] is not None
            or q_obj["supplied_diff"] is not None
        )
        if wants_diff:
            d_src = q_obj["diff_source_id"]
            d_from = q_obj["diff_from_snapshot_id"]
            d_to = q_obj["diff_to_snapshot_id"]
            if d_src is None or d_from is None or d_to is None:
                missing_gate_count += 1
                reasons.append("incomplete_diff_specification")
                diff_audit = _empty_diff_audit("unknown_incomplete_spec")
                diff_audit["source_id"] = d_src
                diff_audit["from_snapshot_id"] = d_from
                diff_audit["to_snapshot_id"] = d_to
            else:
                s_from = snap_by_key.get((d_src, d_from))
                s_to = snap_by_key.get((d_src, d_to))
                if s_from is None or s_to is None:
                    missing_snapshot_count += 1
                    reasons.append("diff_snapshot_missing")
                    diff_audit = _empty_diff_audit("unknown_missing_snapshot")
                    diff_audit["source_id"] = d_src
                    diff_audit["from_snapshot_id"] = d_from
                    diff_audit["to_snapshot_id"] = d_to
                elif s_from["status"] in ("expired", "compacted") or s_to["status"] in ("expired", "compacted"):
                    expired_or_compacted_count += 1
                    reasons.append("diff_snapshot_expired_or_compacted")
                    diff_audit = _empty_diff_audit("unknown_expired_or_compacted")
                    diff_audit["source_id"] = d_src
                    diff_audit["from_snapshot_id"] = d_from
                    diff_audit["to_snapshot_id"] = d_to
                elif s_from["entries"] is None or s_to["entries"] is None:
                    missing_gate_count += 1
                    reasons.append("diff_snapshot_missing_entries")
                    diff_audit = _empty_diff_audit("unknown_missing_entries")
                    diff_audit["source_id"] = d_src
                    diff_audit["from_snapshot_id"] = d_from
                    diff_audit["to_snapshot_id"] = d_to
                else:
                    b_map = {e["key"]: e["row_hash"] for e in s_from["entries"]}
                    a_map = {e["key"]: e["row_hash"] for e in s_to["entries"]}
                    b_keys = set(b_map.keys())
                    a_keys = set(a_map.keys())
                    added_raw = sorted(a_keys - b_keys)
                    removed_raw = sorted(b_keys - a_keys)
                    changed_raw = sorted(k for k in (b_keys & a_keys) if b_map[k] != a_map[k])
                    unchanged_cnt = sum(1 for k in (b_keys & a_keys) if b_map[k] == a_map[k])
                    b_rc = len(b_map)
                    a_rc = len(a_map)
                    reconciled = (
                        b_rc == len(removed_raw) + len(changed_raw) + unchanged_cnt
                        and a_rc == len(added_raw) + len(changed_raw) + unchanged_cnt
                        and (a_rc - b_rc) == (len(added_raw) - len(removed_raw))
                        and (s_from["row_count"] is None or s_from["row_count"] == b_rc)
                        and (s_to["row_count"] is None or s_to["row_count"] == a_rc)
                    )
                    no_change_diff = (
                        len(added_raw) == 0
                        and len(removed_raw) == 0
                        and len(changed_raw) == 0
                        and s_from["snapshot_digest"] == s_to["snapshot_digest"]
                    )
                    sup_checked = False
                    sup_matched: bool | None = None
                    if q_obj["supplied_diff"] is not None:
                        sup = q_obj["supplied_diff"]
                        sup_checked = True
                        expected_sup = {
                            "added_count": len(added_raw),
                            "removed_count": len(removed_raw),
                            "changed_count": len(changed_raw),
                            "unchanged_count": unchanged_cnt,
                        }
                        mism = []
                        for k, ev in expected_sup.items():
                            if sup[k] != ev:
                                mism.append(f"{k}:{sup[k]}!={ev}")
                        if "before_row_count" in sup and sup["before_row_count"] != b_rc:
                            mism.append(f"before_row_count:{sup['before_row_count']}!={b_rc}")
                        if "after_row_count" in sup and sup["after_row_count"] != a_rc:
                            mism.append(f"after_row_count:{sup['after_row_count']}!={a_rc}")
                        if mism:
                            sup_matched = False
                            supplied_diff_mismatch_count += 1
                            refusals.append("supplied_diff_disagrees_with_derived_refused")
                            contradictions.append(f"supplied_diff_mismatch:{','.join(mism)}")
                        else:
                            sup_matched = True
                    added_red = [redact_identifiers(k)[0] for k in added_raw]
                    removed_red = [redact_identifiers(k)[0] for k in removed_raw]
                    changed_red = [redact_identifiers(k)[0] for k in changed_raw]
                    diff_audit = {
                        "status": "derived_verified" if reconciled else "unknown_unreconciled",
                        "source_id": d_src,
                        "from_snapshot_id": d_from,
                        "to_snapshot_id": d_to,
                        "before_row_count": b_rc,
                        "after_row_count": a_rc,
                        "added_count": len(added_raw),
                        "removed_count": len(removed_raw),
                        "changed_count": len(changed_raw),
                        "unchanged_count": unchanged_cnt,
                        "added_keys": added_red,
                        "removed_keys": removed_red,
                        "changed_keys": changed_red,
                        "reconciled": reconciled,
                        "no_change_diff": no_change_diff,
                        "supplied_diff_checked": sup_checked,
                        "supplied_diff_matched": sup_matched,
                        "absence_claimable": False,
                    }
                    if not reconciled:
                        refusals.append("diff_count_reconciliation_failed_refused")
                        contradictions.append(f"diff_reconciliation_failed:{d_src}:{d_from}->{d_to}")

    source_resolutions.sort(key=lambda r: r["source_id"])

    refusals_sorted = sorted(set(refusals))
    missing_core = (
        eff_rid is None
        or eff_surf is None
        or eff_node is None
        or as_of_dt is None
        or q_obj is None
    )
    decl_total_zero = bool(q_obj is not None and q_obj["declared_total_sources"] == 0)
    missing_whole_denom = "whole_scope_missing_denominator" in reasons
    has_missing_or_expired = missing_snapshot_count > 0 or expired_or_compacted_count > 0

    if refusals_sorted:
        verdict = "blocked_snapshot_violation"
        claim_blocked = True
        partial = True
    elif (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or decl_total_zero
        or missing_whole_denom
        or has_missing_or_expired
        or resolved_unknown_count > 0
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
    elif is_partial_shape:
        verdict = "snapshot_partial_incomplete"
        claim_blocked = True
        partial = True
    elif noop_write_count > 0 and (
        diff_audit["status"] == "not_requested"
        or (diff_audit["status"] == "derived_verified" and diff_audit["no_change_diff"] is True)
    ) and resolved_active_count == 0:
        verdict = "snapshot_noop_verified"
        claim_blocked = False
        partial = False
        no_new_snapshot = True
    elif query_mode == "diff_snapshots" and diff_audit["status"] == "derived_verified":
        verdict = "snapshot_asof_verified"
        claim_blocked = False
        partial = False
    elif resolved_active_count > 0:
        verdict = "snapshot_asof_verified"
        claim_blocked = False
        partial = False
    elif noop_write_count > 0:
        verdict = "snapshot_noop_verified"
        claim_blocked = False
        partial = False
        no_new_snapshot = True
    else:
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True

    if eff_declared_label is not None:
        nl = _norm_key(eff_declared_label)
        if nl in FAVOURABLE_LABELS and verdict not in ("snapshot_asof_verified", "snapshot_noop_verified"):
            contradictions.append(f"favourable_label_{nl}_contradicts_{verdict}")
        if is_stale and nl in ("live", "fresh", "current", "latest", "complete"):
            contradictions.append(f"stale_snapshot_presented_{nl}")

    denom = {
        "requested_source_count": len(requested_sources),
        "resolved_active_count": resolved_active_count,
        "resolved_unknown_count": resolved_unknown_count,
        "expired_or_compacted_count": expired_or_compacted_count,
        "missing_snapshot_count": missing_snapshot_count,
        "snapshot_record_count": len(norm_snaps),
        "pointer_record_count": len(norm_ptrs),
        "write_event_count": len(norm_writes),
        "noop_write_count": noop_write_count,
        "no_change_snapshot_fabricated_count": no_change_snapshot_fabricated_count,
        "broken_parent_chain_count": broken_parent_chain_count,
        "future_snapshot_count": future_snapshot_count,
        "supplied_diff_mismatch_count": supplied_diff_mismatch_count,
        "unsealed_record_count": unsealed_record_count,
        "missing_gate_count": missing_gate_count,
    }

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveats_sorted = sorted(set(caveats))

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="snapshot_asof",
        candidate_verdict=verdict,
        records={"snapshots": snapshots, "current_pointers": current_pointers, "write_events": write_events, "query": query},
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
        "query_id": query_id,
        "query_mode": query_mode,
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "is_stale": is_stale,
        "mixed_age_sources": mixed_age_sources,
        "single_instant_consistent": single_instant_consistent,
        "age_spread_seconds": age_spread_seconds,
        "no_new_snapshot": no_new_snapshot,
        "source_resolutions": source_resolutions,
        "diff_audit": diff_audit,
        "denominator": denom,
        "declared_label": eff_declared_label,
        "declared_scope": eff_declared_scope,
        "declared_total_sources": q_obj["declared_total_sources"] if q_obj is not None else None,
        "catalog_wide_verified": False,
        "refusals": refusals_sorted,
        "reasons": reasons_sorted,
        "contradictions": contradictions_sorted,
        "caveats": caveats_sorted,
        "label_contradicts_shape": bool(contradictions_sorted),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(SNAPSHOT_ASOF_LIMITATIONS),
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
        raise SnapshotAsOfFailure("type_error", "report must be a mapping")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise SnapshotAsOfFailure("unknown_key", f"Unknown key(s) in report: {unknown}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise SnapshotAsOfFailure("missing_report_fields", f"Evaluation report missing field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise SnapshotAsOfFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "catalog_wide_verified", "live_connectors_executed"):
        if report[must_false] is not False:
            raise SnapshotAsOfFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "offline_records_only",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise SnapshotAsOfFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise SnapshotAsOfFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise SnapshotAsOfFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise SnapshotAsOfFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise SnapshotAsOfFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise SnapshotAsOfFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise SnapshotAsOfFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise SnapshotAsOfFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise SnapshotAsOfFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise SnapshotAsOfFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    for bf in ("claim_blocked", "partial", "is_stale", "mixed_age_sources", "single_instant_consistent", "no_new_snapshot", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise SnapshotAsOfFailure("type_error", f"report.{bf} must be strict bool")
    _require_strict_int(report["age_spread_seconds"], "report.age_spread_seconds", lo=0)

    if report["surface"] in DE_SCOPED_SURFACES:
        raise SnapshotAsOfFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES and report["surface"] != "unknown":
        raise SnapshotAsOfFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    as_of_dt_opt: datetime | None = None
    if report["as_of_utc"] is not None:
        as_of_dt_opt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt_opt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise SnapshotAsOfFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    if not isinstance(report["query_mode"], str) or (
        report["query_mode"] not in QUERY_MODES and report["query_mode"] != "unknown"
    ):
        raise SnapshotAsOfFailure("rederivation_mismatch", f"invalid query_mode: {report['query_mode']!r}")
    if report["query_id"] != "unknown":
        _check_clean_id(report["query_id"], "report.query_id")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise SnapshotAsOfFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)

    if denom["snapshot_record_count"] > eff_policy["max_snapshots"]:
        raise SnapshotAsOfFailure("rederivation_mismatch", "snapshot_record_count exceeds policy.max_snapshots")
    if denom["pointer_record_count"] > eff_policy["max_sources"]:
        raise SnapshotAsOfFailure("rederivation_mismatch", "pointer_record_count exceeds policy.max_sources")
    if denom["write_event_count"] > eff_policy["max_write_events"]:
        raise SnapshotAsOfFailure("rederivation_mismatch", "write_event_count exceeds policy.max_write_events")
    if denom["requested_source_count"] > eff_policy["max_sources"]:
        raise SnapshotAsOfFailure("rederivation_mismatch", "requested_source_count exceeds policy.max_sources")
    if denom["noop_write_count"] > denom["write_event_count"]:
        raise SnapshotAsOfFailure("rederivation_mismatch", "noop_write_count exceeds write_event_count")
    if denom["noop_write_count"] > 0 and report["no_new_snapshot"] is not True:
        raise SnapshotAsOfFailure("rederivation_mismatch", "noop_write_count > 0 requires no_new_snapshot=true")

    sr_list = report["source_resolutions"]
    if not isinstance(sr_list, list):
        raise SnapshotAsOfFailure("type_error", "report.source_resolutions must be a list")
    c_act = c_unk = c_exp = c_miss = 0
    seen_sr_sources: set[str] = set()
    known_snap_keys: set[tuple[str, str]] = set()
    resolved_ts: list[datetime] = []
    for sr in sr_list:
        if not isinstance(sr, Mapping):
            raise SnapshotAsOfFailure("type_error", "source_resolution must be a mapping")
        if sr.get("absence_claimable") is not False:
            raise SnapshotAsOfFailure("invariant_violation", "source_resolution.absence_claimable must be false")
        if sr.get("served_current_fallback") is not False:
            raise SnapshotAsOfFailure("invariant_violation", "source_resolution.served_current_fallback must be false")
        sr_src = _check_clean_id(sr.get("source_id"), "source_resolution.source_id")
        if sr_src in seen_sr_sources:
            raise SnapshotAsOfFailure("rederivation_mismatch", f"duplicate source_resolution for {sr_src!r}")
        seen_sr_sources.add(sr_src)
        sr_status = sr.get("resolution_status")
        if sr_status == "resolved_active":
            c_act += 1
            sid_val = _check_clean_id(sr.get("snapshot_id"), "source_resolution.snapshot_id")
            known_snap_keys.add((sr_src, sid_val))
            if sr.get("snapshot_status") != "active":
                raise SnapshotAsOfFailure("rederivation_mismatch", "resolved_active requires snapshot_status='active'")
            sdig = _check_opt_sha256(sr.get("snapshot_digest"), "source_resolution.snapshot_digest")
            if sdig is None:
                raise SnapshotAsOfFailure("rederivation_mismatch", "resolved_active requires snapshot_digest")
            if sr.get("row_count") is None:
                raise SnapshotAsOfFailure("rederivation_mismatch", "resolved_active requires row_count")
            _require_strict_int(sr.get("row_count"), "source_resolution.row_count", lo=0)
            if sr.get("created_at_utc") is None:
                raise SnapshotAsOfFailure("rederivation_mismatch", "resolved_active requires created_at_utc")
            s_dt = parse_iso_utc(sr["created_at_utc"], "source_resolution.created_at_utc")
            if as_of_dt_opt is not None:
                if (s_dt - as_of_dt_opt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                    raise SnapshotAsOfFailure("rederivation_mismatch", "resolved_active snapshot timestamp in future")
                if (as_of_dt_opt - s_dt).total_seconds() > eff_policy["max_record_age_seconds"] and report["is_stale"] is not True:
                    raise SnapshotAsOfFailure("rederivation_mismatch", "stale resolved_active requires is_stale=true")
            resolved_ts.append(s_dt)
        else:
            c_unk += 1
            if sr_status in ("unknown_expired", "unknown_compacted"):
                c_exp += 1
                if sr.get("snapshot_id") is not None:
                    known_snap_keys.add((sr_src, _check_clean_id(sr["snapshot_id"], "source_resolution.snapshot_id")))
            elif sr_status == "unknown_missing":
                c_miss += 1
            elif sr_status == "unknown_status":
                if sr.get("snapshot_id") is not None:
                    known_snap_keys.add((sr_src, _check_clean_id(sr["snapshot_id"], "source_resolution.snapshot_id")))
            else:
                raise SnapshotAsOfFailure("rederivation_mismatch", f"invalid resolution_status: {sr_status!r}")
    if report["query_mode"] in ("at_time", "at_version"):
        if (
            len(sr_list) != denom["requested_source_count"]
            or c_act != denom["resolved_active_count"]
            or c_unk != denom["resolved_unknown_count"]
        ):
            raise SnapshotAsOfFailure("rederivation_mismatch", "source_resolutions disagree with denominator")
        if denom["expired_or_compacted_count"] < c_exp or denom["missing_snapshot_count"] < c_miss:
            raise SnapshotAsOfFailure("rederivation_mismatch", "source_resolution unknown breakdown disagrees with denominator")
    elif report["query_mode"] == "diff_snapshots":
        if c_act != denom["resolved_active_count"] or c_unk != denom["resolved_unknown_count"] or len(sr_list) != 0:
            raise SnapshotAsOfFailure("rederivation_mismatch", "diff_snapshots must not carry source_resolutions")

    if len(resolved_ts) >= 2:
        expected_spread = int((max(resolved_ts) - min(resolved_ts)).total_seconds())
        expected_mixed = expected_spread > 0
        if report["age_spread_seconds"] != expected_spread:
            raise SnapshotAsOfFailure(
                "rederivation_mismatch",
                f"age_spread_seconds={report['age_spread_seconds']} != derived {expected_spread}",
            )
        if report["mixed_age_sources"] != expected_mixed:
            raise SnapshotAsOfFailure("rederivation_mismatch", "mixed_age_sources disagrees with resolved timestamps")
        if expected_mixed and report["single_instant_consistent"] is not False:
            raise SnapshotAsOfFailure("rederivation_mismatch", "mixed_age_sources requires single_instant_consistent=false")
        if expected_mixed and "mixed_age_sources_named" not in report["caveats"]:
            raise SnapshotAsOfFailure("rederivation_mismatch", "mixed_age_sources requires mixed_age_sources_named caveat")
    else:
        if report["age_spread_seconds"] != 0:
            raise SnapshotAsOfFailure(
                "rederivation_mismatch",
                f"age_spread_seconds={report['age_spread_seconds']} must be 0 with <2 resolved timestamps",
            )
        if report["mixed_age_sources"] is not False:
            raise SnapshotAsOfFailure("rederivation_mismatch", "mixed_age_sources must be false with <2 resolved timestamps")

    da = report["diff_audit"]
    if not isinstance(da, Mapping) or set(da.keys()) != REQUIRED_DIFF_AUDIT_KEYS:
        raise SnapshotAsOfFailure("missing_report_fields", "report.diff_audit missing/unknown keys")
    if da["absence_claimable"] is not False:
        raise SnapshotAsOfFailure("invariant_violation", "diff_audit.absence_claimable must be false")
    valid_da_statuses = {
        "not_requested",
        "derived_verified",
        "unknown_incomplete_spec",
        "unknown_missing_snapshot",
        "unknown_expired_or_compacted",
        "unknown_missing_entries",
        "unknown_unreconciled",
    }
    if da["status"] not in valid_da_statuses:
        raise SnapshotAsOfFailure("rederivation_mismatch", f"invalid diff_audit.status: {da['status']!r}")
    if da["status"] == "derived_verified":
        da_src = _check_clean_id(da.get("source_id"), "diff_audit.source_id")
        da_from = _check_clean_id(da.get("from_snapshot_id"), "diff_audit.from_snapshot_id")
        da_to = _check_clean_id(da.get("to_snapshot_id"), "diff_audit.to_snapshot_id")
        known_snap_keys.add((da_src, da_from))
        known_snap_keys.add((da_src, da_to))
        if (
            len(da["added_keys"]) != da["added_count"]
            or len(da["removed_keys"]) != da["removed_count"]
            or len(da["changed_keys"]) != da["changed_count"]
            or da["before_row_count"] != da["removed_count"] + da["changed_count"] + da["unchanged_count"]
            or da["after_row_count"] != da["added_count"] + da["changed_count"] + da["unchanged_count"]
            or da["reconciled"] is not True
        ):
            raise SnapshotAsOfFailure("rederivation_mismatch", "diff_audit counts fail reconciliation")
        if da_from == da_to and da["no_change_diff"] is not True:
            raise SnapshotAsOfFailure("rederivation_mismatch", "same-snapshot diff requires no_change_diff=true")
        if da["supplied_diff_checked"] is True and da["supplied_diff_matched"] is False and denom["supplied_diff_mismatch_count"] == 0:
            raise SnapshotAsOfFailure("rederivation_mismatch", "supplied_diff mismatch not counted in denominator")
    elif da["status"] == "unknown_expired_or_compacted":
        c_exp += 1
    elif da["status"] in ("unknown_missing_snapshot",):
        c_miss += 1

    if denom["snapshot_record_count"] < len(known_snap_keys):
        raise SnapshotAsOfFailure(
            "rederivation_mismatch",
            f"snapshot_record_count={denom['snapshot_record_count']} < referenced snapshots {len(known_snap_keys)}",
        )
    if denom["expired_or_compacted_count"] > c_exp and report["verdict"] == "snapshot_asof_verified":
        raise SnapshotAsOfFailure("rederivation_mismatch", "expired_or_compacted_count disagrees with audits")
    if denom["missing_snapshot_count"] > c_miss and report["verdict"] == "snapshot_asof_verified":
        raise SnapshotAsOfFailure("rederivation_mismatch", "missing_snapshot_count disagrees with audits")

    if report["mixed_age_sources"] and report["single_instant_consistent"]:
        raise SnapshotAsOfFailure("rederivation_mismatch", "mixed_age_sources cannot set single_instant_consistent=true")
    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise SnapshotAsOfFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    id_leaks = _scan_report_for_unmasked_identifiers(report)
    if id_leaks:
        raise SnapshotAsOfFailure("unmasked_identifier_leak", f"Unmasked identifier(s) in report: {id_leaks}")

    if verdict == "snapshot_asof_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["is_stale"] is not False
            or report["query_mode"] not in QUERY_MODES
            or report["query_id"] == "unknown"
            or report["surface"] not in VALID_SURFACES
            or report["as_of_utc"] is None
            or report["refusals"]
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["resolved_unknown_count"] > 0
            or denom["expired_or_compacted_count"] > 0
            or denom["missing_snapshot_count"] > 0
            or denom["broken_parent_chain_count"] > 0
            or denom["future_snapshot_count"] > 0
            or denom["no_change_snapshot_fabricated_count"] > 0
            or denom["supplied_diff_mismatch_count"] > 0
            or "missing_current_pointer" in report["reasons"]
            or "stale_current_pointer" in report["reasons"]
            or "declared_total_sources_mismatch" in report["reasons"]
            or "whole_scope_missing_denominator" in report["reasons"]
            or (
                report["declared_total_sources"] is not None
                and report["declared_total_sources"] != denom["requested_source_count"]
            )
            or (
                report["query_mode"] in ("at_time", "at_version")
                and (
                    denom["pointer_record_count"] < denom["requested_source_count"]
                    or any(sr.get("current_pointer_snapshot_id") is None for sr in sr_list)
                )
            )
        ):
            raise SnapshotAsOfFailure("rederivation_mismatch", "snapshot_asof_verified invariants violated")
    elif verdict == "snapshot_noop_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["is_stale"] is not False
            or report["no_new_snapshot"] is not True
            or report["query_mode"] not in QUERY_MODES
            or report["query_id"] == "unknown"
            or report["surface"] not in VALID_SURFACES
            or report["as_of_utc"] is None
            or denom["noop_write_count"] == 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["resolved_unknown_count"] > 0
            or denom["expired_or_compacted_count"] > 0
            or denom["missing_snapshot_count"] > 0
            or denom["broken_parent_chain_count"] > 0
            or denom["future_snapshot_count"] > 0
            or denom["no_change_snapshot_fabricated_count"] > 0
            or denom["supplied_diff_mismatch_count"] > 0
            or "missing_current_pointer" in report["reasons"]
            or "stale_current_pointer" in report["reasons"]
            or report["refusals"]
            or (da["status"] != "not_requested" and (da["status"] != "derived_verified" or da["no_change_diff"] is not True))
        ):
            raise SnapshotAsOfFailure("rederivation_mismatch", "snapshot_noop_verified invariants violated")
    elif report["claim_blocked"] is not True or report["partial"] is not True:
        raise SnapshotAsOfFailure("rederivation_mismatch", f"verdict {verdict!r} must set claim_blocked=true and partial=true")


def verify_snapshot_asof(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    snapshots: Sequence[Mapping[str, Any]] | None = None,
    current_pointers: Sequence[Mapping[str, Any]] | None = None,
    write_events: Sequence[Mapping[str, Any]] | None = None,
    query: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, cross-checks, and source re-derivation when source records are supplied."""
    _verify_report_internal_consistency(report)
    if snapshots is None and query is None:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise SnapshotAsOfFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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
    expected = evaluate_snapshot_asof(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        snapshots=snapshots,
        current_pointers=current_pointers,
        write_events=write_events,
        query=query,
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise SnapshotAsOfFailure(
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
            raise SnapshotAsOfFailure("type_error", "verify_source must be a mapping")
        v = verify_snapshot_asof(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_snapshot_asof_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"snapshot_asof:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "snp_run_id", str(report["run_id"]))
    _add(subj, "snp_surface", str(report["surface"]))
    _add(subj, "snp_query_id", str(report["query_id"]))
    _add(subj, "snp_query_mode", str(report["query_mode"]))
    _add(subj, "snp_verdict", str(report["verdict"]))
    _add(subj, "snp_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "snp_partial", str(bool(report["partial"])).lower())
    _add(subj, "snp_mixed_age_sources", str(bool(report["mixed_age_sources"])).lower())
    _add(subj, "snp_single_instant_consistent", str(bool(report["single_instant_consistent"])).lower())
    _add(subj, "snp_age_spread_seconds", str(report["age_spread_seconds"]))
    _add(subj, "snp_no_new_snapshot", str(bool(report["no_new_snapshot"])).lower())
    _add(subj, "snp_live_connectors_executed", "false")
    _add(subj, "snp_catalog_wide_verified", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"snp_{k}", str(d[k]))
    da = report["diff_audit"]
    _add(subj, "snp_diff_status", str(da["status"]))
    _add(subj, "snp_diff_added_count", str(da["added_count"]))
    _add(subj, "snp_diff_removed_count", str(da["removed_count"]))
    _add(subj, "snp_diff_changed_count", str(da["changed_count"]))
    _add(subj, "snp_diff_unchanged_count", str(da["unchanged_count"]))
    for sr in report["source_resolutions"]:
        ss = f"{subj}:source:{sr['source_id']}"
        _add(ss, "snp_source_resolution_status", str(sr["resolution_status"]))
        _add(ss, "snp_source_snapshot_id", str(sr["snapshot_id"] or "unknown"))
        _add(ss, "snp_source_created_at_utc", str(sr["created_at_utc"] or "unknown"))
        _add(ss, "snp_source_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "snp_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "snp_contradiction", str(c))
    for cv in report["caveats"]:
        _add(subj, "snp_caveat", str(cv))
    _add(subj, "snp_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "snp_export_verification", export_verification)
    _add(subj, "snp_absence_claimable", "false")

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
        "query_id": report["query_id"],
        "query_mode": report["query_mode"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "claim_blocked": report["claim_blocked"],
        "partial": report["partial"],
        "is_stale": report["is_stale"],
        "mixed_age_sources": report["mixed_age_sources"],
        "single_instant_consistent": report["single_instant_consistent"],
        "age_spread_seconds": report["age_spread_seconds"],
        "no_new_snapshot": report["no_new_snapshot"],
        "source_resolutions": list(report["source_resolutions"]),
        "diff_audit": dict(report["diff_audit"]),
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
    proj["asof_query_usable"] = report["verdict"] == "snapshot_asof_verified" and not report["claim_blocked"]
    proj["noop_write_confirmed"] = report["verdict"] == "snapshot_noop_verified" and report["no_new_snapshot"]
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="model_gateway", verify_source=verify_source)
    proj["context_safe_for_time_travel_answer"] = (
        report["verdict"] in ("snapshot_asof_verified", "snapshot_noop_verified") and not report["claim_blocked"]
    )
    proj["needs_mixed_age_caveat"] = bool(report["mixed_age_sources"] or report["claim_blocked"] or report["partial"])
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["broken_parent_chain_count"] = report["denominator"]["broken_parent_chain_count"]
    proj["future_snapshot_count"] = report["denominator"]["future_snapshot_count"]
    proj["no_change_snapshot_fabricated_count"] = report["denominator"]["no_change_snapshot_fabricated_count"]
    proj["supplied_diff_mismatch_count"] = report["denominator"]["supplied_diff_mismatch_count"]
    return proj
