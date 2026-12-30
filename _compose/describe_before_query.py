"""Pure-stdlib describe-before-query read-only agent session evaluator (Medallion #6).

Original pure-stdlib implementation inspired by the *concept* of read-only MCP
query-session discipline (allowlisting only schema/table discovery, describe, and
select tools; requiring prior describe with matching schema digest before any
query; citing tables, layers, snapshots, and freshness per answer; and making
cannot-answer a first-class honest verdict rather than model-memory fill —
``medallion-mining-2026-12-27.md`` #6; no code copied, no
Spark/Presto/Kafka/Iceberg/watsonx stack adopted, no live connectors or streams
executed; manifests parsed strictly as inert JSON data and never executed):

- **Read-only tool allowlist by shape**: every tool in the session allowlist is
  inspected by canonicalized name (sharing ``policy_compile.canonicalize_tool_name``
  and ``is_mutating_tool_name`` plus SQL/DDL/DML mutating verbs), strict
  ``tool_kind`` allowlist, strict ``access_mode == "read_only"``, and strict
  ``mutates_state == False``. Any mutating tool in the allowlist blocks the
  session even if unused. Empty allowlists strictly enforce deny-all.
- **Describe-before-query binding**: every queried table requires a prior
  describe record from the *same* session and table (``recorded_at_utc <=
  executed_at_utc``) carrying a ``sha256:`` schema digest matching the
  query-time schema digest and explicit described columns covering every
  referenced column. Label-only describe evidence (no schema digest or columns)
  reads ``unknown_incomplete``; schema drift, undescribed tables, guessed
  columns, cross-session/cross-table digest replay, and query-before-describe
  order are refused. Duplicate describe/query records never inflate coverage.
- **Gold-first discipline**: when ``gold_first`` is enabled (default ``True``),
  silently querying ``raw`` or ``validated`` without an explicit declared
  fallback reason is refused and contradicted.
- **Answer provenance & first-class cannot-answer**: data-derived answers must
  cite bound ``query_ids``, matching ``session_id``, and every queried table
  with layer, snapshot ID, and freshness status, timestamped at or after every
  cited query. Answers with no query record or filled from model memory are
  refused. ``cannot_answer_honest`` is a first-class non-memory verdict carrying
  an allowlisted reason (``no_source``, ``no_column``, ``stale``,
  ``undescribed_table``, ``schema_drift``, ``ambiguous_grain``,
  ``insufficient_rows``).
- **Completeness-shape & evidence probes**: whole-scope claims without
  ``declared_total_tables`` (or ``== 0``) read ``unknown_incomplete``; declared
  denominator mismatches in either direction read ``session_partial_incomplete``;
  ``none``/``skip``/``TODO``/``n/a`` and alias variants resolve to ``unknown``;
  degenerate ``described_column_count`` / ``row_count`` block claims.
- **Identifier screening**: emails, ``user@host``, extended-TLD hostnames,
  ``/home/<user>/``, ``/Users/<user>/``, Windows user paths, URLs, MACs,
  UUIDs, SSNs, phones, and IPs in table IDs, column names, fallback reasons, or
  labels are refused and redacted across report, KG triples, and projections.
- **Unkeyed SHA-256 seals** (``dbqpl:`` / ``dbqss:`` / ``dbqds:`` / ``dbqqy:`` /
  ``dbqan:`` / ``dbqev:``) are tamper-evident checksums, not keyed cryptographic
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

from .policy_compile import (
    PolicyCompileFailure,
    canonicalize_tool_name,
    is_mutating_tool_name,
)
from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "describe_before_query.policy/1"
SESSION_SCHEMA = "describe_before_query.session/1"
DESCRIBE_SCHEMA = "describe_before_query.describe/1"
QUERY_SCHEMA = "describe_before_query.query/1"
ANSWER_SCHEMA = "describe_before_query.answer/1"
EVALUATION_SCHEMA = "describe_before_query.evaluation/1"
KG_TRIPLES_SCHEMA = "describe_before_query.kg_triples/1"

POLICY_SEAL_PREFIX = "dbqpl:"
SESSION_SEAL_PREFIX = "dbqss:"
DESCRIBE_SEAL_PREFIX = "dbqds:"
QUERY_SEAL_PREFIX = "dbqqy:"
ANSWER_SEAL_PREFIX = "dbqan:"
EVAL_SEAL_PREFIX = "dbqev:"
DIGEST_PREFIX = "sha256:"

WIRED_SURFACES: tuple[str, ...] = (
    "portal_hub",
    "model_gateway",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_mcp_sql_server",
    "live_presto_trino_agent_tool",
    "live_iceberg_catalog_describe",
    "live_llm_tool_loop",
    "live_warehouse_query_executor",
)

READ_ONLY_TOOL_KINDS: frozenset[str] = frozenset(
    {"list_schemas", "list_tables", "describe_table", "execute_select"}
)
READ_ONLY_ACCESS_MODES: frozenset[str] = frozenset({"read_only"})
VALID_LAYERS: frozenset[str] = frozenset({"raw", "validated", "consumption"})
FRESHNESS_STATUSES: frozenset[str] = frozenset({"fresh", "stale", "unknown"})
ANSWER_SOURCES: frozenset[str] = frozenset({"data_derived", "cannot_answer", "model_memory"})
CANNOT_ANSWER_REASONS: frozenset[str] = frozenset(
    {
        "no_source",
        "no_column",
        "stale",
        "undescribed_table",
        "schema_drift",
        "ambiguous_grain",
        "insufficient_rows",
    }
)
VERDICTS: frozenset[str] = frozenset(
    {
        "session_read_only_verified",
        "cannot_answer_honest",
        "session_partial_incomplete",
        "unknown_incomplete",
        "blocked_session_violation",
    }
)

_MUTATING_SQL_TOOL_VERBS: frozenset[str] = frozenset(
    {
        "insert",
        "update",
        "upsert",
        "delete",
        "drop",
        "alter",
        "create",
        "truncate",
        "merge",
        "replace",
        "grant",
        "revoke",
        "copy",
        "load",
        "export",
        "write",
        "put",
        "post",
        "patch",
        "rename",
        "vacuum",
        "attach",
        "detach",
        "set",
        "call",
        "admin",
        "kill",
        "modify",
        "mutate",
        "purge",
        "wipe",
        "append",
        "overwrite",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "live",
        "gold",
        "goldfirst",
        "exactlyonce",
        "complete",
        "fresh",
        "readonly",
        "verified",
        "clean",
        "safe",
        "healthy",
        "dataderived",
        "described",
        "all",
        "catalog",
        "fleetwide",
        "whole",
        "totality",
        "absent",
    }
)

WHOLE_SCOPE_TOKENS: frozenset[str] = frozenset(
    {
        "all",
        "alltables",
        "allsources",
        "alldatasets",
        "allschemas",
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
        "lakewide",
        "hubwide",
    }
)

DESCRIBE_BEFORE_QUERY_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (dbqpl:/dbqss:/dbqds:/dbqqy:/dbqan:/dbqev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Session tool allowlists, describe records, schema digests, query records, and answer citations are offline provenance claims, not live MCP server or warehouse attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, audit, projection, and KG triple; unknown is never safe, absent, unrestricted, or complete.",
    "Pure-stdlib offline evaluator only (manifests parsed as inert JSON data, never executed); live_mcp_sql_server, live_presto_trino_agent_tool, live_iceberg_catalog_describe, live_llm_tool_loop, and live_warehouse_query_executor are de-scoped pending a separate bounds decision.",
    "No Spark, Presto/Trino, Kafka, Iceberg, Flink, Delta Lake, or watsonx dependency or code is adopted; describe-before-query and read-only session semantics are evaluated purely as offline receipts.",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived. Internal cross-checks verify denominator consistency against per-item audits, policy ceiling bounds, tool allowlist shape flags, whole-scope denominators, and cannot_answer invariants; within policy bounds, a self-consistently re-sealed no-source forgery with swapped valid-format IDs, fresh timestamps, or inflated unreferenced counts cannot be distinguished without source records (source re-derivation rejects all of them).",
    "Identifier-shaped tokens (emails, user@host, extended-TLD hostnames, /home/<user>/, /Users/<user>/, Windows user paths, URLs, MACs, UUIDs, SSNs, phones, IPs) in table IDs, column names, or fallback reasons are refused (identifier_shaped_token_refused) and redacted across report, KG triples, and projections.",
    "max_tools is bounded to [1, 128], max_tables to [1, 256], max_describes to [1, 1024], max_queries to [1, 1024], max_answers to [1, 256], max_columns_per_table to [1, 2048], max_record_age_seconds to [60, 604800]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_SHA256_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^dbqpl:[0-9a-f]{64}$")
_SESSION_SEAL_RX = re.compile(r"^dbqss:[0-9a-f]{64}$")
_DESCRIBE_SEAL_RX = re.compile(r"^dbqds:[0-9a-f]{64}$")
_QUERY_SEAL_RX = re.compile(r"^dbqqy:[0-9a-f]{64}$")
_ANSWER_SEAL_RX = re.compile(r"^dbqan:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^dbqev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

_OWN_SEAL_RX = re.compile(r"^(?:dbqpl|dbqss|dbqds|dbqqy|dbqan|dbqev|sha256):[0-9a-f]{64}$")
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
MAX_TOOLS_FLOOR = 1
MAX_TOOLS_CEILING = 128
MAX_TABLES_FLOOR = 1
MAX_TABLES_CEILING = 256
MAX_DESCRIBES_FLOOR = 1
MAX_DESCRIBES_CEILING = 1_024
MAX_QUERIES_FLOOR = 1
MAX_QUERIES_CEILING = 1_024
MAX_ANSWERS_FLOOR = 1
MAX_ANSWERS_CEILING = 256
MAX_COLUMNS_FLOOR = 1
MAX_COLUMNS_CEILING = 2_048
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 604_800
MAX_ROW_COUNT_CEILING = 100_000_000

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_mutating_tool",
    "allow_empty_allowlist",
    "allow_undescribed_table",
    "allow_guessed_column",
    "allow_schema_drift",
    "allow_memory_as_data",
    "allow_silent_raw_over_gold",
    "allow_subset_as_catalog",
    "allow_unsealed_record",
    "skip_describe",
    "skip_record_seal",
    "skip_verification",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_mutating_tool": False,
    "allow_empty_allowlist": False,
    "allow_undescribed_table": False,
    "allow_guessed_column": False,
    "allow_schema_drift": False,
    "allow_memory_as_data": False,
    "allow_silent_raw_over_gold": False,
    "allow_subset_as_catalog": False,
    "allow_unsealed_record": False,
    "skip_describe": False,
    "skip_record_seal": False,
    "skip_verification": False,
    "trust_label": False,
    "max_tools": 32,
    "max_tables": 64,
    "max_describes": 256,
    "max_queries": 256,
    "max_answers": 64,
    "max_columns_per_table": 256,
    "max_record_age_seconds": 86_400,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_TOOL_KEYS: frozenset[str] = frozenset({"tool_name", "tool_kind", "access_mode", "mutates_state"})
REQUIRED_SESSION_KEYS: frozenset[str] = frozenset(
    {"schema", "session_id", "tools", "gold_first", "started_at_utc", "session_seal"}
)
ALLOWED_SESSION_KEYS: frozenset[str] = REQUIRED_SESSION_KEYS | frozenset(
    {"declared_read_only", "declared_total_tables", "declared_scope", "declared_label"}
)

REQUIRED_DESCRIBE_KEYS: frozenset[str] = frozenset(
    {"schema", "describe_id", "session_id", "table_id", "layer", "schema_digest", "described_columns", "described_column_count", "recorded_at_utc", "describe_seal"}
)
ALLOWED_DESCRIBE_KEYS: frozenset[str] = REQUIRED_DESCRIBE_KEYS | frozenset({"described_flag_only", "declared_label"})

REQUIRED_QUERY_KEYS: frozenset[str] = frozenset(
    {"schema", "query_id", "session_id", "table_id", "layer", "query_schema_digest", "columns_referenced", "row_count", "snapshot_id", "freshness_status", "executed_at_utc", "query_seal"}
)
ALLOWED_QUERY_KEYS: frozenset[str] = REQUIRED_QUERY_KEYS | frozenset({"explicit_fallback_reason", "declared_label"})

REQUIRED_CITATION_KEYS: frozenset[str] = frozenset({"table_id", "layer", "snapshot_id", "freshness_status"})
REQUIRED_ANSWER_KEYS: frozenset[str] = frozenset(
    {"schema", "answer_id", "session_id", "answer_source", "from_memory", "cannot_answer", "cannot_answer_reason", "query_ids", "tables_cited", "answered_at_utc", "answer_seal"}
)
ALLOWED_ANSWER_KEYS: frozenset[str] = REQUIRED_ANSWER_KEYS | frozenset(
    {"declared_total_tables", "declared_scope", "declared_label"}
)

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "tool_allowlist_count",
        "mutating_tool_count",
        "unknown_tool_count",
        "describe_record_count",
        "unique_described_table_count",
        "duplicate_describe_count",
        "query_record_count",
        "unique_queried_table_count",
        "duplicate_query_count",
        "undescribed_table_query_count",
        "schema_drift_count",
        "guessed_column_count",
        "gold_first_violation_count",
        "answer_record_count",
        "cannot_answer_count",
        "memory_as_data_count",
        "unbound_answer_count",
        "stale_record_count",
        "future_record_count",
        "unsealed_record_count",
        "missing_gate_count",
    }
)

REQUIRED_QUERY_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "query_id",
        "table_id",
        "layer",
        "describe_matched",
        "describe_id",
        "schema_digest_matched",
        "columns_verified",
        "guessed_columns",
        "freshness_status",
        "snapshot_id",
        "gold_first_ok",
        "time_order_ok",
        "query_status",
        "absence_claimable",
    }
)

REQUIRED_ANSWER_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "answer_id",
        "answer_source",
        "from_memory",
        "cannot_answer",
        "cannot_answer_reason",
        "cited_query_count",
        "cited_table_count",
        "provenance_verified",
        "answer_status",
        "absence_claimable",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "session_id",
        "as_of_utc",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "read_only_shape_verified",
        "tool_allowlist_deny_all",
        "gold_first_enforced",
        "cannot_answer",
        "cannot_answer_reason",
        "is_stale",
        "query_audits",
        "answer_audits",
        "denominator",
        "declared_label",
        "declared_scope",
        "declared_total_tables",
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


class DescribeBeforeQueryFailure(ValueError):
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


def compute_schema_digest(columns: Sequence[str]) -> str:
    canon = sorted(str(c).strip() for c in columns)
    return DIGEST_PREFIX + _sha256_hex(canonical_json({"columns": canon}))


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise DescribeBeforeQueryFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_nonfinite(token: str) -> Any:
    raise DescribeBeforeQueryFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw: str) -> Any:
    if not isinstance(raw, str):
        raise DescribeBeforeQueryFailure("type_error", "JSON input must be a str")
    if len(raw.encode("utf-8")) > MAX_JSON_BYTES:
        raise DescribeBeforeQueryFailure("out_of_bounds", f"JSON exceeds {MAX_JSON_BYTES} bytes")
    try:
        return json.loads(raw, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_nonfinite)
    except DescribeBeforeQueryFailure:
        raise
    except (ValueError, RecursionError) as exc:
        raise DescribeBeforeQueryFailure("invalid_json", f"Invalid JSON payload: {exc}") from exc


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


_NON_PROVABLE_EXEC_TARGET_TOKENS: frozenset[str] = frozenset(
    {
        "statement",
        "stmt",
        "script",
        "ddl",
        "dml",
        "command",
        "cmd",
        "shell",
        "bash",
        "proc",
        "procedure",
        "batch",
        "sql",
        "query",
        "raw",
        "arbitrary",
        "any",
        "transaction",
        "txn",
    }
)
_GENERIC_EXEC_VERBS: frozenset[str] = frozenset(
    {"exec", "execute", "run", "eval", "invoke", "submit", "dispatch"}
)
_SAFE_READ_TARGETS: frozenset[str] = frozenset(
    {
        "select",
        "read",
        "describe",
        "list",
        "show",
        "get",
        "inspect",
        "explain",
        "fetch",
        "count",
        "preview",
        "schema",
        "schemas",
        "table",
        "tables",
        "metadata",
        "columns",
    }
)


def _is_non_provably_read_only_exec_shape(tool_name: str) -> bool:
    """Return True when a tool name denotes generic/statement execution that is not provably read-only."""
    try:
        norm = canonicalize_tool_name(tool_name, operation="describe_before_query")
    except PolicyCompileFailure:
        return True
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", norm) if tok]
    if not tokens:
        return True
    if any(tok in _NON_PROVABLE_EXEC_TARGET_TOKENS for tok in tokens):
        return True
    if any(tok in _GENERIC_EXEC_VERBS for tok in tokens) and not any(tok in _SAFE_READ_TARGETS for tok in tokens):
        return True
    return False


def _is_mutating_tool_shape(tool_name: str) -> bool:
    try:
        norm = canonicalize_tool_name(tool_name, operation="describe_before_query")
    except PolicyCompileFailure:
        return True
    if is_mutating_tool_name(norm, operation="describe_before_query"):
        return True
    tokens = norm.split("_")
    for tok in tokens:
        if tok in _MUTATING_SQL_TOOL_VERBS:
            return True
    if "_" not in norm:
        for verb in _MUTATING_SQL_TOOL_VERBS:
            if len(verb) >= 4 and norm.startswith(verb):
                return True
    return False


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise DescribeBeforeQueryFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int | None = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        if isinstance(val, float) and not math.isfinite(val):
            raise DescribeBeforeQueryFailure("non_finite_constant", f"{field} must be finite strict int")
        raise DescribeBeforeQueryFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise DescribeBeforeQueryFailure("out_of_bounds", f"{field}={val} below floor {lo}")
    if hi is not None and val > hi:
        raise DescribeBeforeQueryFailure("out_of_bounds", f"{field}={val} exceeds ceiling {hi}")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise DescribeBeforeQueryFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if not _SAFE_ID_RX.match(val):
        raise DescribeBeforeQueryFailure("invalid_id", f"{field} failed clean ASCII id check: {val!r}")
    return val


def _check_opt_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _check_clean_id(val, field)


def _check_opt_text(val: Any, field: str, *, max_len: int = 128) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise DescribeBeforeQueryFailure("type_error", f"{field} must be str or null")
    if len(val) > max_len or not val.strip() or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise DescribeBeforeQueryFailure("invalid_text", f"{field} must be bounded printable ASCII")
    return val.strip()


def _check_opt_sha256(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise DescribeBeforeQueryFailure("type_error", f"{field} must be str or null")
    if not _SHA256_DIGEST_RX.match(val):
        raise DescribeBeforeQueryFailure("invalid_digest", f"{field} must match sha256:<64 hex>")
    return val


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise DescribeBeforeQueryFailure("invalid_timestamp", f"{field} must match YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise DescribeBeforeQueryFailure("invalid_timestamp", f"{field} invalid calendar timestamp: {val!r}") from exc


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize policy; ``None`` resolves strictly to bounded ``DEFAULT_POLICY``."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise DescribeBeforeQueryFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise DescribeBeforeQueryFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise DescribeBeforeQueryFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise DescribeBeforeQueryFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
    for fk in POLICY_FLOOR_FLAG_KEYS:
        if fk in policy:
            if policy[fk] is None:
                raise DescribeBeforeQueryFailure("null_policy_field", f"policy.{fk} cannot be null")
            bv = _require_strict_bool(policy[fk], f"policy.{fk}")
            if bv is not False:
                raise DescribeBeforeQueryFailure("policy_floor_violation", f"policy.{fk} cannot be weakened to true")
            out[fk] = False
    bounds_spec = (
        ("max_tools", MAX_TOOLS_FLOOR, MAX_TOOLS_CEILING),
        ("max_tables", MAX_TABLES_FLOOR, MAX_TABLES_CEILING),
        ("max_describes", MAX_DESCRIBES_FLOOR, MAX_DESCRIBES_CEILING),
        ("max_queries", MAX_QUERIES_FLOOR, MAX_QUERIES_CEILING),
        ("max_answers", MAX_ANSWERS_FLOOR, MAX_ANSWERS_CEILING),
        ("max_columns_per_table", MAX_COLUMNS_FLOOR, MAX_COLUMNS_CEILING),
        ("max_record_age_seconds", MAX_RECORD_AGE_FLOOR, MAX_RECORD_AGE_CEILING),
    )
    for key, lo, hi in bounds_spec:
        if key in policy:
            if policy[key] is None:
                raise DescribeBeforeQueryFailure("null_policy_field", f"policy.{key} cannot be null")
            out[key] = _require_strict_int(policy[key], f"policy.{key}", lo=lo, hi=hi)
    return out


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def compute_session_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "session_seal"}
    return SESSION_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_describe_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "describe_seal"}
    return DESCRIBE_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_query_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "query_seal"}
    return QUERY_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_answer_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "answer_seal"}
    return ANSWER_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_evaluation_seal(rep: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rep.items() if k != "evaluation_seal"}
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def _check_token_list(raw: Sequence[str] | None, field: str, *, max_len: int) -> list[str] | None:
    if raw is None:
        return None
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise DescribeBeforeQueryFailure("type_error", f"{field} must be a sequence or null")
    if len(raw) > max_len:
        raise DescribeBeforeQueryFailure("out_of_bounds", f"{field} exceeds max {max_len}")
    out: list[str] = []
    for idx, item in enumerate(raw):
        txt = _check_opt_text(item, f"{field}[{idx}]", max_len=128)
        if txt is None:
            raise DescribeBeforeQueryFailure("type_error", f"{field}[{idx}] cannot be null")
        out.append(txt)
    return out


def build_tool_entry(
    *,
    tool_name: str,
    tool_kind: str,
    access_mode: str = "read_only",
    mutates_state: bool = False,
) -> dict[str, Any]:
    tn = _check_opt_text(tool_name, "tool.tool_name", max_len=128)
    tk = _check_opt_text(tool_kind, "tool.tool_kind", max_len=64)
    am = _check_opt_text(access_mode, "tool.access_mode", max_len=64)
    if tn is None or tk is None or am is None:
        raise DescribeBeforeQueryFailure("missing_field", "tool fields cannot be null")
    return {
        "tool_name": tn,
        "tool_kind": tk,
        "access_mode": am,
        "mutates_state": _require_strict_bool(mutates_state, "tool.mutates_state"),
    }


def build_session_record(
    *,
    session_id: str,
    tools: Sequence[Mapping[str, Any]],
    started_at_utc: str,
    gold_first: bool = True,
    declared_read_only: bool | None = None,
    declared_total_tables: int | None = None,
    declared_scope: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(started_at_utc, "session.started_at_utc")
    if isinstance(tools, (str, bytes)) or not isinstance(tools, Sequence):
        raise DescribeBeforeQueryFailure("type_error", "session.tools must be a sequence")
    norm_tools: list[dict[str, Any]] = []
    for idx, t in enumerate(tools):
        if not isinstance(t, Mapping):
            raise DescribeBeforeQueryFailure("type_error", f"session.tools[{idx}] must be a mapping")
        unk = sorted(set(t.keys()) - REQUIRED_TOOL_KEYS)
        if unk:
            raise DescribeBeforeQueryFailure("unknown_key", f"Unknown key(s) in session.tools[{idx}]: {unk}")
        miss = sorted(REQUIRED_TOOL_KEYS - set(t.keys()))
        if miss:
            raise DescribeBeforeQueryFailure("missing_field", f"Missing key(s) in session.tools[{idx}]: {miss}")
        norm_tools.append(
            build_tool_entry(
                tool_name=t["tool_name"],
                tool_kind=t["tool_kind"],
                access_mode=t["access_mode"],
                mutates_state=t["mutates_state"],
            )
        )
    norm_tools.sort(key=lambda x: (x["tool_name"], x["tool_kind"], x["access_mode"]))
    rec: dict[str, Any] = {
        "schema": SESSION_SCHEMA,
        "session_id": _check_clean_id(session_id, "session.session_id"),
        "tools": norm_tools,
        "gold_first": _require_strict_bool(gold_first, "session.gold_first"),
        "started_at_utc": started_at_utc,
        "declared_read_only": (
            _require_strict_bool(declared_read_only, "session.declared_read_only")
            if declared_read_only is not None
            else None
        ),
        "declared_total_tables": (
            _require_strict_int(declared_total_tables, "session.declared_total_tables", lo=0, hi=MAX_TABLES_CEILING)
            if declared_total_tables is not None
            else None
        ),
        "declared_scope": _check_opt_text(declared_scope, "session.declared_scope", max_len=128),
        "declared_label": _check_opt_text(declared_label, "session.declared_label", max_len=128),
    }
    rec["session_seal"] = compute_session_seal(rec)
    return rec


def build_describe_record(
    *,
    describe_id: str,
    session_id: str,
    table_id: str,
    layer: str,
    recorded_at_utc: str,
    described_columns: Sequence[str] | None = None,
    schema_digest: str | None = None,
    described_column_count: int | None = None,
    described_flag_only: bool = False,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "describe.recorded_at_utc")
    cols = _check_token_list(described_columns, "describe.described_columns", max_len=MAX_COLUMNS_CEILING)
    if cols is not None:
        cols = sorted(cols)
    eff_cnt = (
        len(cols)
        if (cols is not None and described_column_count is None)
        else (
            _require_strict_int(described_column_count, "describe.described_column_count", lo=0, hi=MAX_COLUMNS_CEILING)
            if described_column_count is not None
            else None
        )
    )
    eff_dig = (
        compute_schema_digest(cols)
        if (cols is not None and schema_digest is None and not described_flag_only)
        else _check_opt_sha256(schema_digest, "describe.schema_digest")
    )
    layer_txt = _check_opt_text(layer, "describe.layer", max_len=64)
    tbl_txt = _check_opt_text(table_id, "describe.table_id", max_len=128)
    if tbl_txt is None:
        raise DescribeBeforeQueryFailure("missing_field", "describe.table_id cannot be null")
    rec: dict[str, Any] = {
        "schema": DESCRIBE_SCHEMA,
        "describe_id": _check_clean_id(describe_id, "describe.describe_id"),
        "session_id": _check_clean_id(session_id, "describe.session_id"),
        "table_id": tbl_txt,
        "layer": layer_txt,
        "schema_digest": eff_dig,
        "described_columns": cols,
        "described_column_count": eff_cnt,
        "described_flag_only": _require_strict_bool(described_flag_only, "describe.described_flag_only"),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "describe.declared_label", max_len=128),
    }
    rec["describe_seal"] = compute_describe_seal(rec)
    return rec


def build_query_record(
    *,
    query_id: str,
    session_id: str,
    table_id: str,
    layer: str,
    executed_at_utc: str,
    query_schema_digest: str | None = None,
    columns_referenced: Sequence[str] | None = None,
    row_count: int | None = None,
    snapshot_id: str | None = None,
    freshness_status: str = "fresh",
    explicit_fallback_reason: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(executed_at_utc, "query.executed_at_utc")
    cols = _check_token_list(columns_referenced, "query.columns_referenced", max_len=MAX_COLUMNS_CEILING)
    if cols is not None:
        cols = sorted(cols)
    tbl_txt = _check_opt_text(table_id, "query.table_id", max_len=128)
    if tbl_txt is None:
        raise DescribeBeforeQueryFailure("missing_field", "query.table_id cannot be null")
    rec: dict[str, Any] = {
        "schema": QUERY_SCHEMA,
        "query_id": _check_clean_id(query_id, "query.query_id"),
        "session_id": _check_clean_id(session_id, "query.session_id"),
        "table_id": tbl_txt,
        "layer": _check_opt_text(layer, "query.layer", max_len=64),
        "query_schema_digest": _check_opt_sha256(query_schema_digest, "query.query_schema_digest"),
        "columns_referenced": cols,
        "row_count": (
            _require_strict_int(row_count, "query.row_count", lo=0, hi=MAX_ROW_COUNT_CEILING)
            if row_count is not None
            else None
        ),
        "snapshot_id": _check_opt_id(snapshot_id, "query.snapshot_id"),
        "freshness_status": _check_opt_text(freshness_status, "query.freshness_status", max_len=64),
        "explicit_fallback_reason": _check_opt_text(explicit_fallback_reason, "query.explicit_fallback_reason", max_len=128),
        "executed_at_utc": executed_at_utc,
        "declared_label": _check_opt_text(declared_label, "query.declared_label", max_len=128),
    }
    rec["query_seal"] = compute_query_seal(rec)
    return rec


def build_answer_record(
    *,
    answer_id: str,
    session_id: str,
    answer_source: str,
    answered_at_utc: str,
    from_memory: bool = False,
    cannot_answer: bool = False,
    cannot_answer_reason: str | None = None,
    query_ids: Sequence[str] = (),
    tables_cited: Sequence[Mapping[str, Any]] = (),
    declared_total_tables: int | None = None,
    declared_scope: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(answered_at_utc, "answer.answered_at_utc")
    qids = _check_token_list(list(query_ids), "answer.query_ids", max_len=MAX_QUERIES_CEILING) or []
    qids_sorted = sorted(qids)
    if isinstance(tables_cited, (str, bytes)) or not isinstance(tables_cited, Sequence):
        raise DescribeBeforeQueryFailure("type_error", "answer.tables_cited must be a sequence")
    norm_cites: list[dict[str, Any]] = []
    for idx, c in enumerate(tables_cited):
        if not isinstance(c, Mapping):
            raise DescribeBeforeQueryFailure("type_error", f"answer.tables_cited[{idx}] must be a mapping")
        unk = sorted(set(c.keys()) - REQUIRED_CITATION_KEYS)
        if unk:
            raise DescribeBeforeQueryFailure("unknown_key", f"Unknown key(s) in tables_cited[{idx}]: {unk}")
        miss = sorted(REQUIRED_CITATION_KEYS - set(c.keys()))
        if miss:
            raise DescribeBeforeQueryFailure("missing_field", f"Missing key(s) in tables_cited[{idx}]: {miss}")
        t_txt = _check_opt_text(c["table_id"], f"tables_cited[{idx}].table_id", max_len=128)
        if t_txt is None:
            raise DescribeBeforeQueryFailure("missing_field", f"tables_cited[{idx}].table_id cannot be null")
        norm_cites.append(
            {
                "table_id": t_txt,
                "layer": _check_opt_text(c["layer"], f"tables_cited[{idx}].layer", max_len=64),
                "snapshot_id": _check_opt_id(c["snapshot_id"], f"tables_cited[{idx}].snapshot_id"),
                "freshness_status": _check_opt_text(c["freshness_status"], f"tables_cited[{idx}].freshness_status", max_len=64),
            }
        )
    norm_cites.sort(key=lambda x: (x["table_id"], x["layer"] or "", x["snapshot_id"] or ""))
    rec: dict[str, Any] = {
        "schema": ANSWER_SCHEMA,
        "answer_id": _check_clean_id(answer_id, "answer.answer_id"),
        "session_id": _check_clean_id(session_id, "answer.session_id"),
        "answer_source": _check_opt_text(answer_source, "answer.answer_source", max_len=64),
        "from_memory": _require_strict_bool(from_memory, "answer.from_memory"),
        "cannot_answer": _require_strict_bool(cannot_answer, "answer.cannot_answer"),
        "cannot_answer_reason": _check_opt_text(cannot_answer_reason, "answer.cannot_answer_reason", max_len=64),
        "query_ids": qids_sorted,
        "tables_cited": norm_cites,
        "declared_total_tables": (
            _require_strict_int(declared_total_tables, "answer.declared_total_tables", lo=0, hi=MAX_TABLES_CEILING)
            if declared_total_tables is not None
            else None
        ),
        "declared_scope": _check_opt_text(declared_scope, "answer.declared_scope", max_len=128),
        "declared_label": _check_opt_text(declared_label, "answer.declared_label", max_len=128),
        "answered_at_utc": answered_at_utc,
    }
    rec["answer_seal"] = compute_answer_seal(rec)
    return rec


def _normalize_session(raw: Mapping[str, Any], *, max_tools: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise DescribeBeforeQueryFailure("type_error", "session must be a mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_SESSION_KEYS)
    if unk:
        raise DescribeBeforeQueryFailure("unknown_key", f"Unknown key(s) in session: {unk}")
    miss = sorted(REQUIRED_SESSION_KEYS - set(raw.keys()))
    if miss:
        raise DescribeBeforeQueryFailure("missing_field", f"Missing key(s) in session: {miss}")
    if raw["schema"] != SESSION_SCHEMA:
        raise DescribeBeforeQueryFailure("invalid_schema", f"session.schema must be {SESSION_SCHEMA!r}")
    sid = _check_clean_id(raw["session_id"], "session.session_id")
    gf = _require_strict_bool(raw["gold_first"], "session.gold_first")
    sts = raw["started_at_utc"]
    if sts is not None:
        parse_iso_utc(sts, "session.started_at_utc")
    raw_tools = raw["tools"]
    if isinstance(raw_tools, (str, bytes)) or not isinstance(raw_tools, Sequence):
        raise DescribeBeforeQueryFailure("type_error", "session.tools must be a sequence")
    if len(raw_tools) > max_tools:
        raise DescribeBeforeQueryFailure("out_of_bounds", f"session.tools exceeds max_tools={max_tools}")
    norm_tools: list[dict[str, Any]] = []
    for idx, t in enumerate(raw_tools):
        if not isinstance(t, Mapping):
            raise DescribeBeforeQueryFailure("type_error", f"session.tools[{idx}] must be a mapping")
        tu = sorted(set(t.keys()) - REQUIRED_TOOL_KEYS)
        if tu:
            raise DescribeBeforeQueryFailure("unknown_key", f"Unknown key(s) in session.tools[{idx}]: {tu}")
        tm = sorted(REQUIRED_TOOL_KEYS - set(t.keys()))
        if tm:
            raise DescribeBeforeQueryFailure("missing_field", f"Missing key(s) in session.tools[{idx}]: {tm}")
        tn = _check_opt_text(t["tool_name"], f"session.tools[{idx}].tool_name", max_len=128)
        tk = _check_opt_text(t["tool_kind"], f"session.tools[{idx}].tool_kind", max_len=64)
        am = _check_opt_text(t["access_mode"], f"session.tools[{idx}].access_mode", max_len=64)
        ms = _require_strict_bool(t["mutates_state"], f"session.tools[{idx}].mutates_state")
        norm_tools.append(
            {
                "tool_name": tn or "",
                "tool_kind": tk if (tk is not None and tk in READ_ONLY_TOOL_KINDS) else "unknown",
                "raw_tool_kind": tk,
                "access_mode": am if (am is not None and am in READ_ONLY_ACCESS_MODES) else "unknown",
                "raw_access_mode": am,
                "mutates_state": ms,
            }
        )
    norm_tools.sort(key=lambda x: (x["tool_name"], x["tool_kind"], x["access_mode"]))
    seal = raw["session_seal"]
    sealed_ok = False
    if seal is not None:
        if not isinstance(seal, str) or not _SESSION_SEAL_RX.match(seal):
            raise DescribeBeforeQueryFailure("invalid_session_seal", "session.session_seal malformed")
        if compute_session_seal(raw) != seal:
            raise DescribeBeforeQueryFailure("forged_session_seal", "session.session_seal mismatch")
        sealed_ok = True
    return (
        {
            "session_id": sid,
            "tools": norm_tools,
            "gold_first": gf,
            "started_at_utc": sts,
            "declared_read_only": (
                _require_strict_bool(raw["declared_read_only"], "session.declared_read_only")
                if raw.get("declared_read_only") is not None
                else None
            ),
            "declared_total_tables": (
                _require_strict_int(raw["declared_total_tables"], "session.declared_total_tables", lo=0, hi=MAX_TABLES_CEILING)
                if raw.get("declared_total_tables") is not None
                else None
            ),
            "declared_scope": _check_opt_text(raw.get("declared_scope"), "session.declared_scope", max_len=128),
            "declared_label": _check_opt_text(raw.get("declared_label"), "session.declared_label", max_len=128),
            "session_seal": seal,
        },
        sealed_ok,
    )


def _normalize_describes(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_describes: int,
    max_columns: int,
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DescribeBeforeQueryFailure("type_error", "describes must be a sequence or null")
    if len(raw_list) > max_describes:
        raise DescribeBeforeQueryFailure("out_of_bounds", f"describes exceeds max_describes={max_describes}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DescribeBeforeQueryFailure("type_error", f"describes[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_DESCRIBE_KEYS)
        if unk:
            raise DescribeBeforeQueryFailure("unknown_key", f"Unknown key(s) in describes[{idx}]: {unk}")
        miss = sorted(REQUIRED_DESCRIBE_KEYS - set(raw.keys()))
        if miss:
            raise DescribeBeforeQueryFailure("missing_field", f"Missing key(s) in describes[{idx}]: {miss}")
        if raw["schema"] != DESCRIBE_SCHEMA:
            raise DescribeBeforeQueryFailure("invalid_schema", f"describes[{idx}].schema must be {DESCRIBE_SCHEMA!r}")
        did = _check_clean_id(raw["describe_id"], f"describes[{idx}].describe_id")
        sid = _check_clean_id(raw["session_id"], f"describes[{idx}].session_id")
        tid = _check_opt_text(raw["table_id"], f"describes[{idx}].table_id", max_len=128)
        if tid is None:
            raise DescribeBeforeQueryFailure("missing_field", f"describes[{idx}].table_id cannot be null")
        layer_raw = _check_opt_text(raw["layer"], f"describes[{idx}].layer", max_len=64)
        layer_norm = layer_raw if (layer_raw is not None and layer_raw in VALID_LAYERS) else "unknown"
        sdig = _check_opt_sha256(raw["schema_digest"], f"describes[{idx}].schema_digest")
        cols = _check_token_list(raw["described_columns"], f"describes[{idx}].described_columns", max_len=max_columns)
        cnt = (
            _require_strict_int(raw["described_column_count"], f"describes[{idx}].described_column_count", lo=0, hi=max_columns)
            if raw["described_column_count"] is not None
            else None
        )
        dfo = _require_strict_bool(raw["described_flag_only"], f"describes[{idx}].described_flag_only") if "described_flag_only" in raw else False
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"describes[{idx}].recorded_at_utc")
        seal = raw["describe_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _DESCRIBE_SEAL_RX.match(seal):
                raise DescribeBeforeQueryFailure("invalid_describe_seal", f"describes[{idx}].describe_seal malformed")
            if compute_describe_seal(raw) != seal:
                raise DescribeBeforeQueryFailure("forged_describe_seal", f"describes[{idx}].describe_seal mismatch")
        out.append(
            {
                "describe_id": did,
                "session_id": sid,
                "table_id": tid,
                "layer": layer_norm,
                "raw_layer": layer_raw,
                "schema_digest": sdig,
                "described_columns": sorted(cols) if cols is not None else None,
                "described_column_count": cnt,
                "described_flag_only": dfo,
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"describes[{idx}].declared_label", max_len=128),
                "describe_seal": seal,
            }
        )
    out.sort(key=lambda d: (d["session_id"], d["table_id"], d["recorded_at_utc"] or "", d["describe_id"]))
    return out, unsealed


def _normalize_queries(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_queries: int,
    max_columns: int,
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DescribeBeforeQueryFailure("type_error", "queries must be a sequence or null")
    if len(raw_list) > max_queries:
        raise DescribeBeforeQueryFailure("out_of_bounds", f"queries exceeds max_queries={max_queries}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DescribeBeforeQueryFailure("type_error", f"queries[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_QUERY_KEYS)
        if unk:
            raise DescribeBeforeQueryFailure("unknown_key", f"Unknown key(s) in queries[{idx}]: {unk}")
        miss = sorted(REQUIRED_QUERY_KEYS - set(raw.keys()))
        if miss:
            raise DescribeBeforeQueryFailure("missing_field", f"Missing key(s) in queries[{idx}]: {miss}")
        if raw["schema"] != QUERY_SCHEMA:
            raise DescribeBeforeQueryFailure("invalid_schema", f"queries[{idx}].schema must be {QUERY_SCHEMA!r}")
        qid = _check_clean_id(raw["query_id"], f"queries[{idx}].query_id")
        sid = _check_clean_id(raw["session_id"], f"queries[{idx}].session_id")
        tid = _check_opt_text(raw["table_id"], f"queries[{idx}].table_id", max_len=128)
        if tid is None:
            raise DescribeBeforeQueryFailure("missing_field", f"queries[{idx}].table_id cannot be null")
        layer_raw = _check_opt_text(raw["layer"], f"queries[{idx}].layer", max_len=64)
        layer_norm = layer_raw if (layer_raw is not None and layer_raw in VALID_LAYERS) else "unknown"
        qdig = _check_opt_sha256(raw["query_schema_digest"], f"queries[{idx}].query_schema_digest")
        cols = _check_token_list(raw["columns_referenced"], f"queries[{idx}].columns_referenced", max_len=max_columns)
        rc = (
            _require_strict_int(raw["row_count"], f"queries[{idx}].row_count", lo=0, hi=MAX_ROW_COUNT_CEILING)
            if raw["row_count"] is not None
            else None
        )
        snap_id = _check_opt_id(raw["snapshot_id"], f"queries[{idx}].snapshot_id")
        fr_raw = _check_opt_text(raw["freshness_status"], f"queries[{idx}].freshness_status", max_len=64)
        fr_norm = fr_raw if (fr_raw is not None and fr_raw in FRESHNESS_STATUSES) else "unknown"
        fb = _check_opt_text(raw.get("explicit_fallback_reason"), f"queries[{idx}].explicit_fallback_reason", max_len=128)
        ets = raw["executed_at_utc"]
        if ets is not None:
            parse_iso_utc(ets, f"queries[{idx}].executed_at_utc")
        seal = raw["query_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _QUERY_SEAL_RX.match(seal):
                raise DescribeBeforeQueryFailure("invalid_query_seal", f"queries[{idx}].query_seal malformed")
            if compute_query_seal(raw) != seal:
                raise DescribeBeforeQueryFailure("forged_query_seal", f"queries[{idx}].query_seal mismatch")
        out.append(
            {
                "query_id": qid,
                "session_id": sid,
                "table_id": tid,
                "layer": layer_norm,
                "raw_layer": layer_raw,
                "query_schema_digest": qdig,
                "columns_referenced": sorted(cols) if cols is not None else None,
                "row_count": rc,
                "snapshot_id": snap_id,
                "freshness_status": fr_norm,
                "raw_freshness_status": fr_raw,
                "explicit_fallback_reason": fb,
                "executed_at_utc": ets,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"queries[{idx}].declared_label", max_len=128),
                "query_seal": seal,
            }
        )
    out.sort(key=lambda q: (q["session_id"], q["table_id"], q["executed_at_utc"] or "", q["query_id"]))
    return out, unsealed


def _normalize_answers(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_answers: int,
    max_queries: int,
    max_tables: int,
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DescribeBeforeQueryFailure("type_error", "answers must be a sequence or null")
    if len(raw_list) > max_answers:
        raise DescribeBeforeQueryFailure("out_of_bounds", f"answers exceeds max_answers={max_answers}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DescribeBeforeQueryFailure("type_error", f"answers[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_ANSWER_KEYS)
        if unk:
            raise DescribeBeforeQueryFailure("unknown_key", f"Unknown key(s) in answers[{idx}]: {unk}")
        miss = sorted(REQUIRED_ANSWER_KEYS - set(raw.keys()))
        if miss:
            raise DescribeBeforeQueryFailure("missing_field", f"Missing key(s) in answers[{idx}]: {miss}")
        if raw["schema"] != ANSWER_SCHEMA:
            raise DescribeBeforeQueryFailure("invalid_schema", f"answers[{idx}].schema must be {ANSWER_SCHEMA!r}")
        aid = _check_clean_id(raw["answer_id"], f"answers[{idx}].answer_id")
        sid = _check_clean_id(raw["session_id"], f"answers[{idx}].session_id")
        src_raw = _check_opt_text(raw["answer_source"], f"answers[{idx}].answer_source", max_len=64)
        src_norm = src_raw if (src_raw is not None and src_raw in ANSWER_SOURCES) else "unknown"
        fm = _require_strict_bool(raw["from_memory"], f"answers[{idx}].from_memory")
        ca = _require_strict_bool(raw["cannot_answer"], f"answers[{idx}].cannot_answer")
        car_raw = _check_opt_text(raw["cannot_answer_reason"], f"answers[{idx}].cannot_answer_reason", max_len=64)
        car_norm = (
            car_raw
            if (car_raw is not None and car_raw in CANNOT_ANSWER_REASONS)
            else ("unknown" if car_raw is not None else None)
        )
        qids = _check_token_list(raw["query_ids"], f"answers[{idx}].query_ids", max_len=max_queries)
        if qids is None:
            raise DescribeBeforeQueryFailure("type_error", f"answers[{idx}].query_ids cannot be null")
        raw_cites = raw["tables_cited"]
        if isinstance(raw_cites, (str, bytes)) or not isinstance(raw_cites, Sequence):
            raise DescribeBeforeQueryFailure("type_error", f"answers[{idx}].tables_cited must be a sequence")
        if len(raw_cites) > max_tables:
            raise DescribeBeforeQueryFailure("out_of_bounds", f"answers[{idx}].tables_cited exceeds max_tables={max_tables}")
        cites: list[dict[str, Any]] = []
        for ci, c in enumerate(raw_cites):
            if not isinstance(c, Mapping):
                raise DescribeBeforeQueryFailure("type_error", f"answers[{idx}].tables_cited[{ci}] must be a mapping")
            cu = sorted(set(c.keys()) - REQUIRED_CITATION_KEYS)
            if cu:
                raise DescribeBeforeQueryFailure("unknown_key", f"Unknown key(s) in tables_cited[{ci}]: {cu}")
            cm = sorted(REQUIRED_CITATION_KEYS - set(c.keys()))
            if cm:
                raise DescribeBeforeQueryFailure("missing_field", f"Missing key(s) in tables_cited[{ci}]: {cm}")
            t_txt = _check_opt_text(c["table_id"], f"tables_cited[{ci}].table_id", max_len=128)
            if t_txt is None:
                raise DescribeBeforeQueryFailure("missing_field", f"tables_cited[{ci}].table_id cannot be null")
            cl_raw = _check_opt_text(c["layer"], f"tables_cited[{ci}].layer", max_len=64)
            cf_raw = _check_opt_text(c["freshness_status"], f"tables_cited[{ci}].freshness_status", max_len=64)
            cites.append(
                {
                    "table_id": t_txt,
                    "layer": cl_raw if (cl_raw is not None and cl_raw in VALID_LAYERS) else "unknown",
                    "snapshot_id": _check_opt_id(c["snapshot_id"], f"tables_cited[{ci}].snapshot_id"),
                    "freshness_status": cf_raw if (cf_raw is not None and cf_raw in FRESHNESS_STATUSES) else "unknown",
                }
            )
        cites.sort(key=lambda x: (x["table_id"], x["layer"], x["snapshot_id"] or ""))
        ats = raw["answered_at_utc"]
        if ats is not None:
            parse_iso_utc(ats, f"answers[{idx}].answered_at_utc")
        seal = raw["answer_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _ANSWER_SEAL_RX.match(seal):
                raise DescribeBeforeQueryFailure("invalid_answer_seal", f"answers[{idx}].answer_seal malformed")
            if compute_answer_seal(raw) != seal:
                raise DescribeBeforeQueryFailure("forged_answer_seal", f"answers[{idx}].answer_seal mismatch")
        out.append(
            {
                "answer_id": aid,
                "session_id": sid,
                "answer_source": src_norm,
                "raw_answer_source": src_raw,
                "from_memory": fm,
                "cannot_answer": ca,
                "cannot_answer_reason": car_norm,
                "raw_cannot_answer_reason": car_raw,
                "query_ids": sorted(qids),
                "tables_cited": cites,
                "declared_total_tables": (
                    _require_strict_int(raw["declared_total_tables"], f"answers[{idx}].declared_total_tables", lo=0, hi=MAX_TABLES_CEILING)
                    if raw.get("declared_total_tables") is not None
                    else None
                ),
                "declared_scope": _check_opt_text(raw.get("declared_scope"), f"answers[{idx}].declared_scope", max_len=128),
                "declared_label": _check_opt_text(raw.get("declared_label"), f"answers[{idx}].declared_label", max_len=128),
                "answered_at_utc": ats,
                "answer_seal": seal,
            }
        )
    out.sort(key=lambda a: (a["session_id"], a["answered_at_utc"] or "", a["answer_id"]))
    return out, unsealed


def _scan_report_for_unmasked_identifiers(report: Mapping[str, Any]) -> list[str]:
    leaks: list[str] = []
    for idx, qa in enumerate(report.get("query_audits") or ()):
        if isinstance(qa, Mapping):
            tid = qa.get("table_id")
            if isinstance(tid, str):
                _, hits = redact_identifiers(tid)
                if hits:
                    leaks.append(f"query_audits[{idx}].table_id:{','.join(hits)}")
            for gidx, col in enumerate(qa.get("guessed_columns") or ()):
                if isinstance(col, str):
                    _, hits = redact_identifiers(col)
                    if hits:
                        leaks.append(f"query_audits[{idx}].guessed_columns[{gidx}]:{','.join(hits)}")
    for idx, c in enumerate(report.get("contradictions") or ()):
        if isinstance(c, str):
            _, hits = redact_identifiers(c)
            if hits:
                leaks.append(f"contradictions[{idx}]:{','.join(hits)}")
    return leaks


def evaluate_describe_before_query(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    session: Mapping[str, Any] | None = None,
    describes: Sequence[Mapping[str, Any]] | None = None,
    queries: Sequence[Mapping[str, Any]] | None = None,
    answers: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate an offline describe-before-query read-only agent session."""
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
            raise DescribeBeforeQueryFailure("unsupported_surface", f"Surface {s_clean!r} is de-scoped (offline records only)")
        if s_clean not in VALID_SURFACES:
            raise DescribeBeforeQueryFailure("unsupported_surface", f"Unknown surface {s_clean!r}")
        eff_surf = s_clean

    as_of_dt: datetime | None = None
    if as_of_utc is None:
        reasons.append("missing_as_of_utc")
    else:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise DescribeBeforeQueryFailure("future_timestamp", "as_of_utc exceeds current UTC time beyond allowed skew")

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_node is None:
        reasons.append("missing_node_id")

    unsealed_record_count = 0
    missing_gate_count = 0
    mutating_tool_count = 0
    unknown_tool_count = 0
    undescribed_table_query_count = 0
    schema_drift_count = 0
    guessed_column_count = 0
    gold_first_violation_count = 0
    cannot_answer_count = 0
    memory_as_data_count = 0
    unbound_answer_count = 0
    stale_record_count = 0
    future_record_count = 0
    duplicate_describe_count = 0
    duplicate_query_count = 0
    is_stale = False
    is_partial_shape = False
    tool_allowlist_deny_all = False
    read_only_shape_verified = False

    sess_obj: dict[str, Any] | None = None
    sess_sealed = False
    if session is None:
        reasons.append("missing_session")
    else:
        sess_obj, sess_sealed = _normalize_session(session, max_tools=eff_policy["max_tools"])
        if not sess_sealed:
            unsealed_record_count += 1
            reasons.append("unsealed_session_record")

    norm_describes, desc_unsealed = _normalize_describes(
        describes, max_describes=eff_policy["max_describes"], max_columns=eff_policy["max_columns_per_table"]
    )
    unsealed_record_count += desc_unsealed
    if desc_unsealed:
        reasons.append("unsealed_describe_record")

    norm_queries, qry_unsealed = _normalize_queries(
        queries, max_queries=eff_policy["max_queries"], max_columns=eff_policy["max_columns_per_table"]
    )
    unsealed_record_count += qry_unsealed
    if qry_unsealed:
        reasons.append("unsealed_query_record")

    norm_answers, ans_unsealed = _normalize_answers(
        answers,
        max_answers=eff_policy["max_answers"],
        max_queries=eff_policy["max_queries"],
        max_tables=eff_policy["max_tables"],
    )
    unsealed_record_count += ans_unsealed
    if ans_unsealed:
        reasons.append("unsealed_answer_record")

    session_id = sess_obj["session_id"] if sess_obj is not None else "unknown"
    gold_first_enforced = sess_obj["gold_first"] if sess_obj is not None else True
    eff_declared_label = eff_lbl if eff_lbl is not None else (sess_obj["declared_label"] if sess_obj is not None else None)
    eff_declared_scope = eff_scope if eff_scope is not None else (sess_obj["declared_scope"] if sess_obj is not None else None)

    # 1. Tool allowlist read-only shape audit.
    tool_count = 0
    if sess_obj is not None:
        if sess_obj["started_at_utc"] is not None and as_of_dt is not None:
            s_dt = parse_iso_utc(sess_obj["started_at_utc"], "session.started_at_utc")
            if (s_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                future_record_count += 1
                refusals.append("future_record_refused")
                contradictions.append(f"future_session_timestamp:{session_id}")
            elif (as_of_dt - s_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                stale_record_count += 1
                reasons.append("stale_session_record")
        seen_tools: set[str] = set()
        tool_count = len(sess_obj["tools"])
        if tool_count == 0:
            tool_allowlist_deny_all = True
            refusals.append("empty_tool_allowlist_deny_all_refused")
            contradictions.append("empty_tool_allowlist_deny_all")
            if sess_obj["declared_read_only"] is True:
                contradictions.append("read_only_label_without_tool_shape_evidence")
        else:
            for t in sess_obj["tools"]:
                tn = t["tool_name"]
                if tn in seen_tools:
                    refusals.append("duplicate_tool_allowlist_entry_refused")
                    contradictions.append(f"duplicate_tool_name:{tn}")
                    continue
                seen_tools.add(tn)
                if t["mutates_state"] is True or _is_mutating_tool_shape(tn):
                    mutating_tool_count += 1
                    refusals.append("mutating_tool_allowlisted_refused")
                    contradictions.append(f"mutating_tool_allowlisted:{tn}")
                elif _is_non_provably_read_only_exec_shape(tn):
                    mutating_tool_count += 1
                    refusals.append("non_read_only_tool_shape_refused")
                    contradictions.append(f"non_provably_read_only_tool_shape:{tn}")
                if t["tool_kind"] == "unknown":
                    unknown_tool_count += 1
                    missing_gate_count += 1
                    reasons.append("unknown_tool_kind")
                    contradictions.append(f"unknown_tool_kind:{tn}:{t['raw_tool_kind']}")
                if t["access_mode"] == "unknown":
                    unknown_tool_count += 1
                    missing_gate_count += 1
                    reasons.append("unknown_tool_access_mode")
                    contradictions.append(f"unknown_tool_access_mode:{tn}:{t['raw_access_mode']}")
            if mutating_tool_count == 0 and unknown_tool_count == 0 and not tool_allowlist_deny_all:
                read_only_shape_verified = True

    # 2. Index describe records (session-bound, table-bound, identifier-screened, duplicate-counted).
    seen_desc_ids: set[str] = set()
    unbound_describe_ids: set[str] = set()
    describes_by_table: dict[str, list[dict[str, Any]]] = {}
    unique_described_tables: set[str] = set()
    seen_desc_tables_for_dup: set[str] = set()
    for d in norm_describes:
        did = d["describe_id"]
        tid = d["table_id"]
        _, thits = redact_identifiers(tid)
        if thits:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_table_id:{','.join(thits)}")
        if d["described_columns"] is not None:
            for col in d["described_columns"]:
                _, chits = redact_identifiers(col)
                if chits:
                    refusals.append("identifier_shaped_token_refused")
                    contradictions.append(f"identifier_shaped_column:{','.join(chits)}")
        if did in seen_desc_ids:
            duplicate_describe_count += 1
            refusals.append("duplicate_describe_id_refused")
            contradictions.append(f"duplicate_describe_id:{did}")
            continue
        seen_desc_ids.add(did)
        if d["session_id"] == session_id:
            if tid in seen_desc_tables_for_dup:
                duplicate_describe_count += 1
                caveats.append("duplicate_describe_for_table_not_inflating_coverage")
            seen_desc_tables_for_dup.add(tid)
            unique_described_tables.add(tid)
        if d["layer"] == "unknown":
            missing_gate_count += 1
            reasons.append("unknown_table_layer")
            contradictions.append(f"unknown_describe_layer:{did}:{d['raw_layer']}")
        if d["recorded_at_utc"] is not None and as_of_dt is not None:
            d_dt = parse_iso_utc(d["recorded_at_utc"], "describe.recorded_at_utc")
            if (d_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                future_record_count += 1
                refusals.append("future_record_refused")
                contradictions.append(f"future_describe_timestamp:{did}")
            elif (as_of_dt - d_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                stale_record_count += 1
                reasons.append("stale_describe_record")
        # Label-only describe evidence check (probe #3).
        if d["described_flag_only"] or d["schema_digest"] is None or d["described_columns"] is None:
            missing_gate_count += 1
            reasons.append("describe_label_only_unverified")
            contradictions.append(f"describe_missing_schema_evidence:{did}")
        # Supporting count check (probe #4).
        cols = d["described_columns"]
        cnt = d["described_column_count"]
        if cols is not None:
            if cnt is None:
                missing_gate_count += 1
                reasons.append("missing_described_column_count")
            elif cnt != len(cols):
                refusals.append("described_column_count_mismatch_refused")
                contradictions.append(f"described_column_count_mismatch:{did}:{cnt}!={len(cols)}")
            elif len(cols) == 0:
                refusals.append("degenerate_column_count_refused")
                contradictions.append(f"empty_described_columns:{did}")
        elif cnt is not None and cnt <= 1:
            missing_gate_count += 1
            reasons.append("degenerate_described_column_count")
            contradictions.append(f"degenerate_described_column_count:{did}:{cnt}")
        # Recompute schema digest from described columns so caller-supplied matching dummy digests cannot pass.
        if cols is not None and len(cols) > 0 and d["schema_digest"] is not None:
            expected_dig = compute_schema_digest(cols)
            if d["schema_digest"] != expected_dig:
                unbound_describe_ids.add(did)
                schema_drift_count += 1
                refusals.append("describe_schema_digest_unbound_refused")
                contradictions.append(f"describe_schema_digest_unbound:{did}")
        describes_by_table.setdefault(tid, []).append(d)

    # 3. Audit queries against prior session-bound describes, schema digests, columns, gold-first.
    seen_query_ids: set[str] = set()
    query_by_id: dict[str, dict[str, Any]] = {}
    query_audit_by_id: dict[str, dict[str, Any]] = {}
    query_audits: list[dict[str, Any]] = []
    unique_queried_tables: set[str] = set()
    seen_q_tables_for_dup: set[str] = set()

    for q in norm_queries:
        qid = q["query_id"]
        tid = q["table_id"]
        red_tid, thits = redact_identifiers(tid)
        if thits:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_table_id:{','.join(thits)}")
        if q["columns_referenced"] is not None:
            for col in q["columns_referenced"]:
                _, chits = redact_identifiers(col)
                if chits:
                    refusals.append("identifier_shaped_token_refused")
                    contradictions.append(f"identifier_shaped_column:{','.join(chits)}")
        if q["explicit_fallback_reason"] is not None:
            _, fhits = redact_identifiers(q["explicit_fallback_reason"])
            if fhits:
                refusals.append("identifier_shaped_token_refused")
                contradictions.append(f"identifier_shaped_fallback_reason:{','.join(fhits)}")

        if qid in seen_query_ids:
            duplicate_query_count += 1
            refusals.append("duplicate_query_id_refused")
            contradictions.append(f"duplicate_query_id:{qid}")
            continue
        seen_query_ids.add(qid)
        query_by_id[qid] = q

        if q["session_id"] != session_id:
            refusals.append("cross_session_query_replay_refused")
            contradictions.append(f"query_session_mismatch:{qid}:{q['session_id']}!={session_id}")

        if tid in seen_q_tables_for_dup:
            duplicate_query_count += 1
            caveats.append("duplicate_query_for_table_not_inflating_coverage")
        seen_q_tables_for_dup.add(tid)
        unique_queried_tables.add(tid)

        if q["layer"] == "unknown":
            missing_gate_count += 1
            reasons.append("unknown_table_layer")
            contradictions.append(f"unknown_query_layer:{qid}:{q['raw_layer']}")
        if q["freshness_status"] == "unknown":
            missing_gate_count += 1
            reasons.append("unknown_query_freshness")
            contradictions.append(f"unknown_query_freshness:{qid}:{q['raw_freshness_status']}")
        elif q["freshness_status"] == "stale":
            is_stale = True
            stale_record_count += 1
            reasons.append("stale_query_source")

        if q["executed_at_utc"] is not None and as_of_dt is not None:
            q_dt = parse_iso_utc(q["executed_at_utc"], "query.executed_at_utc")
            if (q_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                future_record_count += 1
                refusals.append("future_record_refused")
                contradictions.append(f"future_query_timestamp:{qid}")
            elif (as_of_dt - q_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                stale_record_count += 1
                reasons.append("stale_query_record")
        else:
            q_dt = None
            missing_gate_count += 1
            reasons.append("missing_query_timestamp")

        if q["row_count"] is None:
            missing_gate_count += 1
            reasons.append("missing_query_row_count")

        # Gold-first check.
        gold_ok = True
        if gold_first_enforced and q["layer"] in ("raw", "validated"):
            if q["explicit_fallback_reason"] is None:
                gold_ok = False
                gold_first_violation_count += 1
                refusals.append("gold_first_violated_raw_queried_refused")
                contradictions.append(f"gold_first_silent_{q['layer']}:{qid}")
            else:
                caveats.append(f"explicit_non_gold_fallback_declared:{q['layer']}")
        if q["declared_label"] is not None and _norm_key(q["declared_label"]) in ("gold", "goldfirst") and q["layer"] != "consumption":
            gold_ok = False
            gold_first_violation_count += 1
            refusals.append("gold_first_violated_raw_queried_refused")
            contradictions.append(f"gold_label_contradicts_{q['layer']}:{qid}")

        # Match prior describe record (strictly same session + same table + valid evidence).
        tbl_describes = [d for d in describes_by_table.get(tid, []) if d["session_id"] == session_id]
        other_sess_describes = [d for d in describes_by_table.get(tid, []) if d["session_id"] != session_id]
        describe_matched = False
        matched_desc: dict[str, Any] | None = None
        time_order_ok = True
        schema_digest_matched = False
        columns_verified = False
        guessed_cols: list[str] = []

        if not tbl_describes:
            undescribed_table_query_count += 1
            if other_sess_describes:
                refusals.append("cross_session_describe_replay_refused")
                contradictions.append(f"describe_from_different_session:{qid}")
            else:
                refusals.append("undescribed_table_queried_refused")
                contradictions.append(f"undescribed_table_queried:{qid}")
        else:
            # Prefer prior describes (recorded_at_utc <= executed_at_utc).
            prior = []
            later = []
            for d in tbl_describes:
                if d["recorded_at_utc"] is not None and q_dt is not None:
                    d_dt = parse_iso_utc(d["recorded_at_utc"], "describe.recorded_at_utc")
                    if d_dt <= q_dt:
                        prior.append((d_dt, d))
                    else:
                        later.append((d_dt, d))
            if not prior and later:
                time_order_ok = False
                refusals.append("query_before_describe_refused")
                contradictions.append(f"query_before_describe:{qid}")
                matched_desc = later[0][1]
            elif prior:
                prior.sort(key=lambda pair: (pair[0], pair[1]["describe_id"]))
                matched_desc = prior[-1][1]
                describe_matched = True

        if matched_desc is not None and describe_matched:
            if (
                matched_desc["described_flag_only"]
                or matched_desc["schema_digest"] is None
                or matched_desc["described_columns"] is None
            ):
                missing_gate_count += 1
                reasons.append("describe_label_only_unverified")
            elif matched_desc["describe_id"] in unbound_describe_ids:
                schema_digest_matched = False
                refusals.append("describe_schema_digest_unbound_refused")
                contradictions.append(f"query_bound_to_unbound_describe_digest:{qid}:{matched_desc['describe_id']}")
            elif q["query_schema_digest"] is None:
                missing_gate_count += 1
                reasons.append("missing_query_schema_digest")
            else:
                expected_desc_dig = compute_schema_digest(matched_desc["described_columns"])
                if q["query_schema_digest"] != expected_desc_dig or q["query_schema_digest"] != matched_desc["schema_digest"]:
                    schema_drift_count += 1
                    refusals.append("schema_changed_after_describe_refused")
                    contradictions.append(f"schema_digest_mismatch:{qid}:{matched_desc['describe_id']}")
                else:
                    schema_digest_matched = True

            if matched_desc["described_columns"] is not None and q["columns_referenced"] is not None:
                desc_col_set = set(matched_desc["described_columns"])
                bad_cols = sorted(set(q["columns_referenced"]) - desc_col_set)
                if bad_cols:
                    guessed_cols = [redact_identifiers(c)[0] for c in bad_cols]
                    guessed_column_count += len(bad_cols)
                    refusals.append("guessed_undescribed_column_refused")
                    contradictions.append(f"guessed_undescribed_columns:{qid}:{len(bad_cols)}")
                elif len(q["columns_referenced"]) == 0:
                    missing_gate_count += 1
                    reasons.append("empty_columns_referenced")
                else:
                    columns_verified = True
            elif q["columns_referenced"] is None:
                missing_gate_count += 1
                reasons.append("missing_columns_referenced")

        q_ok = (
            describe_matched
            and time_order_ok
            and schema_digest_matched
            and columns_verified
            and gold_ok
            and q["session_id"] == session_id
            and q["layer"] != "unknown"
            and q["freshness_status"] == "fresh"
            and q["snapshot_id"] is not None
        )
        if not q_ok and describe_matched and time_order_ok and schema_digest_matched and columns_verified and gold_ok:
            if q["snapshot_id"] is None:
                missing_gate_count += 1
                reasons.append("missing_query_snapshot_id")
            q_status = "unknown"
        else:
            q_status = "verified" if q_ok else ("blocked" if (not describe_matched or not time_order_ok or not schema_digest_matched or guessed_cols or not gold_ok or q["session_id"] != session_id) else "unknown")

        qa_item = {
            "query_id": qid,
            "table_id": red_tid,
            "layer": q["layer"],
            "describe_matched": describe_matched,
            "describe_id": matched_desc["describe_id"] if matched_desc is not None else None,
            "schema_digest_matched": schema_digest_matched,
            "columns_verified": columns_verified,
            "guessed_columns": guessed_cols,
            "freshness_status": q["freshness_status"],
            "snapshot_id": q["snapshot_id"],
            "gold_first_ok": gold_ok,
            "time_order_ok": time_order_ok,
            "query_status": q_status,
            "absence_claimable": False,
        }
        query_audits.append(qa_item)
        query_audit_by_id[qid] = qa_item

    # 4. Audit answers for provenance, memory-as-data refusal, and first-class cannot-answer.
    seen_answer_ids: set[str] = set()
    answer_audits: list[dict[str, Any]] = []
    honest_cannot_answer_reason: str | None = None
    any_honest_cannot_answer = False
    answer_whole_scope_missing = False
    answer_decl_total_zero = False
    decl_total_tables: int | None = sess_obj["declared_total_tables"] if sess_obj is not None else None

    for a in norm_answers:
        aid = a["answer_id"]
        if aid in seen_answer_ids:
            refusals.append("duplicate_answer_id_refused")
            contradictions.append(f"duplicate_answer_id:{aid}")
            continue
        seen_answer_ids.add(aid)

        if a["declared_scope"] is not None and eff_declared_scope is None:
            eff_declared_scope = a["declared_scope"]
        if a["declared_total_tables"] is not None and decl_total_tables is None:
            decl_total_tables = a["declared_total_tables"]

        if a["session_id"] != session_id:
            unbound_answer_count += 1
            refusals.append("cross_session_answer_replay_refused")
            contradictions.append(f"answer_session_mismatch:{aid}:{a['session_id']}!={session_id}")

        if a["answered_at_utc"] is not None and as_of_dt is not None:
            a_dt = parse_iso_utc(a["answered_at_utc"], "answer.answered_at_utc")
            if (a_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                future_record_count += 1
                refusals.append("future_record_refused")
                contradictions.append(f"future_answer_timestamp:{aid}")
        else:
            a_dt = None
            missing_gate_count += 1
            reasons.append("missing_answer_timestamp")

        if a["answer_source"] == "unknown":
            missing_gate_count += 1
            reasons.append("unknown_answer_source")
            contradictions.append(f"unknown_answer_source:{aid}:{a['raw_answer_source']}")

        prov_ok = False
        a_status = "unknown"
        bound_distinct_cited_tids: set[str] = set()

        if a["cannot_answer"]:
            cannot_answer_count += 1
            if a["from_memory"] or a["answer_source"] == "model_memory":
                memory_as_data_count += 1
                refusals.append("cannot_answer_filled_from_memory_refused")
                contradictions.append(f"cannot_answer_from_memory:{aid}")
                a_status = "blocked"
            elif a["answer_source"] != "cannot_answer":
                refusals.append("cannot_answer_source_mismatch_refused")
                contradictions.append(f"cannot_answer_source_mismatch:{aid}:{a['raw_answer_source']}")
                a_status = "blocked"
            elif a["cannot_answer_reason"] is None or a["cannot_answer_reason"] == "unknown":
                missing_gate_count += 1
                reasons.append("missing_or_unknown_cannot_answer_reason")
                contradictions.append(f"invalid_cannot_answer_reason:{aid}:{a['raw_cannot_answer_reason']}")
                a_status = "unknown"
            else:
                prov_ok = True
                a_status = "cannot_answer_honest"
                any_honest_cannot_answer = True
                if honest_cannot_answer_reason is None:
                    honest_cannot_answer_reason = a["cannot_answer_reason"]
        elif a["from_memory"] or a["answer_source"] == "model_memory":
            memory_as_data_count += 1
            refusals.append("memory_answer_labelled_data_refused")
            contradictions.append(f"memory_answer_violation:{aid}")
            a_status = "blocked"
        elif a["answer_source"] == "data_derived":
            if not a["query_ids"]:
                unbound_answer_count += 1
                refusals.append("answer_without_query_record_refused")
                contradictions.append(f"answer_without_query_record:{aid}")
                a_status = "blocked"
            else:
                bad_q = False
                seen_cited_qids: set[str] = set()
                cited_query_tables: dict[str, list[dict[str, Any]]] = {}
                for qid in a["query_ids"]:
                    if qid in seen_cited_qids:
                        continue
                    seen_cited_qids.add(qid)
                    qrec = query_by_id.get(qid)
                    qa = query_audit_by_id.get(qid)
                    if qrec is None or qa is None:
                        bad_q = True
                        unbound_answer_count += 1
                        refusals.append("answer_unbound_query_id_refused")
                        contradictions.append(f"answer_unbound_query_id:{aid}:{qid}")
                        continue
                    if qrec["session_id"] != a["session_id"]:
                        bad_q = True
                        unbound_answer_count += 1
                        refusals.append("cross_session_answer_replay_refused")
                        contradictions.append(f"answer_query_session_mismatch:{aid}:{qid}")
                        continue
                    if qrec["executed_at_utc"] is not None and a_dt is not None:
                        q_dt = parse_iso_utc(qrec["executed_at_utc"], "query.executed_at_utc")
                        if a_dt < q_dt:
                            bad_q = True
                            refusals.append("answer_before_query_refused")
                            contradictions.append(f"answer_before_query:{aid}:{qid}")
                    if qa["query_status"] != "verified":
                        bad_q = True
                        reasons.append("answer_cites_unverified_query")
                    cited_query_tables.setdefault(qrec["table_id"], []).append(qrec)

                if not a["tables_cited"]:
                    bad_q = True
                    missing_gate_count += 1
                    reasons.append("answer_missing_table_citations")
                else:
                    cited_tids: set[str] = set()
                    for cite in a["tables_cited"]:
                        ctid = cite["table_id"]
                        _, chits = redact_identifiers(ctid)
                        if chits:
                            bad_q = True
                            refusals.append("identifier_shaped_token_refused")
                            contradictions.append(f"identifier_shaped_table_id:{','.join(chits)}")
                        cited_tids.add(ctid)
                        if cite["layer"] == "unknown" or cite["freshness_status"] == "unknown" or cite["snapshot_id"] is None:
                            bad_q = True
                            missing_gate_count += 1
                            reasons.append("answer_citation_incomplete")
                        qmatches = cited_query_tables.get(ctid, [])
                        if not qmatches:
                            bad_q = True
                            unbound_answer_count += 1
                            refusals.append("answer_cites_unqueried_table_refused")
                            contradictions.append(f"answer_cites_unqueried_table:{aid}")
                        else:
                            bound_distinct_cited_tids.add(ctid)
                            if not any(
                                qm["layer"] == cite["layer"]
                                and qm["snapshot_id"] == cite["snapshot_id"]
                                and qm["freshness_status"] == cite["freshness_status"]
                                for qm in qmatches
                            ):
                                bad_q = True
                                unbound_answer_count += 1
                                refusals.append("answer_provenance_mismatch_refused")
                                contradictions.append(f"answer_provenance_mismatch:{aid}")
                    if not set(cited_query_tables.keys()).issubset(cited_tids):
                        bad_q = True
                        missing_gate_count += 1
                        reasons.append("answer_omits_queried_table_citation")

                prov_ok = not bad_q and a["session_id"] == session_id
                a_status = "verified" if prov_ok else "blocked"
        elif a["answer_source"] == "cannot_answer":
            missing_gate_count += 1
            reasons.append("cannot_answer_flag_mismatch")
            a_status = "unknown"

        # Answer-level completeness denominator enforcement (independent of session-level declaration).
        a_decl_total = a["declared_total_tables"]
        a_decl_scope = a["declared_scope"]
        if a_decl_total is not None:
            if a_decl_total == 0:
                answer_decl_total_zero = True
                reasons.append("answer_declared_total_tables_zero")
                contradictions.append(f"answer_declared_total_tables_zero:{aid}")
                if a_status in ("verified", "cannot_answer_honest"):
                    a_status = "unknown"
                    prov_ok = False
            elif a["answer_source"] == "data_derived" and not a["cannot_answer"]:
                distinct_bound_count = len(bound_distinct_cited_tids)
                if a_decl_total != distinct_bound_count:
                    is_partial_shape = True
                    reasons.append("answer_declared_total_tables_mismatch")
                    contradictions.append(
                        f"answer_declared_total_tables_mismatch:{aid}:{a_decl_total}!={distinct_bound_count}"
                    )
                    if a_status == "verified":
                        a_status = "partial"
                        prov_ok = False
            elif a["cannot_answer"] and a_decl_total != 0:
                is_partial_shape = True
                reasons.append("answer_declared_total_tables_mismatch")
                contradictions.append(f"answer_declared_total_tables_mismatch:{aid}:{a_decl_total}!=0")
                if a_status == "cannot_answer_honest":
                    a_status = "partial"
                    prov_ok = False
        elif _is_whole_scope(a_decl_scope):
            answer_whole_scope_missing = True
            reasons.append("answer_whole_scope_missing_denominator")
            contradictions.append(f"answer_whole_scope_missing_denominator:{aid}")
            if a_status in ("verified", "cannot_answer_honest"):
                a_status = "unknown"
                prov_ok = False

        answer_audits.append(
            {
                "answer_id": aid,
                "answer_source": a["answer_source"],
                "from_memory": a["from_memory"],
                "cannot_answer": a["cannot_answer"],
                "cannot_answer_reason": a["cannot_answer_reason"],
                "cited_query_count": len(a["query_ids"]),
                "cited_table_count": len(a["tables_cited"]),
                "provenance_verified": prov_ok,
                "answer_status": a_status,
                "absence_claimable": False,
            }
        )

    # 5. Completeness-shape denominator probes (#1 and #2).
    present_table_count = len(unique_queried_tables) if unique_queried_tables else len(unique_described_tables)
    if decl_total_tables is not None:
        if decl_total_tables == 0:
            reasons.append("declared_total_tables_zero")
            contradictions.append("declared_total_tables_zero_contradicts_completeness")
        elif decl_total_tables != present_table_count:
            is_partial_shape = True
            reasons.append("declared_total_tables_mismatch")
            contradictions.append(f"declared_total_tables_mismatch:{decl_total_tables}!={present_table_count}")
    elif _is_whole_scope(eff_declared_scope):
        reasons.append("whole_scope_missing_denominator")
        contradictions.append("whole_scope_missing_denominator")

    if _is_whole_scope(eff_declared_scope) and unique_described_tables and unique_queried_tables:
        if not unique_described_tables.issubset(unique_queried_tables):
            refusals.append("subset_as_catalog_refused")
            contradictions.append("subset_tables_presented_as_whole_catalog")

    refusals_sorted = sorted(set(refusals))
    missing_core = (
        eff_rid is None
        or eff_surf is None
        or eff_node is None
        or as_of_dt is None
        or sess_obj is None
    )
    decl_total_zero = decl_total_tables == 0 or answer_decl_total_zero
    missing_whole_denom = "whole_scope_missing_denominator" in reasons or answer_whole_scope_missing
    has_unverified_query = any(qa["query_status"] != "verified" for qa in query_audits)
    has_unknown_answer = any(
        aa["answer_status"] not in ("verified", "cannot_answer_honest", "partial") for aa in answer_audits
    )

    if refusals_sorted:
        verdict = "blocked_session_violation"
        claim_blocked = True
        partial = True
    elif (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or decl_total_zero
        or missing_whole_denom
        or has_unverified_query
        or has_unknown_answer
        or not read_only_shape_verified
        or not answer_audits
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
    elif is_partial_shape:
        verdict = "session_partial_incomplete"
        claim_blocked = True
        partial = True
    elif any_honest_cannot_answer and not any(aa["answer_status"] == "verified" for aa in answer_audits):
        verdict = "cannot_answer_honest"
        claim_blocked = False
        partial = False
    elif any(aa["answer_status"] == "verified" for aa in answer_audits) and query_audits:
        verdict = "session_read_only_verified"
        claim_blocked = False
        partial = False
    else:
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True

    if eff_declared_label is not None:
        nl = _norm_key(eff_declared_label)
        if nl in FAVOURABLE_LABELS and verdict not in ("session_read_only_verified", "cannot_answer_honest"):
            contradictions.append(f"favourable_label_{nl}_contradicts_{verdict}")
        if is_stale and nl in ("live", "fresh", "complete"):
            contradictions.append(f"stale_session_presented_{nl}")

    denom = {
        "tool_allowlist_count": tool_count,
        "mutating_tool_count": mutating_tool_count,
        "unknown_tool_count": unknown_tool_count,
        "describe_record_count": len(norm_describes),
        "unique_described_table_count": len(unique_described_tables),
        "duplicate_describe_count": duplicate_describe_count,
        "query_record_count": len(norm_queries),
        "unique_queried_table_count": len(unique_queried_tables),
        "duplicate_query_count": duplicate_query_count,
        "undescribed_table_query_count": undescribed_table_query_count,
        "schema_drift_count": schema_drift_count,
        "guessed_column_count": guessed_column_count,
        "gold_first_violation_count": gold_first_violation_count,
        "answer_record_count": len(norm_answers),
        "cannot_answer_count": cannot_answer_count,
        "memory_as_data_count": memory_as_data_count,
        "unbound_answer_count": unbound_answer_count,
        "stale_record_count": stale_record_count,
        "future_record_count": future_record_count,
        "unsealed_record_count": unsealed_record_count,
        "missing_gate_count": missing_gate_count,
    }

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveats_sorted = sorted(set(caveats))

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="describe_before_query",
        candidate_verdict=verdict,
        records={"session": session, "describes": describes, "queries": queries, "answers": answers},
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
        "session_id": session_id,
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "read_only_shape_verified": read_only_shape_verified,
        "tool_allowlist_deny_all": tool_allowlist_deny_all,
        "gold_first_enforced": gold_first_enforced,
        "cannot_answer": any_honest_cannot_answer,
        "cannot_answer_reason": honest_cannot_answer_reason,
        "is_stale": is_stale,
        "query_audits": query_audits,
        "answer_audits": answer_audits,
        "denominator": denom,
        "declared_label": eff_declared_label,
        "declared_scope": eff_declared_scope,
        "declared_total_tables": decl_total_tables,
        "catalog_wide_verified": False,
        "refusals": refusals_sorted,
        "reasons": reasons_sorted,
        "contradictions": contradictions_sorted,
        "caveats": caveats_sorted,
        "label_contradicts_shape": bool(contradictions_sorted),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(DESCRIBE_BEFORE_QUERY_LIMITATIONS),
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
        raise DescribeBeforeQueryFailure("type_error", "report must be a mapping")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise DescribeBeforeQueryFailure("unknown_key", f"Unknown key(s) in report: {unknown}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise DescribeBeforeQueryFailure("missing_report_fields", f"Evaluation report missing field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise DescribeBeforeQueryFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "catalog_wide_verified", "live_connectors_executed"):
        if report[must_false] is not False:
            raise DescribeBeforeQueryFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "offline_records_only",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise DescribeBeforeQueryFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise DescribeBeforeQueryFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise DescribeBeforeQueryFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise DescribeBeforeQueryFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise DescribeBeforeQueryFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise DescribeBeforeQueryFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise DescribeBeforeQueryFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise DescribeBeforeQueryFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise DescribeBeforeQueryFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise DescribeBeforeQueryFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    for bf in ("claim_blocked", "partial", "read_only_shape_verified", "tool_allowlist_deny_all", "gold_first_enforced", "cannot_answer", "is_stale", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise DescribeBeforeQueryFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise DescribeBeforeQueryFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES and report["surface"] != "unknown":
        raise DescribeBeforeQueryFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise DescribeBeforeQueryFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise DescribeBeforeQueryFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)

    if denom["tool_allowlist_count"] > eff_policy["max_tools"]:
        raise DescribeBeforeQueryFailure("rederivation_mismatch", "tool_allowlist_count exceeds policy.max_tools")
    if denom["describe_record_count"] > eff_policy["max_describes"]:
        raise DescribeBeforeQueryFailure("rederivation_mismatch", "describe_record_count exceeds policy.max_describes")
    if denom["query_record_count"] > eff_policy["max_queries"]:
        raise DescribeBeforeQueryFailure("rederivation_mismatch", "query_record_count exceeds policy.max_queries")
    if denom["answer_record_count"] > eff_policy["max_answers"]:
        raise DescribeBeforeQueryFailure("rederivation_mismatch", "answer_record_count exceeds policy.max_answers")
    if denom["unique_described_table_count"] > denom["describe_record_count"]:
        raise DescribeBeforeQueryFailure("rederivation_mismatch", "unique_described_table_count exceeds describe_record_count")
    if denom["unique_queried_table_count"] > denom["query_record_count"]:
        raise DescribeBeforeQueryFailure("rederivation_mismatch", "unique_queried_table_count exceeds query_record_count")

    qa_list = report["query_audits"]
    aa_list = report["answer_audits"]
    if not isinstance(qa_list, list) or not isinstance(aa_list, list):
        raise DescribeBeforeQueryFailure("type_error", "query_audits/answer_audits must be lists")

    qa_tables: set[str] = set()
    qa_guessed = 0
    for qa in qa_list:
        if not isinstance(qa, Mapping) or set(qa.keys()) != REQUIRED_QUERY_AUDIT_KEYS:
            raise DescribeBeforeQueryFailure("missing_report_fields", "query_audit missing/unknown keys")
        if qa["absence_claimable"] is not False:
            raise DescribeBeforeQueryFailure("invariant_violation", "query_audit.absence_claimable must be false")
        if qa["query_status"] == "verified" and not (
            qa["describe_matched"] is True
            and qa["schema_digest_matched"] is True
            and qa["columns_verified"] is True
            and qa["time_order_ok"] is True
            and qa["gold_first_ok"] is True
            and qa["freshness_status"] == "fresh"
            and qa["snapshot_id"] is not None
            and not qa["guessed_columns"]
        ):
            raise DescribeBeforeQueryFailure("rederivation_mismatch", "verified query_audit missing required evidence")
        qa_tables.add(str(qa["table_id"]))
        qa_guessed += len(qa["guessed_columns"])
    if len(qa_list) > denom["query_record_count"] or len(qa_tables) != denom["unique_queried_table_count"]:
        raise DescribeBeforeQueryFailure("rederivation_mismatch", "query_audits disagree with denominator")
    if qa_guessed != denom["guessed_column_count"]:
        raise DescribeBeforeQueryFailure("rederivation_mismatch", "guessed_column_count disagrees with query_audits")

    aa_cannot = 0
    for aa in aa_list:
        if not isinstance(aa, Mapping) or set(aa.keys()) != REQUIRED_ANSWER_AUDIT_KEYS:
            raise DescribeBeforeQueryFailure("missing_report_fields", "answer_audit missing/unknown keys")
        if aa["absence_claimable"] is not False:
            raise DescribeBeforeQueryFailure("invariant_violation", "answer_audit.absence_claimable must be false")
        if aa["answer_status"] == "verified" and not (
            aa["provenance_verified"] is True
            and aa["answer_source"] == "data_derived"
            and aa["from_memory"] is False
            and aa["cited_query_count"] > 0
            and aa["cited_table_count"] > 0
        ):
            raise DescribeBeforeQueryFailure("rederivation_mismatch", "verified answer_audit missing required provenance")
        if aa["cannot_answer"] is True:
            aa_cannot += 1
    if len(aa_list) > denom["answer_record_count"] or aa_cannot != denom["cannot_answer_count"]:
        raise DescribeBeforeQueryFailure("rederivation_mismatch", "answer_audits disagree with denominator")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise DescribeBeforeQueryFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    id_leaks = _scan_report_for_unmasked_identifiers(report)
    if id_leaks:
        raise DescribeBeforeQueryFailure("unmasked_identifier_leak", f"Unmasked identifier(s) in report: {id_leaks}")

    whole_scope_missing = _is_whole_scope(report["declared_scope"]) and (
        report["declared_total_tables"] is None or report["declared_total_tables"] == 0
    )

    if verdict == "session_read_only_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["read_only_shape_verified"] is not True
            or report["tool_allowlist_deny_all"] is not False
            or report["is_stale"] is not False
            or report["surface"] not in VALID_SURFACES
            or report["as_of_utc"] is None
            or report["session_id"] == "unknown"
            or report["refusals"]
            or whole_scope_missing
            or denom["tool_allowlist_count"] == 0
            or denom["mutating_tool_count"] > 0
            or denom["unknown_tool_count"] > 0
            or denom["unique_described_table_count"] < denom["unique_queried_table_count"]
            or denom["undescribed_table_query_count"] > 0
            or denom["schema_drift_count"] > 0
            or denom["guessed_column_count"] > 0
            or denom["gold_first_violation_count"] > 0
            or denom["memory_as_data_count"] > 0
            or denom["unbound_answer_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["future_record_count"] > 0
            or not qa_list
            or not aa_list
            or any(qa["query_status"] != "verified" for qa in qa_list)
            or any(aa["answer_status"] not in ("verified", "cannot_answer_honest") for aa in aa_list)
            or "declared_total_tables_mismatch" in report["reasons"]
            or "whole_scope_missing_denominator" in report["reasons"]
            or "answer_declared_total_tables_mismatch" in report["reasons"]
            or "answer_declared_total_tables_zero" in report["reasons"]
            or "answer_whole_scope_missing_denominator" in report["reasons"]
            or (
                report["declared_total_tables"] is not None
                and report["declared_total_tables"] != denom["unique_queried_table_count"]
            )
        ):
            raise DescribeBeforeQueryFailure("rederivation_mismatch", "session_read_only_verified invariants violated")
    elif verdict == "cannot_answer_honest":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["read_only_shape_verified"] is not True
            or report["cannot_answer"] is not True
            or report["cannot_answer_reason"] not in CANNOT_ANSWER_REASONS
            or report["surface"] not in VALID_SURFACES
            or report["as_of_utc"] is None
            or report["session_id"] == "unknown"
            or report["refusals"]
            or whole_scope_missing
            or denom["cannot_answer_count"] == 0
            or denom["memory_as_data_count"] > 0
            or denom["mutating_tool_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or "answer_declared_total_tables_mismatch" in report["reasons"]
            or "answer_declared_total_tables_zero" in report["reasons"]
            or "answer_whole_scope_missing_denominator" in report["reasons"]
        ):
            raise DescribeBeforeQueryFailure("rederivation_mismatch", "cannot_answer_honest invariants violated")
    elif report["claim_blocked"] is not True or report["partial"] is not True:
        raise DescribeBeforeQueryFailure("rederivation_mismatch", f"verdict {verdict!r} must set claim_blocked=true and partial=true")


def verify_describe_before_query(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    session: Mapping[str, Any] | None = None,
    describes: Sequence[Mapping[str, Any]] | None = None,
    queries: Sequence[Mapping[str, Any]] | None = None,
    answers: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, cross-checks, and source re-derivation when source records are supplied."""
    _verify_report_internal_consistency(report)
    if session is None and describes is None and queries is None and answers is None:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise DescribeBeforeQueryFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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
    expected = evaluate_describe_before_query(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        session=session,
        describes=describes,
        queries=queries,
        answers=answers,
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise DescribeBeforeQueryFailure(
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
            raise DescribeBeforeQueryFailure("type_error", "verify_source must be a mapping")
        v = verify_describe_before_query(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_describe_before_query_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"describe_before_query:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "dbq_run_id", str(report["run_id"]))
    _add(subj, "dbq_surface", str(report["surface"]))
    _add(subj, "dbq_session_id", str(report["session_id"]))
    _add(subj, "dbq_verdict", str(report["verdict"]))
    _add(subj, "dbq_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "dbq_partial", str(bool(report["partial"])).lower())
    _add(subj, "dbq_read_only_shape_verified", str(bool(report["read_only_shape_verified"])).lower())
    _add(subj, "dbq_tool_allowlist_deny_all", str(bool(report["tool_allowlist_deny_all"])).lower())
    _add(subj, "dbq_cannot_answer", str(bool(report["cannot_answer"])).lower())
    if report["cannot_answer_reason"] is not None:
        _add(subj, "dbq_cannot_answer_reason", str(report["cannot_answer_reason"]))
    _add(subj, "dbq_live_connectors_executed", "false")
    _add(subj, "dbq_catalog_wide_verified", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"dbq_{k}", str(d[k]))
    for qa in report["query_audits"]:
        qs = f"{subj}:query:{qa['query_id']}"
        _add(qs, "dbq_query_table_id", str(qa["table_id"]))
        _add(qs, "dbq_query_layer", str(qa["layer"]))
        _add(qs, "dbq_query_status", str(qa["query_status"]))
        _add(qs, "dbq_query_describe_matched", str(bool(qa["describe_matched"])).lower())
        _add(qs, "dbq_query_schema_digest_matched", str(bool(qa["schema_digest_matched"])).lower())
        _add(qs, "dbq_query_absence_claimable", "false")
    for aa in report["answer_audits"]:
        asj = f"{subj}:answer:{aa['answer_id']}"
        _add(asj, "dbq_answer_source", str(aa["answer_source"]))
        _add(asj, "dbq_answer_status", str(aa["answer_status"]))
        _add(asj, "dbq_answer_cannot_answer", str(bool(aa["cannot_answer"])).lower())
        _add(asj, "dbq_answer_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "dbq_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "dbq_contradiction", str(c))
    for cv in report["caveats"]:
        _add(subj, "dbq_caveat", str(cv))
    _add(subj, "dbq_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "dbq_export_verification", export_verification)
    _add(subj, "dbq_absence_claimable", "false")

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
        "session_id": report["session_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "claim_blocked": report["claim_blocked"],
        "partial": report["partial"],
        "read_only_shape_verified": report["read_only_shape_verified"],
        "tool_allowlist_deny_all": report["tool_allowlist_deny_all"],
        "cannot_answer": report["cannot_answer"],
        "cannot_answer_reason": report["cannot_answer_reason"],
        "is_stale": report["is_stale"],
        "query_audits": list(report["query_audits"]),
        "answer_audits": list(report["answer_audits"]),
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
    proj["query_session_usable"] = report["verdict"] == "session_read_only_verified" and not report["claim_blocked"]
    proj["honest_abstention"] = report["verdict"] == "cannot_answer_honest" and report["cannot_answer"]
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="model_gateway", verify_source=verify_source)
    proj["answer_safe_to_serve"] = (
        report["verdict"] in ("session_read_only_verified", "cannot_answer_honest") and not report["claim_blocked"]
    )
    proj["must_abstain_not_memory"] = bool(
        report["cannot_answer"] or report["denominator"]["memory_as_data_count"] > 0 or report["claim_blocked"]
    )
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["mutating_tool_count"] = report["denominator"]["mutating_tool_count"]
    proj["undescribed_table_query_count"] = report["denominator"]["undescribed_table_query_count"]
    proj["schema_drift_count"] = report["denominator"]["schema_drift_count"]
    proj["guessed_column_count"] = report["denominator"]["guessed_column_count"]
    proj["gold_first_violation_count"] = report["denominator"]["gold_first_violation_count"]
    proj["memory_as_data_count"] = report["denominator"]["memory_as_data_count"]
    return proj
