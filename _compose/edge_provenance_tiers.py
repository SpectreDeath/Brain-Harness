"""Pure-stdlib edge provenance tiers and ambiguous review queue auditor (Skills2 #2).

Original pure-stdlib implementation inspired by the *concept* of separating
deterministic AST/parse edges from semantic/inferred passes, classifying every
edge as ``extracted`` / ``inferred`` / ``ambiguous`` (or ``unknown``), placing
ambiguous edges in a human-review queue excluded from support, keeping
why/rationale comments as linked nodes rather than merged fields, and deriving
god-node and surprising-connection reports (``skills2-mining-2026-12-27.md`` #2;
no code or text copied, no external product adopted, no tree-sitter/NetworkX/
Neo4j dependencies, no whole-codebase-to-LLM pass, no cloud graph; manifests
parsed strictly as inert JSON data and never executed):

- **Tier derived from extraction method shape** (label alone never upgrades):
  - ``extracted``: deterministic parse method + ``parser_kind="deterministic_parser"``
    + valid ``source_span`` + non-degenerate ``sha256:`` ``evidence_digest``
    + ``candidate_count == 1`` (or omitted) + confidence >= extracted floor.
  - ``inferred``: semantic/heuristic method + non-degenerate ``evidence_digest``
    + confidence >= inferred floor + single candidate. Never counts as ``extracted``
    and never sets ``support_eligible=true``.
  - ``ambiguous``: ambiguous method, ``candidate_count > 1``, or confidence below
    inferred floor. Placed in ``review_queue`` and counted in ``denominator``,
    strictly excluded from support.
  - ``unknown``: unlisted/missing extraction method, missing parser kind,
    missing required span/digest, unsealed, or stale edge.
- **Why/rationale nodes linked, not merged**: rationale comments live in
  ``rationale_nodes`` and link to target nodes via ``explains``/``rationale_for``
  edges. Merging rationale kinds or colliding IDs into regular ``nodes`` is
  refused (``rationale_merged_into_node_refused``).
- **God-node & surprising-connection reports**: derived deterministically from
  the audited graph; ``absence_claimable`` is strictly ``false`` on both
  reports (zero findings never proves absence of hotspots or hidden links).
- **Policy floors**: unknown keys block at every level; ``null`` policy
  resolves strictly to bounded ``DEFAULT_POLICY``; strict types throughout.
- **Unkeyed SHA-256 seals** (``eptpl:`` / ``eptnd:`` / ``eptrn:`` / ``epted:`` /
  ``eptev:``) are tamper-evident checksums, not keyed cryptographic signatures.
  Verifier, KG export, and projections cross-check internal consistency
  (explicitly labeled ``seal_and_shape_only_not_source_rederived`` when no
  source records are supplied) and fully re-derive when source records are
  supplied.
- ``absence_claimable`` is strictly ``False`` on every verdict, record, audit,
  review-queue entry, god-node/surprising-connection report, projection, and
  KG triple; unknown is never safe, absent, unrestricted, or complete.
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

POLICY_SCHEMA = "edge_provenance_tiers.policy/1"
NODE_SCHEMA = "edge_provenance_tiers.node/1"
RATIONALE_NODE_SCHEMA = "edge_provenance_tiers.rationale_node/1"
EDGE_SCHEMA = "edge_provenance_tiers.edge/1"
EVALUATION_SCHEMA = "edge_provenance_tiers.evaluation/1"
KG_TRIPLES_SCHEMA = "edge_provenance_tiers.kg_triples/1"

POLICY_SEAL_PREFIX = "eptpl:"
NODE_SEAL_PREFIX = "eptnd:"
RATIONALE_SEAL_PREFIX = "eptrn:"
EDGE_SEAL_PREFIX = "epted:"
EVAL_SEAL_PREFIX = "eptev:"

WIRED_SURFACES: tuple[str, ...] = (
    "portal_hub",
    "model_gateway",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_tree_sitter_ast_parser",
    "live_llm_semantic_pass",
    "live_neo4j_graph_sync",
    "live_networkx_analytics_service",
)

DERIVED_TIERS: tuple[str, ...] = ("extracted", "inferred", "ambiguous", "unknown")
VALID_DERIVED_TIERS: frozenset[str] = frozenset(DERIVED_TIERS)
VERDICTS: frozenset[str] = frozenset(
    {
        "complete_extracted_verified",
        "partial_inferred_or_ambiguous",
        "unknown_incomplete",
        "blocked_provenance_violation",
    }
)

ALLOWED_NODE_KINDS: frozenset[str] = frozenset(
    {
        "module",
        "function",
        "class",
        "symbol",
        "config",
        "artifact",
        "table",
        "endpoint",
        "policy",
        "test",
    }
)
FORBIDDEN_MERGED_RATIONALE_KINDS: frozenset[str] = frozenset(
    {
        "rationale",
        "why_comment",
        "why",
        "comment",
        "design_note",
        "invariant_note",
        "tradeoff_note",
        "docstring",
    }
)
ALLOWED_RATIONALE_KINDS: frozenset[str] = frozenset(
    {
        "why_comment",
        "design_note",
        "invariant_note",
        "tradeoff_note",
    }
)
ALLOWED_EDGE_KINDS: frozenset[str] = frozenset(
    {
        "imports",
        "calls",
        "inherits",
        "references",
        "defines",
        "depends_on",
        "reads",
        "writes",
        "explains",
        "rationale_for",
    }
)
RATIONALE_EDGE_KINDS: frozenset[str] = frozenset({"explains", "rationale_for"})

DETERMINISTIC_PARSE_METHODS: frozenset[str] = frozenset(
    {
        "ast_import",
        "ast_call",
        "ast_inherit",
        "ast_reference",
        "json_schema_ref",
        "sql_fk_parse",
        "manifest_decl_parse",
        "static_symbol_table",
    }
)
INFERRED_METHODS: frozenset[str] = frozenset(
    {
        "llm_semantic_pass",
        "embedding_similarity",
        "naming_heuristic",
        "cooccurrence_hint",
        "doc_prose_inference",
    }
)
AMBIGUOUS_METHODS: frozenset[str] = frozenset(
    {
        "dynamic_dispatch",
        "reflection_eval",
        "unresolved_alias",
        "conflicting_candidates",
        "low_confidence_match",
        "ambiguous_reference",
    }
)
ALLOWED_PARSER_KINDS: frozenset[str] = frozenset(
    {
        "deterministic_parser",
        "semantic_model",
        "heuristic",
        "manual_annotation",
        "unknown",
    }
)

PLACEHOLDER_TEXT_TOKENS: frozenset[str] = frozenset(
    {
        "",
        "none",
        "skip",
        "skipped",
        "todo",
        "tbd",
        "fixme",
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
        "lorem",
        "ipsum",
        "dummy",
        "stub",
        "fake",
        "temp",
        "xxx",
        "wip",
    }
)
DEGENERATE_WORD_TOKENS: frozenset[str] = frozenset(
    {
        "todo",
        "tbd",
        "fixme",
        "xxx",
        "placeholder",
        "lorem",
        "ipsum",
        "dummy",
        "stub",
        "fake",
        "changeme",
        "replaceme",
        "wip",
        "hack",
    }
)
FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "extracted",
        "verified",
        "complete",
        "clean",
        "safe",
        "deterministic",
        "proven",
        "support",
        "passed",
        "pass",
        "promotable",
        "unrestricted",
        "absent",
        "all",
        "fleetwide",
        "totality",
        "whole",
    }
)
WHOLE_SCOPE_TOKENS: frozenset[str] = frozenset(
    {
        "all",
        "alledges",
        "allnodes",
        "catalog",
        "wholegraph",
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

PROVENANCE_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (eptpl:/eptnd:/eptrn:/epted:/eptev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Nodes, rationale nodes, edge records, extraction methods, spans, and digests are offline provenance claims, not live runtime parsing or LLM attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, audit, review-queue item, god-node report, surprising-connection report, projection, and KG triple; zero reported god nodes, surprising connections, or ambiguous edges never proves absence.",
    "Pure-stdlib offline evaluator only (zero tree-sitter, NetworkX, or Neo4j dependencies; manifests parsed as inert JSON data, never executed); live_tree_sitter_ast_parser, live_llm_semantic_pass, live_neo4j_graph_sync, and live_networkx_analytics_service are de-scoped pending a separate bounds decision.",
    "Concept inspired by separating deterministic parse from semantic passes, classifying edges extracted/inferred/ambiguous with human review queue, linking why-comments as nodes, and deriving god-node/surprising-connection views; no external code or text is copied and no external product is adopted.",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived. Internal cross-checks verify denominator, review-queue, god-node, surprising-connection, policy-floor, and verdict invariants; within policy bounds, a self-consistently re-sealed no-source forgery with swapped valid-format IDs or omitted raw records cannot be distinguished without source records (source re-derivation rejects all of them).",
    "Identifier-shaped tokens (emails, user@host, extended-TLD hostnames, common bare hostnames with host-prefix and digits, /home/<user>/, /Users/<user>/, Windows user paths, URLs, MACs, UUIDs, SSNs, phones, IPs) in labels, source refs, rationale texts, or IDs are refused (identifier_shaped_token_refused) and redacted across report, KG triples, and projections. Arbitrary single-word private hostnames without common prefixes/digits remain a heuristic residual.",
    "Semantic edge deduplication enforces uniqueness on (source_node_id, target_node_id, edge_kind) regardless of edge_id or digest (duplicate_semantic_edge_refused); duplicates never inflate support, denominator, god-node degree, or surprising-connection counts. Source spans must bind to the source node's declared source_file (rationale edges bind to the rationale node span or target source_file); mismatches stay unknown and never read complete. Self-loop edges (source_node_id == target_node_id) are refused (self_loop_edge_refused) and excluded from support, degree, and promotion.",
    "max_nodes is bounded to [1, 1024], max_rationale_nodes to [1, 512], max_edges to [1, 2048], max_record_age_seconds to [60, 604800], min_extracted_confidence_bps to [9000, 10000], min_inferred_confidence_bps to [5000, 9999] (strictly below min_extracted_confidence_bps), god_node_degree_threshold to [2, 1000], and min_rationale_text_len to [8, 256]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_SHA256_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^eptpl:[0-9a-f]{64}$")
_NODE_SEAL_RX = re.compile(r"^eptnd:[0-9a-f]{64}$")
_RATIONALE_SEAL_RX = re.compile(r"^eptrn:[0-9a-f]{64}$")
_EDGE_SEAL_RX = re.compile(r"^epted:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^eptev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

_OWN_SEAL_RX = re.compile(r"^(?:eptpl|eptnd|eptrn|epted|eptev|sha256):[0-9a-f]{64}$")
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
            r"|xyz|app|me|info|biz|site|online|tech|prod|staging|test|box|host|node|vm|home|lab|edge|int|priv|mgmt"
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
_BARE_HOSTNAME_RX = re.compile(
    r"(?<![A-Za-z0-9._-])"
    r"(?:srv|server|host|web|db|app|api|vm|box|prod|stg|stage|staging|kube|k8s|worker|gw|gateway|proxy|bastion|jumphost|jump|laptop|desktop|wks|ws)"
    r"[-_]?\d{1,4}(?:[-_][A-Za-z0-9]+)?"
    r"(?![A-Za-z0-9._-])",
    re.IGNORECASE,
)

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_NODES_FLOOR = 1
MAX_NODES_CEILING = 1024
MAX_RATIONALES_FLOOR = 1
MAX_RATIONALES_CEILING = 512
MAX_EDGES_FLOOR = 1
MAX_EDGES_CEILING = 2048
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 604_800
MIN_EXTRACTED_BPS_FLOOR = 9_000
MIN_EXTRACTED_BPS_CEILING = 10_000
MIN_INFERRED_BPS_FLOOR = 5_000
MIN_INFERRED_BPS_CEILING = 9_999
GOD_NODE_THRESHOLD_FLOOR = 2
GOD_NODE_THRESHOLD_CEILING = 1_000
MIN_RATIONALE_LEN_FLOOR = 8
MIN_RATIONALE_LEN_CEILING = 256
MAX_TEXT_LEN = 512

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_label_tier_upgrade",
    "allow_inferred_as_extracted",
    "allow_ambiguous_as_support",
    "allow_merged_rationale_node",
    "allow_unsealed_record",
    "allow_dropped_ambiguous_edge",
    "skip_verification",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_label_tier_upgrade": False,
    "allow_inferred_as_extracted": False,
    "allow_ambiguous_as_support": False,
    "allow_merged_rationale_node": False,
    "allow_unsealed_record": False,
    "allow_dropped_ambiguous_edge": False,
    "skip_verification": False,
    "trust_label": False,
    "max_nodes": 256,
    "max_rationale_nodes": 128,
    "max_edges": 512,
    "max_record_age_seconds": 86_400,
    "min_extracted_confidence_bps": 9_500,
    "min_inferred_confidence_bps": 6_000,
    "god_node_degree_threshold": 3,
    "min_rationale_text_len": 12,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_SPAN_KEYS: frozenset[str] = frozenset({"file_ref", "line_start", "line_end"})

REQUIRED_NODE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "node_id",
        "run_id",
        "node_kind",
        "node_label",
        "source_file",
        "recorded_at_utc",
        "node_seal",
    }
)
ALLOWED_NODE_KEYS: frozenset[str] = REQUIRED_NODE_KEYS | frozenset({"declared_label"})

REQUIRED_RATIONALE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "rationale_id",
        "run_id",
        "target_node_id",
        "rationale_kind",
        "rationale_text",
        "source_span",
        "evidence_digest",
        "recorded_at_utc",
        "rationale_seal",
    }
)
ALLOWED_RATIONALE_KEYS: frozenset[str] = REQUIRED_RATIONALE_KEYS | frozenset({"declared_label"})

REQUIRED_EDGE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "edge_id",
        "run_id",
        "source_node_id",
        "target_node_id",
        "edge_kind",
        "extraction_method",
        "parser_kind",
        "source_span",
        "evidence_digest",
        "confidence_bps",
        "candidate_count",
        "resolution_note",
        "claimed_tier",
        "counts_as_support",
        "recorded_at_utc",
        "edge_seal",
    }
)
ALLOWED_EDGE_KEYS: frozenset[str] = REQUIRED_EDGE_KEYS | frozenset({"declared_label"})

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "node_count",
        "duplicate_node_count",
        "rationale_node_count",
        "duplicate_rationale_node_count",
        "unlinked_rationale_count",
        "edge_record_count",
        "unique_edge_count",
        "duplicate_edge_count",
        "duplicate_semantic_edge_count",
        "self_loop_edge_count",
        "declared_total_edges",
        "extracted_edge_count",
        "inferred_edge_count",
        "ambiguous_edge_count",
        "unknown_edge_count",
        "support_edge_count",
        "review_queue_count",
        "god_node_count",
        "surprising_connection_count",
        "stale_record_count",
        "future_record_count",
        "unsealed_record_count",
        "missing_gate_count",
    }
)

REQUIRED_NODE_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "node_id",
        "node_kind",
        "node_label",
        "extracted_degree",
        "inferred_degree",
        "ambiguous_degree",
        "unknown_degree",
        "rationale_link_count",
        "is_god_node",
        "absence_claimable",
    }
)

REQUIRED_RATIONALE_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "rationale_id",
        "target_node_id",
        "rationale_kind",
        "target_exists",
        "linked_by_edge",
        "text_valid",
        "evidence_digest_present",
        "absence_claimable",
    }
)

REQUIRED_EDGE_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "edge_id",
        "source_node_id",
        "target_node_id",
        "edge_kind",
        "extraction_method",
        "parser_kind",
        "derived_tier",
        "claimed_tier",
        "support_eligible",
        "in_review_queue",
        "endpoints_valid",
        "is_rationale_edge",
        "is_self_loop",
        "source_span_present",
        "source_span_bound",
        "evidence_digest_present",
        "confidence_bps",
        "candidate_count",
        "absence_claimable",
    }
)

REQUIRED_REVIEW_ITEM_KEYS: frozenset[str] = frozenset(
    {
        "edge_id",
        "source_node_id",
        "target_node_id",
        "edge_kind",
        "extraction_method",
        "reason",
        "confidence_bps",
        "candidate_count",
        "status",
        "excluded_from_support",
        "absence_claimable",
    }
)

REQUIRED_GOD_NODE_KEYS: frozenset[str] = frozenset(
    {
        "node_id",
        "node_kind",
        "extracted_degree",
        "inferred_degree",
        "ambiguous_degree",
        "threshold",
        "absence_claimable",
    }
)

REQUIRED_SURPRISING_KEYS: frozenset[str] = frozenset(
    {
        "edge_id",
        "source_node_id",
        "target_node_id",
        "source_kind",
        "target_kind",
        "derived_tier",
        "reasons",
        "excluded_from_support",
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
        "promotion_eligible",
        "is_stale",
        "node_audits",
        "rationale_audits",
        "edge_audits",
        "review_queue",
        "god_node_report",
        "surprising_connection_report",
        "denominator",
        "declared_label",
        "declared_scope",
        "declared_total_edges",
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
        "live_parser_or_llm_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)


class EdgeProvenanceFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise EdgeProvenanceFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_nonfinite(token: str) -> Any:
    raise EdgeProvenanceFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw: str) -> Any:
    if not isinstance(raw, str):
        raise EdgeProvenanceFailure("type_error", "JSON input must be a str")
    if len(raw.encode("utf-8")) > MAX_JSON_BYTES:
        raise EdgeProvenanceFailure("out_of_bounds", f"JSON exceeds {MAX_JSON_BYTES} bytes")
    try:
        return json.loads(raw, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_nonfinite)
    except EdgeProvenanceFailure:
        raise
    except (ValueError, RecursionError) as exc:
        raise EdgeProvenanceFailure("invalid_json", f"Invalid JSON payload: {exc}") from exc


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def _norm_file_ref(val: str) -> str:
    s = val.strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s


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


def _is_substantive_text(text: str | None, *, min_len: int) -> bool:
    if _is_placeholder_text(text):
        return False
    assert text is not None
    stripped = text.strip()
    if len(stripped) < min_len:
        return False
    alpha_chars = [ch.lower() for ch in stripped if ch.isascii() and ch.isalpha()]
    if len(alpha_chars) < 4:
        return False
    alnum = re.sub(r"[^a-zA-Z0-9]", "", stripped).lower()
    if len(set(alnum)) < 3 or len(set(alpha_chars)) < 4:
        return False
    if len(alnum) >= 8 and any(
        alnum == alnum[:p] * (len(alnum) // p) for p in range(1, len(alnum) // 2 + 1) if len(alnum) % p == 0
    ):
        return False
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", stripped.lower()) if tok]
    if not tokens or any(tok in DEGENERATE_WORD_TOKENS for tok in tokens):
        return False
    for tok in tokens:
        if len(tok) >= 4 and len(set(tok)) <= 1:
            return False
        if re.search(r"(.)\1{3,}", tok):
            return False
    if len(tokens) >= 2:
        unique_tokens = set(tokens)
        if len(unique_tokens) == 1:
            return False
        if len(tokens) >= 3 and len(unique_tokens) * 2 < len(tokens):
            return False
        if len(tokens) >= 4 and max(tokens.count(t) for t in unique_tokens) * 2 >= len(tokens):
            return False
        if all(len(set(t)) <= 2 for t in tokens):
            return False
        if sum(len(t) for t in tokens) >= 12 and not any(ch in "aeiouy" for ch in alpha_chars):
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


def redact_identifiers(text: str, *, include_bare_hostnames: bool = False) -> tuple[str, list[str]]:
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
    if include_bare_hostnames and _BARE_HOSTNAME_RX.search(out):
        hits.append("bare_hostname")
        out = _BARE_HOSTNAME_RX.sub("[MASKED_IDENTIFIER:bare_hostname]", out)
    return out, sorted(set(hits))


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise EdgeProvenanceFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int | None = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        if isinstance(val, float) and not math.isfinite(val):
            raise EdgeProvenanceFailure("non_finite_constant", f"{field} must be finite strict int")
        raise EdgeProvenanceFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise EdgeProvenanceFailure("out_of_bounds", f"{field}={val} below floor {lo}")
    if hi is not None and val > hi:
        raise EdgeProvenanceFailure("out_of_bounds", f"{field}={val} exceeds ceiling {hi}")
    return val


def _check_opt_int(val: Any, field: str, *, lo: int = 0, hi: int | None = MAX_EDGES_CEILING) -> int | None:
    if val is None:
        return None
    return _require_strict_int(val, field, lo=lo, hi=hi)


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise EdgeProvenanceFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if not _SAFE_ID_RX.match(val):
        raise EdgeProvenanceFailure("invalid_id", f"{field} failed clean ASCII id check: {val!r}")
    return val


def _check_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _check_clean_id(val, field)


def _check_opt_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN, allow_empty: bool = False) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise EdgeProvenanceFailure("type_error", f"{field} must be str or null")
    if len(val) > max_len or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise EdgeProvenanceFailure("invalid_text", f"{field} must be bounded printable ASCII")
    if not allow_empty and not val.strip():
        raise EdgeProvenanceFailure("invalid_text", f"{field} cannot be blank/whitespace")
    return val.strip()


def _check_opt_sha256(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise EdgeProvenanceFailure("type_error", f"{field} must be str or null")
    if not _SHA256_DIGEST_RX.match(val):
        raise EdgeProvenanceFailure("invalid_digest", f"{field} must match sha256:<64 hex>")
    return val


def _check_opt_span(val: Any, field: str) -> dict[str, Any] | None:
    if val is None:
        return None
    if not isinstance(val, Mapping):
        raise EdgeProvenanceFailure("type_error", f"{field} must be a mapping or null")
    unk = sorted(set(val.keys()) - REQUIRED_SPAN_KEYS)
    if unk:
        raise EdgeProvenanceFailure("unknown_key", f"Unknown key(s) in {field}: {unk}")
    miss = sorted(REQUIRED_SPAN_KEYS - set(val.keys()))
    if miss:
        raise EdgeProvenanceFailure("missing_field", f"Missing key(s) in {field}: {miss}")
    file_ref = _check_opt_text(val["file_ref"], f"{field}.file_ref", max_len=160)
    if file_ref is None:
        raise EdgeProvenanceFailure("missing_field", f"{field}.file_ref cannot be null")
    line_start = _require_strict_int(val["line_start"], f"{field}.line_start", lo=1, hi=10_000_000)
    line_end = _require_strict_int(val["line_end"], f"{field}.line_end", lo=line_start, hi=10_000_000)
    return {"file_ref": file_ref, "line_start": line_start, "line_end": line_end}


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise EdgeProvenanceFailure("invalid_timestamp", f"{field} must match YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise EdgeProvenanceFailure("invalid_timestamp", f"{field} invalid calendar timestamp: {val!r}") from exc


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize policy; ``None`` resolves strictly to bounded ``DEFAULT_POLICY``."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise EdgeProvenanceFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise EdgeProvenanceFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise EdgeProvenanceFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise EdgeProvenanceFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
    for fk in POLICY_FLOOR_FLAG_KEYS:
        if fk in policy:
            if policy[fk] is None:
                raise EdgeProvenanceFailure("null_policy_field", f"policy.{fk} cannot be null")
            bv = _require_strict_bool(policy[fk], f"policy.{fk}")
            if bv is not False:
                raise EdgeProvenanceFailure("policy_floor_violation", f"policy.{fk} cannot be weakened to true")
            out[fk] = False
    bounds_spec = (
        ("max_nodes", MAX_NODES_FLOOR, MAX_NODES_CEILING),
        ("max_rationale_nodes", MAX_RATIONALES_FLOOR, MAX_RATIONALES_CEILING),
        ("max_edges", MAX_EDGES_FLOOR, MAX_EDGES_CEILING),
        ("max_record_age_seconds", MAX_RECORD_AGE_FLOOR, MAX_RECORD_AGE_CEILING),
        ("min_extracted_confidence_bps", MIN_EXTRACTED_BPS_FLOOR, MIN_EXTRACTED_BPS_CEILING),
        ("min_inferred_confidence_bps", MIN_INFERRED_BPS_FLOOR, MIN_INFERRED_BPS_CEILING),
        ("god_node_degree_threshold", GOD_NODE_THRESHOLD_FLOOR, GOD_NODE_THRESHOLD_CEILING),
        ("min_rationale_text_len", MIN_RATIONALE_LEN_FLOOR, MIN_RATIONALE_LEN_CEILING),
    )
    for key, lo, hi in bounds_spec:
        if key in policy:
            if policy[key] is None:
                raise EdgeProvenanceFailure("null_policy_field", f"policy.{key} cannot be null")
            out[key] = _require_strict_int(policy[key], f"policy.{key}", lo=lo, hi=hi)
    if out["min_inferred_confidence_bps"] >= out["min_extracted_confidence_bps"]:
        raise EdgeProvenanceFailure(
            "policy_floor_violation",
            "policy.min_inferred_confidence_bps must be strictly below min_extracted_confidence_bps",
        )
    return out


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def compute_node_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "node_seal"}
    return NODE_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_rationale_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "rationale_seal"}
    return RATIONALE_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_edge_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "edge_seal"}
    return EDGE_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_evaluation_seal(rep: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rep.items() if k != "evaluation_seal"}
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def build_node_record(
    *,
    node_id: str,
    run_id: str,
    node_kind: str,
    node_label: str,
    source_file: str,
    recorded_at_utc: str,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "node.recorded_at_utc")
    lbl = _check_opt_text(node_label, "node.node_label", max_len=128)
    sf = _check_opt_text(source_file, "node.source_file", max_len=160)
    if lbl is None or sf is None:
        raise EdgeProvenanceFailure("missing_field", "node_label and source_file cannot be null")
    rec: dict[str, Any] = {
        "schema": NODE_SCHEMA,
        "node_id": _check_clean_id(node_id, "node.node_id"),
        "run_id": _check_clean_id(run_id, "node.run_id"),
        "node_kind": _check_clean_id(node_kind, "node.node_kind"),
        "node_label": lbl,
        "source_file": sf,
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "node.declared_label", max_len=128),
    }
    rec["node_seal"] = compute_node_seal(rec)
    return rec


def build_rationale_node_record(
    *,
    rationale_id: str,
    run_id: str,
    target_node_id: str,
    rationale_kind: str,
    rationale_text: str | None,
    recorded_at_utc: str,
    source_span: Mapping[str, Any] | None = None,
    evidence_digest: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "rationale.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": RATIONALE_NODE_SCHEMA,
        "rationale_id": _check_clean_id(rationale_id, "rationale.rationale_id"),
        "run_id": _check_clean_id(run_id, "rationale.run_id"),
        "target_node_id": _check_clean_id(target_node_id, "rationale.target_node_id"),
        "rationale_kind": _check_clean_id(rationale_kind, "rationale.rationale_kind"),
        "rationale_text": _check_opt_text(rationale_text, "rationale.rationale_text", allow_empty=True),
        "source_span": _check_opt_span(source_span, "rationale.source_span"),
        "evidence_digest": _check_opt_sha256(evidence_digest, "rationale.evidence_digest"),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "rationale.declared_label", max_len=128),
    }
    rec["rationale_seal"] = compute_rationale_seal(rec)
    return rec


def build_edge_record(
    *,
    edge_id: str,
    run_id: str,
    source_node_id: str,
    target_node_id: str,
    edge_kind: str,
    extraction_method: str | None,
    parser_kind: str | None,
    recorded_at_utc: str,
    source_span: Mapping[str, Any] | None = None,
    evidence_digest: str | None = None,
    confidence_bps: int | None = None,
    candidate_count: int | None = None,
    resolution_note: str | None = None,
    claimed_tier: str | None = None,
    counts_as_support: bool | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "edge.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": EDGE_SCHEMA,
        "edge_id": _check_clean_id(edge_id, "edge.edge_id"),
        "run_id": _check_clean_id(run_id, "edge.run_id"),
        "source_node_id": _check_clean_id(source_node_id, "edge.source_node_id"),
        "target_node_id": _check_clean_id(target_node_id, "edge.target_node_id"),
        "edge_kind": _check_clean_id(edge_kind, "edge.edge_kind"),
        "extraction_method": _check_opt_clean_id(extraction_method, "edge.extraction_method"),
        "parser_kind": _check_opt_clean_id(parser_kind, "edge.parser_kind"),
        "source_span": _check_opt_span(source_span, "edge.source_span"),
        "evidence_digest": _check_opt_sha256(evidence_digest, "edge.evidence_digest"),
        "confidence_bps": _check_opt_int(confidence_bps, "edge.confidence_bps", lo=0, hi=10_000),
        "candidate_count": _check_opt_int(candidate_count, "edge.candidate_count", lo=1, hi=1_000),
        "resolution_note": _check_opt_text(resolution_note, "edge.resolution_note", allow_empty=True),
        "claimed_tier": _check_opt_text(claimed_tier, "edge.claimed_tier", max_len=64, allow_empty=True),
        "counts_as_support": None if counts_as_support is None else _require_strict_bool(counts_as_support, "edge.counts_as_support"),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "edge.declared_label", max_len=128),
    }
    rec["edge_seal"] = compute_edge_seal(rec)
    return rec


def _normalize_nodes(raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise EdgeProvenanceFailure("type_error", "nodes must be a sequence or null")
    if len(raw_list) > max_records:
        raise EdgeProvenanceFailure("out_of_bounds", f"nodes exceeds max_nodes={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise EdgeProvenanceFailure("type_error", f"nodes[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_NODE_KEYS)
        if unk:
            raise EdgeProvenanceFailure("unknown_key", f"Unknown key(s) in nodes[{idx}]: {unk}")
        miss = sorted(REQUIRED_NODE_KEYS - set(raw.keys()))
        if miss:
            raise EdgeProvenanceFailure("missing_field", f"Missing key(s) in nodes[{idx}]: {miss}")
        if raw["schema"] != NODE_SCHEMA:
            raise EdgeProvenanceFailure("invalid_schema", f"nodes[{idx}].schema must be {NODE_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"nodes[{idx}].recorded_at_utc")
        seal = raw["node_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _NODE_SEAL_RX.match(seal):
                raise EdgeProvenanceFailure("invalid_node_seal", f"nodes[{idx}].node_seal malformed")
            if compute_node_seal(raw) != seal:
                raise EdgeProvenanceFailure("forged_node_seal", f"nodes[{idx}].node_seal mismatch")
        lbl = _check_opt_text(raw["node_label"], f"nodes[{idx}].node_label", max_len=128)
        sf = _check_opt_text(raw["source_file"], f"nodes[{idx}].source_file", max_len=160)
        if lbl is None or sf is None:
            raise EdgeProvenanceFailure("missing_field", f"nodes[{idx}] node_label/source_file cannot be null")
        out.append(
            {
                "node_id": _check_clean_id(raw["node_id"], f"nodes[{idx}].node_id"),
                "run_id": _check_clean_id(raw["run_id"], f"nodes[{idx}].run_id"),
                "node_kind": _check_clean_id(raw["node_kind"], f"nodes[{idx}].node_kind"),
                "node_label": lbl,
                "source_file": sf,
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"nodes[{idx}].declared_label", max_len=128),
                "node_seal": seal,
            }
        )
    out.sort(key=lambda n: (n["node_id"], n["node_kind"]))
    return out, unsealed


def _normalize_rationales(raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise EdgeProvenanceFailure("type_error", "rationale_nodes must be a sequence or null")
    if len(raw_list) > max_records:
        raise EdgeProvenanceFailure("out_of_bounds", f"rationale_nodes exceeds max_rationale_nodes={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise EdgeProvenanceFailure("type_error", f"rationale_nodes[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_RATIONALE_KEYS)
        if unk:
            raise EdgeProvenanceFailure("unknown_key", f"Unknown key(s) in rationale_nodes[{idx}]: {unk}")
        miss = sorted(REQUIRED_RATIONALE_KEYS - set(raw.keys()))
        if miss:
            raise EdgeProvenanceFailure("missing_field", f"Missing key(s) in rationale_nodes[{idx}]: {miss}")
        if raw["schema"] != RATIONALE_NODE_SCHEMA:
            raise EdgeProvenanceFailure("invalid_schema", f"rationale_nodes[{idx}].schema must be {RATIONALE_NODE_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"rationale_nodes[{idx}].recorded_at_utc")
        seal = raw["rationale_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _RATIONALE_SEAL_RX.match(seal):
                raise EdgeProvenanceFailure("invalid_rationale_seal", f"rationale_nodes[{idx}].rationale_seal malformed")
            if compute_rationale_seal(raw) != seal:
                raise EdgeProvenanceFailure("forged_rationale_seal", f"rationale_nodes[{idx}].rationale_seal mismatch")
        out.append(
            {
                "rationale_id": _check_clean_id(raw["rationale_id"], f"rationale_nodes[{idx}].rationale_id"),
                "run_id": _check_clean_id(raw["run_id"], f"rationale_nodes[{idx}].run_id"),
                "target_node_id": _check_clean_id(raw["target_node_id"], f"rationale_nodes[{idx}].target_node_id"),
                "rationale_kind": _check_clean_id(raw["rationale_kind"], f"rationale_nodes[{idx}].rationale_kind"),
                "rationale_text": _check_opt_text(raw["rationale_text"], f"rationale_nodes[{idx}].rationale_text", allow_empty=True),
                "source_span": _check_opt_span(raw["source_span"], f"rationale_nodes[{idx}].source_span"),
                "evidence_digest": _check_opt_sha256(raw["evidence_digest"], f"rationale_nodes[{idx}].evidence_digest"),
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"rationale_nodes[{idx}].declared_label", max_len=128),
                "rationale_seal": seal,
            }
        )
    out.sort(key=lambda r: (r["rationale_id"], r["target_node_id"]))
    return out, unsealed


def _normalize_edges(raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise EdgeProvenanceFailure("type_error", "edges must be a sequence or null")
    if len(raw_list) > max_records:
        raise EdgeProvenanceFailure("out_of_bounds", f"edges exceeds max_edges={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise EdgeProvenanceFailure("type_error", f"edges[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_EDGE_KEYS)
        if unk:
            raise EdgeProvenanceFailure("unknown_key", f"Unknown key(s) in edges[{idx}]: {unk}")
        miss = sorted(REQUIRED_EDGE_KEYS - set(raw.keys()))
        if miss:
            raise EdgeProvenanceFailure("missing_field", f"Missing key(s) in edges[{idx}]: {miss}")
        if raw["schema"] != EDGE_SCHEMA:
            raise EdgeProvenanceFailure("invalid_schema", f"edges[{idx}].schema must be {EDGE_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"edges[{idx}].recorded_at_utc")
        seal = raw["edge_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _EDGE_SEAL_RX.match(seal):
                raise EdgeProvenanceFailure("invalid_edge_seal", f"edges[{idx}].edge_seal malformed")
            if compute_edge_seal(raw) != seal:
                raise EdgeProvenanceFailure("forged_edge_seal", f"edges[{idx}].edge_seal mismatch")
        cas = raw["counts_as_support"]
        if cas is not None:
            cas = _require_strict_bool(cas, f"edges[{idx}].counts_as_support")
        out.append(
            {
                "edge_id": _check_clean_id(raw["edge_id"], f"edges[{idx}].edge_id"),
                "run_id": _check_clean_id(raw["run_id"], f"edges[{idx}].run_id"),
                "source_node_id": _check_clean_id(raw["source_node_id"], f"edges[{idx}].source_node_id"),
                "target_node_id": _check_clean_id(raw["target_node_id"], f"edges[{idx}].target_node_id"),
                "edge_kind": _check_clean_id(raw["edge_kind"], f"edges[{idx}].edge_kind"),
                "extraction_method": _check_opt_clean_id(raw["extraction_method"], f"edges[{idx}].extraction_method"),
                "parser_kind": _check_opt_clean_id(raw["parser_kind"], f"edges[{idx}].parser_kind"),
                "source_span": _check_opt_span(raw["source_span"], f"edges[{idx}].source_span"),
                "evidence_digest": _check_opt_sha256(raw["evidence_digest"], f"edges[{idx}].evidence_digest"),
                "confidence_bps": _check_opt_int(raw["confidence_bps"], f"edges[{idx}].confidence_bps", lo=0, hi=10_000),
                "candidate_count": _check_opt_int(raw["candidate_count"], f"edges[{idx}].candidate_count", lo=1, hi=1_000),
                "resolution_note": _check_opt_text(raw["resolution_note"], f"edges[{idx}].resolution_note", allow_empty=True),
                "claimed_tier": _check_opt_text(raw["claimed_tier"], f"edges[{idx}].claimed_tier", max_len=64, allow_empty=True),
                "counts_as_support": cas,
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"edges[{idx}].declared_label", max_len=128),
                "edge_seal": seal,
            }
        )
    out.sort(key=lambda e: (e["edge_id"], e["source_node_id"], e["target_node_id"]))
    return out, unsealed


def _scan_report_for_unmasked_identifiers(report: Mapping[str, Any]) -> list[str]:
    leaks: list[str] = []
    for top_field, bare in (("run_id", False), ("node_id", False), ("declared_label", True), ("declared_scope", True)):
        val = report.get(top_field)
        if isinstance(val, str):
            _, hits = redact_identifiers(val, include_bare_hostnames=bare)
            if hits:
                leaks.append(f"{top_field}:{','.join(hits)}")
    for na in report.get("node_audits") or ():
        if isinstance(na, Mapping):
            for field in ("node_id", "node_label"):
                val = na.get(field)
                if isinstance(val, str):
                    _, hits = redact_identifiers(val, include_bare_hostnames=True)
                    if hits:
                        leaks.append(f"node_audits.{field}:{','.join(hits)}")
    for ra in report.get("rationale_audits") or ():
        if isinstance(ra, Mapping):
            for field in ("rationale_id", "target_node_id"):
                val = ra.get(field)
                if isinstance(val, str):
                    _, hits = redact_identifiers(val, include_bare_hostnames=True)
                    if hits:
                        leaks.append(f"rationale_audits.{field}:{','.join(hits)}")
    for ea in report.get("edge_audits") or ():
        if isinstance(ea, Mapping):
            for field in ("edge_id", "source_node_id", "target_node_id"):
                val = ea.get(field)
                if isinstance(val, str):
                    _, hits = redact_identifiers(val, include_bare_hostnames=True)
                    if hits:
                        leaks.append(f"edge_audits.{field}:{','.join(hits)}")
    for list_field in ("contradictions", "caveats"):
        for item in report.get(list_field) or ():
            if isinstance(item, str):
                _, hits = redact_identifiers(item, include_bare_hostnames=True)
                if hits:
                    leaks.append(f"{list_field}:{','.join(hits)}")
    return leaks


def evaluate_edge_provenance(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    nodes: Sequence[Mapping[str, Any]] | None = None,
    rationale_nodes: Sequence[Mapping[str, Any]] | None = None,
    edges: Sequence[Mapping[str, Any]] | None = None,
    declared_total_edges: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Audit edge provenance tiers from extraction method shape, ambiguous queue, rationale links, and derived graph reports."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_node = _check_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _check_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _check_opt_text(declared_scope, "declared_scope", max_len=128)
    decl_total = _check_opt_int(declared_total_edges, "declared_total_edges", lo=0, hi=MAX_EDGES_CEILING)

    reasons: list[str] = []
    refusals: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []

    if eff_rid is not None:
        eff_rid, rid_hits = redact_identifiers(eff_rid, include_bare_hostnames=False)
        if rid_hits:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_run_id:{eff_rid}")
    if eff_node is not None:
        eff_node, nhits = redact_identifiers(eff_node, include_bare_hostnames=False)
        if nhits:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_node_id:{eff_node}")
    if eff_lbl is not None:
        eff_lbl, lhits = redact_identifiers(eff_lbl, include_bare_hostnames=True)
        if lhits:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_declared_label:{eff_lbl}")
    if eff_scope is not None:
        eff_scope, shits = redact_identifiers(eff_scope, include_bare_hostnames=True)
        if shits:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_declared_scope:{eff_scope}")

    if surface is None:
        eff_surf: str | None = None
        reasons.append("missing_surface")
    else:
        s_clean = _check_clean_id(surface, "surface")
        if s_clean in DE_SCOPED_SURFACES:
            raise EdgeProvenanceFailure("unsupported_surface", f"Surface {s_clean!r} is de-scoped (offline records only)")
        if s_clean not in VALID_SURFACES:
            raise EdgeProvenanceFailure("unsupported_surface", f"Unknown surface {s_clean!r}")
        eff_surf = s_clean

    as_of_dt: datetime | None = None
    if as_of_utc is None:
        reasons.append("missing_as_of_utc")
    else:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise EdgeProvenanceFailure("future_timestamp", "as_of_utc exceeds current UTC time beyond allowed skew")

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_node is None:
        reasons.append("missing_node_id")

    norm_nodes, nodes_unsealed = _normalize_nodes(nodes, max_records=eff_policy["max_nodes"])
    norm_rats, rats_unsealed = _normalize_rationales(rationale_nodes, max_records=eff_policy["max_rationale_nodes"])
    norm_edges, edges_unsealed = _normalize_edges(edges, max_records=eff_policy["max_edges"])

    unsealed_record_count = nodes_unsealed + rats_unsealed + edges_unsealed
    if nodes_unsealed:
        reasons.append("unsealed_node_record")
    if rats_unsealed:
        reasons.append("unsealed_rationale_record")
    if edges_unsealed:
        reasons.append("unsealed_edge_record")

    missing_gate_count = 0
    stale_record_count = 0
    future_record_count = 0
    duplicate_node_count = 0
    duplicate_rationale_node_count = 0
    duplicate_edge_count = 0
    duplicate_semantic_edge_count = 0
    self_loop_edge_count = 0
    is_stale = False

    def _check_freshness(ts_str: str | None, label: str) -> bool:
        nonlocal future_record_count, stale_record_count, is_stale, missing_gate_count
        if ts_str is None:
            missing_gate_count += 1
            reasons.append(f"missing_timestamp_{label}")
            return False
        dt = parse_iso_utc(ts_str, label)
        if as_of_dt is not None:
            if (dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                future_record_count += 1
                refusals.append("future_record_refused")
                contradictions.append(f"future_timestamp:{label}")
                return False
            if (as_of_dt - dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                stale_record_count += 1
                reasons.append(f"stale_record_{label}")
                return False
        return True

    # 1. Index regular nodes (forbid merged rationale kinds).
    nodes_by_id: dict[str, dict[str, Any]] = {}
    for n in norm_nodes:
        nid = n["node_id"]
        red_nid, nid_h = redact_identifiers(nid, include_bare_hostnames=True)
        red_lbl, lbl_h = redact_identifiers(n["node_label"], include_bare_hostnames=True)
        _, sf_h = redact_identifiers(n["source_file"], include_bare_hostnames=True)
        _, dl_h = redact_identifiers(n["declared_label"] or "", include_bare_hostnames=True)
        if nid_h or lbl_h or sf_h or dl_h:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_node:{red_nid}")
        if nid in nodes_by_id:
            duplicate_node_count += 1
            refusals.append("duplicate_node_refused")
            contradictions.append(f"duplicate_node:{red_nid}")
            continue
        _check_freshness(n["recorded_at_utc"], f"node.{nid}")
        if eff_rid is not None and n["run_id"] != eff_rid:
            refusals.append("cross_run_node_refused")
            contradictions.append(f"cross_run_node:{red_nid}")
        if n["node_kind"] in FORBIDDEN_MERGED_RATIONALE_KINDS:
            refusals.append("rationale_merged_into_node_refused")
            contradictions.append(f"rationale_kind_merged_into_node:{red_nid}:{n['node_kind']}")
        elif n["node_kind"] not in ALLOWED_NODE_KINDS:
            missing_gate_count += 1
            reasons.append("unknown_node_kind")
            contradictions.append(f"unknown_node_kind:{red_nid}:{n['node_kind']}")
        nodes_by_id[nid] = {**n, "red_node_id": red_nid, "red_node_label": red_lbl}

    # 2. Index rationale nodes (separate, linked not merged).
    rats_by_id: dict[str, dict[str, Any]] = {}
    for r in norm_rats:
        rid_tok = r["rationale_id"]
        red_rid, rid_h = redact_identifiers(rid_tok, include_bare_hostnames=True)
        red_tid, tid_h = redact_identifiers(r["target_node_id"], include_bare_hostnames=True)
        _, txt_h = redact_identifiers(r["rationale_text"] or "", include_bare_hostnames=True)
        _, dl_h = redact_identifiers(r["declared_label"] or "", include_bare_hostnames=True)
        span_file_h: list[str] = []
        if r["source_span"] is not None:
            _, span_file_h = redact_identifiers(r["source_span"]["file_ref"], include_bare_hostnames=True)
        if rid_h or tid_h or txt_h or dl_h or span_file_h:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_rationale:{red_rid}")
        if rid_tok in rats_by_id:
            duplicate_rationale_node_count += 1
            refusals.append("duplicate_rationale_refused")
            contradictions.append(f"duplicate_rationale:{red_rid}")
            continue
        if rid_tok in nodes_by_id:
            refusals.append("rationale_merged_into_node_refused")
            contradictions.append(f"rationale_id_collides_with_node:{red_rid}")
        _check_freshness(r["recorded_at_utc"], f"rationale.{rid_tok}")
        if eff_rid is not None and r["run_id"] != eff_rid:
            refusals.append("cross_run_rationale_refused")
            contradictions.append(f"cross_run_rationale:{red_rid}")
        if r["rationale_kind"] not in ALLOWED_RATIONALE_KINDS:
            missing_gate_count += 1
            reasons.append("unknown_rationale_kind")
            contradictions.append(f"unknown_rationale_kind:{red_rid}:{r['rationale_kind']}")
        txt_valid = _is_substantive_text(r["rationale_text"], min_len=eff_policy["min_rationale_text_len"])
        if not txt_valid:
            refusals.append("degenerate_rationale_text_refused")
            contradictions.append(f"weak_or_placeholder_rationale_text:{red_rid}")
        dig = r["evidence_digest"]
        dig_deg = dig is not None and _is_degenerate_sha256(dig)
        dig_valid = dig is not None and not dig_deg
        if dig_deg:
            refusals.append("degenerate_evidence_digest_refused")
            contradictions.append(f"degenerate_rationale_digest:{red_rid}")
        if r["target_node_id"] not in nodes_by_id:
            missing_gate_count += 1
            reasons.append("rationale_missing_target_node")
            contradictions.append(f"rationale_missing_target_node:{red_rid}:{red_tid}")
        elif r["source_span"] is not None:
            tgt_sf = _norm_file_ref(nodes_by_id[r["target_node_id"]]["source_file"])
            rat_sf = _norm_file_ref(r["source_span"]["file_ref"])
            if rat_sf != tgt_sf:
                missing_gate_count += 1
                reasons.append("rationale_span_target_file_mismatch")
                contradictions.append(f"rationale_span_target_file_mismatch:{red_rid}:{rat_sf}!={tgt_sf}")
        rats_by_id[rid_tok] = {
            **r,
            "red_rationale_id": red_rid,
            "red_target_node_id": red_tid,
            "txt_valid": txt_valid,
            "dig_valid": dig_valid,
            "linked_by_edge": False,
        }

    # 3. Audit edges — tier derived strictly from extraction method shape!
    seen_edge_ids: set[str] = set()
    seen_semantic_edges: dict[tuple[str, str, str], str] = {}
    edge_audits: list[dict[str, Any]] = []
    review_queue: list[dict[str, Any]] = []

    deg_extracted: dict[str, int] = {nid: 0 for nid in nodes_by_id}
    deg_inferred: dict[str, int] = {nid: 0 for nid in nodes_by_id}
    deg_ambiguous: dict[str, int] = {nid: 0 for nid in nodes_by_id}
    deg_unknown: dict[str, int] = {nid: 0 for nid in nodes_by_id}
    rat_link_counts: dict[str, int] = {nid: 0 for nid in nodes_by_id}

    for e in norm_edges:
        eid = e["edge_id"]
        red_eid, eid_h = redact_identifiers(eid, include_bare_hostnames=True)
        red_src, src_h = redact_identifiers(e["source_node_id"], include_bare_hostnames=True)
        red_tgt, tgt_h = redact_identifiers(e["target_node_id"], include_bare_hostnames=True)
        _, note_h = redact_identifiers(e["resolution_note"] or "", include_bare_hostnames=True)
        _, dl_h = redact_identifiers(e["declared_label"] or "", include_bare_hostnames=True)
        sp_h: list[str] = []
        if e["source_span"] is not None:
            _, sp_h = redact_identifiers(e["source_span"]["file_ref"], include_bare_hostnames=True)
        if eid_h or src_h or tgt_h or note_h or dl_h or sp_h:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_edge:{red_eid}")

        if eid in seen_edge_ids:
            duplicate_edge_count += 1
            refusals.append("duplicate_edge_refused")
            contradictions.append(f"duplicate_edge:{red_eid}")
            continue
        seen_edge_ids.add(eid)

        sem_key = (e["source_node_id"], e["target_node_id"], e["edge_kind"])
        if sem_key in seen_semantic_edges:
            duplicate_semantic_edge_count += 1
            refusals.append("duplicate_semantic_edge_refused")
            contradictions.append(f"duplicate_semantic_edge:{red_eid}:same_as:{seen_semantic_edges[sem_key]}")
            continue
        seen_semantic_edges[sem_key] = red_eid

        edge_fresh = _check_freshness(e["recorded_at_utc"], f"edge.{eid}")
        cross_run = eff_rid is not None and e["run_id"] != eff_rid
        if cross_run:
            refusals.append("cross_run_edge_refused")
            contradictions.append(f"cross_run_edge:{red_eid}")

        ek = e["edge_kind"]
        is_rat_edge = ek in RATIONALE_EDGE_KINDS
        is_self_loop = (not is_rat_edge) and (e["source_node_id"] == e["target_node_id"])
        if is_self_loop:
            self_loop_edge_count += 1
            refusals.append("self_loop_edge_refused")
            contradictions.append(f"self_loop_edge:{red_eid}:{red_src}")
        if ek not in ALLOWED_EDGE_KINDS:
            missing_gate_count += 1
            reasons.append("unknown_edge_kind")
            contradictions.append(f"unknown_edge_kind:{red_eid}:{ek}")

        src_id = e["source_node_id"]
        tgt_id = e["target_node_id"]
        if is_rat_edge:
            endpoints_valid = src_id in rats_by_id and tgt_id in nodes_by_id
            if not endpoints_valid:
                missing_gate_count += 1
                reasons.append("broken_rationale_edge_endpoint")
                contradictions.append(f"broken_rationale_edge:{red_eid}:{red_src}->{red_tgt}")
            else:
                rats_by_id[src_id]["linked_by_edge"] = True
                rat_link_counts[tgt_id] = rat_link_counts.get(tgt_id, 0) + 1
                if rats_by_id[src_id]["target_node_id"] != tgt_id:
                    refusals.append("rationale_target_mismatch_refused")
                    contradictions.append(f"rationale_target_mismatch:{red_eid}:{red_src}:{red_tgt}")
        else:
            if src_id in rats_by_id or tgt_id in rats_by_id:
                refusals.append("rationale_merged_into_node_refused")
                contradictions.append(f"rationale_used_in_non_rationale_edge:{red_eid}")
            endpoints_valid = src_id in nodes_by_id and tgt_id in nodes_by_id
            if not endpoints_valid:
                missing_gate_count += 1
                reasons.append("missing_edge_endpoint_node")
                contradictions.append(f"missing_edge_endpoint:{red_eid}:{red_src}->{red_tgt}")

        method = e["extraction_method"]
        parser_kind = e["parser_kind"]
        span_ok = e["source_span"] is not None
        span_bound = False
        if span_ok and endpoints_valid:
            assert e["source_span"] is not None
            edge_sf = _norm_file_ref(e["source_span"]["file_ref"])
            if is_rat_edge:
                r_obj = rats_by_id[src_id]
                expected_sf = (
                    _norm_file_ref(r_obj["source_span"]["file_ref"])
                    if r_obj["source_span"] is not None
                    else _norm_file_ref(nodes_by_id[tgt_id]["source_file"])
                )
            else:
                expected_sf = _norm_file_ref(nodes_by_id[src_id]["source_file"])
            if edge_sf == expected_sf:
                span_bound = True
            else:
                missing_gate_count += 1
                reasons.append("edge_span_source_file_mismatch")
                contradictions.append(f"edge_span_source_file_mismatch:{red_eid}:{edge_sf}!={expected_sf}")
        dig = e["evidence_digest"]
        dig_deg = dig is not None and _is_degenerate_sha256(dig)
        dig_ok = dig is not None and not dig_deg
        conf = e["confidence_bps"]
        cand = e["candidate_count"]
        if dig_deg:
            refusals.append("degenerate_evidence_digest_refused")
            contradictions.append(f"degenerate_edge_digest:{red_eid}")

        amb_reason: str | None = None
        if method is None or parser_kind is None or parser_kind not in ALLOWED_PARSER_KINDS or parser_kind == "unknown":
            derived_tier = "unknown"
            missing_gate_count += 1
            reasons.append("missing_or_unknown_extraction_method")
        elif method in AMBIGUOUS_METHODS:
            derived_tier = "ambiguous"
            amb_reason = f"ambiguous_method:{method}"
        elif cand is not None and cand > 1:
            derived_tier = "ambiguous"
            amb_reason = f"multiple_candidates:{cand}"
        elif conf is not None and conf < eff_policy["min_inferred_confidence_bps"]:
            derived_tier = "ambiguous"
            amb_reason = f"confidence_below_inferred_floor:{conf}"
        elif method in DETERMINISTIC_PARSE_METHODS:
            if parser_kind != "deterministic_parser":
                derived_tier = "inferred"
                contradictions.append(f"method_parser_mismatch:{red_eid}:{method}:{parser_kind}")
            elif not span_ok or not dig_ok or not span_bound:
                derived_tier = "unknown"
                if not span_ok or not dig_ok:
                    missing_gate_count += 1
                    reasons.append("deterministic_edge_missing_span_or_digest")
            elif conf is not None and conf < eff_policy["min_extracted_confidence_bps"]:
                derived_tier = "inferred"
                contradictions.append(f"confidence_below_extracted_floor:{red_eid}:{conf}")
            else:
                derived_tier = "extracted"
        elif method in INFERRED_METHODS:
            if parser_kind == "deterministic_parser":
                contradictions.append(f"inferred_method_claimed_deterministic:{red_eid}:{method}")
            if not dig_ok or (span_ok and endpoints_valid and not span_bound):
                derived_tier = "unknown"
                if not dig_ok:
                    missing_gate_count += 1
                    reasons.append("inferred_edge_missing_evidence_digest")
            else:
                derived_tier = "inferred"
        else:
            derived_tier = "unknown"
            missing_gate_count += 1
            reasons.append("unlisted_extraction_method")
            contradictions.append(f"unlisted_extraction_method:{red_eid}:{method}")

        if e["edge_seal"] is None or not edge_fresh:
            if derived_tier == "extracted":
                derived_tier = "unknown"
            elif derived_tier == "inferred":
                derived_tier = "unknown"

        # Label / claim checks — shape governs, contradiction named & refused!
        claimed_tier = e["claimed_tier"]
        if claimed_tier is not None:
            ct_norm = _norm_key(claimed_tier)
            if ct_norm == "extracted" and derived_tier != "extracted":
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"edge_claimed_extracted_but_derived_{derived_tier}:{red_eid}")
            elif ct_norm == "inferred" and derived_tier in ("ambiguous", "unknown"):
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"edge_claimed_inferred_but_derived_{derived_tier}:{red_eid}")
            elif ct_norm in FAVOURABLE_LABELS and derived_tier != "extracted":
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"edge_favourable_label_{ct_norm}_contradicts_{derived_tier}:{red_eid}")

        if e["counts_as_support"] is True and derived_tier != "extracted":
            refusals.append("non_extracted_support_claim_refused")
            contradictions.append(f"non_extracted_edge_cannot_count_as_support:{red_eid}:{derived_tier}")

        support_eligible = (
            derived_tier == "extracted"
            and endpoints_valid
            and span_bound
            and not is_self_loop
            and not cross_run
            and edge_fresh
            and e["edge_seal"] is not None
            and not dig_deg
            and ek in ALLOWED_EDGE_KINDS
        )
        in_review_queue = derived_tier == "ambiguous"
        if in_review_queue:
            review_queue.append(
                {
                    "edge_id": red_eid,
                    "source_node_id": red_src,
                    "target_node_id": red_tgt,
                    "edge_kind": ek,
                    "extraction_method": method or "unknown",
                    "reason": amb_reason or "ambiguous_edge",
                    "confidence_bps": conf,
                    "candidate_count": cand,
                    "status": "pending_human_review",
                    "excluded_from_support": True,
                    "absence_claimable": False,
                }
            )

        if not is_rat_edge and not is_self_loop:
            for endpoint_id in (src_id, tgt_id):
                if endpoint_id in nodes_by_id:
                    if derived_tier == "extracted":
                        deg_extracted[endpoint_id] += 1
                    elif derived_tier == "inferred":
                        deg_inferred[endpoint_id] += 1
                    elif derived_tier == "ambiguous":
                        deg_ambiguous[endpoint_id] += 1
                    else:
                        deg_unknown[endpoint_id] += 1

        edge_audits.append(
            {
                "edge_id": red_eid,
                "source_node_id": red_src,
                "target_node_id": red_tgt,
                "edge_kind": ek,
                "extraction_method": method,
                "parser_kind": parser_kind,
                "derived_tier": derived_tier,
                "claimed_tier": claimed_tier,
                "support_eligible": support_eligible,
                "in_review_queue": in_review_queue,
                "endpoints_valid": endpoints_valid,
                "is_rationale_edge": is_rat_edge,
                "is_self_loop": is_self_loop,
                "source_span_present": span_ok,
                "source_span_bound": span_bound,
                "evidence_digest_present": dig_ok,
                "confidence_bps": conf,
                "candidate_count": cand,
                "absence_claimable": False,
            }
        )

    # 4. Rationale audits (unlinked rationales counted honestly).
    rationale_audits: list[dict[str, Any]] = []
    unlinked_rationale_count = 0
    for rid_tok in sorted(rats_by_id.keys()):
        r = rats_by_id[rid_tok]
        if not r["linked_by_edge"]:
            unlinked_rationale_count += 1
            reasons.append("unlinked_rationale_node")
        rationale_audits.append(
            {
                "rationale_id": r["red_rationale_id"],
                "target_node_id": r["red_target_node_id"],
                "rationale_kind": r["rationale_kind"],
                "target_exists": r["target_node_id"] in nodes_by_id,
                "linked_by_edge": r["linked_by_edge"],
                "text_valid": r["txt_valid"],
                "evidence_digest_present": r["dig_valid"],
                "absence_claimable": False,
            }
        )

    # 5. Denominator & completeness-shape checks.
    unique_edge_count = len(edge_audits)
    if not nodes_by_id:
        missing_gate_count += 1
        reasons.append("missing_nodes")
    if not edge_audits:
        missing_gate_count += 1
        reasons.append("missing_edges")

    if decl_total is not None:
        if decl_total == 0:
            reasons.append("declared_total_edges_zero")
            contradictions.append("declared_total_edges_zero")
        elif decl_total != unique_edge_count:
            refusals.append(
                "subset_presented_whole_refused"
                if (_is_whole_scope(eff_scope) and unique_edge_count < decl_total)
                else "denominator_mismatch_refused"
            )
            contradictions.append(f"declared_total_edges_mismatch:{decl_total}!={unique_edge_count}")
    else:
        missing_gate_count += 1
        reasons.append("missing_declared_total_edges")
        if _is_whole_scope(eff_scope):
            contradictions.append("whole_scope_missing_edges_denominator")

    extracted_edge_count = sum(1 for ea in edge_audits if ea["derived_tier"] == "extracted")
    inferred_edge_count = sum(1 for ea in edge_audits if ea["derived_tier"] == "inferred")
    ambiguous_edge_count = sum(1 for ea in edge_audits if ea["derived_tier"] == "ambiguous")
    unknown_edge_count = sum(1 for ea in edge_audits if ea["derived_tier"] == "unknown")
    review_queue_count = len(review_queue)

    # 6. Derived node audits, god-node report, surprising-connection report (absence false).
    god_threshold = eff_policy["god_node_degree_threshold"]
    node_audits: list[dict[str, Any]] = []
    god_nodes: list[dict[str, Any]] = []
    god_id_set: set[str] = set()
    for nid in sorted(nodes_by_id.keys()):
        n = nodes_by_id[nid]
        is_god = deg_extracted[nid] >= god_threshold
        if is_god:
            god_id_set.add(nid)
            god_nodes.append(
                {
                    "node_id": n["red_node_id"],
                    "node_kind": n["node_kind"],
                    "extracted_degree": deg_extracted[nid],
                    "inferred_degree": deg_inferred[nid],
                    "ambiguous_degree": deg_ambiguous[nid],
                    "threshold": god_threshold,
                    "absence_claimable": False,
                }
            )
        node_audits.append(
            {
                "node_id": n["red_node_id"],
                "node_kind": n["node_kind"],
                "node_label": n["red_node_label"],
                "extracted_degree": deg_extracted[nid],
                "inferred_degree": deg_inferred[nid],
                "ambiguous_degree": deg_ambiguous[nid],
                "unknown_degree": deg_unknown[nid],
                "rationale_link_count": rat_link_counts.get(nid, 0),
                "is_god_node": is_god,
                "absence_claimable": False,
            }
        )

    surprising_connections: list[dict[str, Any]] = []
    for ea in edge_audits:
        if ea["is_rationale_edge"] or not ea["endpoints_valid"]:
            continue
        src_n = next((n for n in nodes_by_id.values() if n["red_node_id"] == ea["source_node_id"]), None)
        tgt_n = next((n for n in nodes_by_id.values() if n["red_node_id"] == ea["target_node_id"]), None)
        if src_n is None or tgt_n is None:
            continue
        s_reasons: list[str] = []
        if src_n["node_kind"] != tgt_n["node_kind"]:
            s_reasons.append(f"cross_kind_edge:{src_n['node_kind']}->{tgt_n['node_kind']}")
        if ea["derived_tier"] in ("inferred", "ambiguous") and (
            src_n["node_id"] in god_id_set or tgt_n["node_id"] in god_id_set
        ):
            s_reasons.append(f"non_extracted_edge_touches_god_node:{ea['derived_tier']}")
        if s_reasons:
            surprising_connections.append(
                {
                    "edge_id": ea["edge_id"],
                    "source_node_id": ea["source_node_id"],
                    "target_node_id": ea["target_node_id"],
                    "source_kind": src_n["node_kind"],
                    "target_kind": tgt_n["node_kind"],
                    "derived_tier": ea["derived_tier"],
                    "reasons": sorted(s_reasons),
                    "excluded_from_support": not ea["support_eligible"],
                    "absence_claimable": False,
                }
            )

    refusals_sorted = sorted(set(refusals))
    missing_core = eff_rid is None or eff_surf is None or eff_node is None or as_of_dt is None

    if refusals_sorted:
        verdict = "blocked_provenance_violation"
        claim_blocked = True
        partial = True
        promotion_eligible = False
        # Prevent consumers from treating sub-edges inside a blocked run as verified support.
        for ea in edge_audits:
            ea["support_eligible"] = False
        for sc in surprising_connections:
            sc["excluded_from_support"] = True
    elif (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or unlinked_rationale_count > 0
        or not nodes_by_id
        or not edge_audits
        or unknown_edge_count > 0
        or decl_total is None
        or decl_total == 0
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif inferred_edge_count > 0 or ambiguous_edge_count > 0:
        verdict = "partial_inferred_or_ambiguous"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    else:
        verdict = "complete_extracted_verified"
        claim_blocked = False
        partial = False
        promotion_eligible = True

    support_edge_count = sum(1 for ea in edge_audits if ea["support_eligible"])

    if eff_lbl is not None:
        nl = _norm_key(eff_lbl)
        if nl in FAVOURABLE_LABELS and verdict != "complete_extracted_verified":
            contradictions.append(f"favourable_label_{nl}_contradicts_{verdict}")
        if nl == "extracted" and (inferred_edge_count > 0 or ambiguous_edge_count > 0 or unknown_edge_count > 0):
            contradictions.append("extracted_label_cannot_upgrade_mixed_tier_graph")

    denom = {
        "node_count": len(nodes_by_id),
        "duplicate_node_count": duplicate_node_count,
        "rationale_node_count": len(rats_by_id),
        "duplicate_rationale_node_count": duplicate_rationale_node_count,
        "unlinked_rationale_count": unlinked_rationale_count,
        "edge_record_count": len(norm_edges),
        "unique_edge_count": unique_edge_count,
        "duplicate_edge_count": duplicate_edge_count,
        "duplicate_semantic_edge_count": duplicate_semantic_edge_count,
        "self_loop_edge_count": self_loop_edge_count,
        "declared_total_edges": decl_total if decl_total is not None else 0,
        "extracted_edge_count": extracted_edge_count,
        "inferred_edge_count": inferred_edge_count,
        "ambiguous_edge_count": ambiguous_edge_count,
        "unknown_edge_count": unknown_edge_count,
        "support_edge_count": support_edge_count,
        "review_queue_count": review_queue_count,
        "god_node_count": len(god_nodes),
        "surprising_connection_count": len(surprising_connections),
        "stale_record_count": stale_record_count,
        "future_record_count": future_record_count,
        "unsealed_record_count": unsealed_record_count,
        "missing_gate_count": missing_gate_count,
    }

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveats_sorted = sorted(set(caveats))

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="edge_provenance_tiers",
        candidate_verdict=verdict,
        records={"nodes": nodes, "rationale_nodes": rationale_nodes, "edges": edges},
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
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "promotion_eligible": promotion_eligible,
        "is_stale": is_stale,
        "node_audits": node_audits,
        "rationale_audits": rationale_audits,
        "edge_audits": edge_audits,
        "review_queue": review_queue,
        "god_node_report": {
            "threshold": god_threshold,
            "god_node_count": len(god_nodes),
            "nodes": god_nodes,
            "absence_claimable": False,
        },
        "surprising_connection_report": {
            "surprising_connection_count": len(surprising_connections),
            "connections": surprising_connections,
            "absence_claimable": False,
        },
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "declared_total_edges": decl_total,
        "refusals": refusals_sorted,
        "reasons": reasons_sorted,
        "contradictions": contradictions_sorted,
        "caveats": caveats_sorted,
        "label_contradicts_shape": bool(contradictions_sorted),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(PROVENANCE_LIMITATIONS),
        "offline_records_only": True,
        "manifest_parsed_never_executed": True,
        "live_parser_or_llm_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise EdgeProvenanceFailure("type_error", "report must be a mapping")
    unk = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unk:
        raise EdgeProvenanceFailure("unknown_key", f"Unknown key(s) in report: {unk}")
    miss = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if miss:
        raise EdgeProvenanceFailure("missing_report_fields", f"Evaluation report missing field(s): {miss}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise EdgeProvenanceFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "live_parser_or_llm_executed"):
        if report[must_false] is not False:
            raise EdgeProvenanceFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "offline_records_only",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise EdgeProvenanceFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise EdgeProvenanceFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise EdgeProvenanceFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise EdgeProvenanceFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise EdgeProvenanceFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise EdgeProvenanceFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise EdgeProvenanceFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise EdgeProvenanceFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise EdgeProvenanceFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise EdgeProvenanceFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    for bf in ("claim_blocked", "partial", "promotion_eligible", "is_stale", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise EdgeProvenanceFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise EdgeProvenanceFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES and report["surface"] != "unknown":
        raise EdgeProvenanceFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise EdgeProvenanceFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise EdgeProvenanceFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)

    na_list = report["node_audits"]
    ra_list = report["rationale_audits"]
    ea_list = report["edge_audits"]
    rq_list = report["review_queue"]
    if not all(isinstance(x, list) for x in (na_list, ra_list, ea_list, rq_list)):
        raise EdgeProvenanceFailure("type_error", "audit/review collections must be lists")

    for na in na_list:
        if not isinstance(na, Mapping) or set(na.keys()) != REQUIRED_NODE_AUDIT_KEYS:
            raise EdgeProvenanceFailure("missing_report_fields", "node_audit missing/unknown keys")
        if na["absence_claimable"] is not False:
            raise EdgeProvenanceFailure("invariant_violation", "node_audit.absence_claimable must be false")

    r_unlinked = 0
    for ra in ra_list:
        if not isinstance(ra, Mapping) or set(ra.keys()) != REQUIRED_RATIONALE_AUDIT_KEYS:
            raise EdgeProvenanceFailure("missing_report_fields", "rationale_audit missing/unknown keys")
        if ra["absence_claimable"] is not False:
            raise EdgeProvenanceFailure("invariant_violation", "rationale_audit.absence_claimable must be false")
        if ra["linked_by_edge"] is False:
            r_unlinked += 1

    e_ext = e_inf = e_amb = e_unk = e_sup = e_rq = e_self = 0
    for ea in ea_list:
        if not isinstance(ea, Mapping) or set(ea.keys()) != REQUIRED_EDGE_AUDIT_KEYS:
            raise EdgeProvenanceFailure("missing_report_fields", "edge_audit missing/unknown keys")
        if ea["absence_claimable"] is not False:
            raise EdgeProvenanceFailure("invariant_violation", "edge_audit.absence_claimable must be false")
        if ea["is_self_loop"] is True:
            e_self += 1
        dt = ea["derived_tier"]
        if dt not in VALID_DERIVED_TIERS:
            raise EdgeProvenanceFailure("invalid_tier", f"Invalid derived_tier: {dt!r}")
        if dt == "extracted":
            e_ext += 1
        elif dt == "inferred":
            e_inf += 1
        elif dt == "ambiguous":
            e_amb += 1
        else:
            e_unk += 1
        if ea["support_eligible"] is True:
            if dt != "extracted" or ea["source_span_bound"] is not True or ea["is_self_loop"] is not False:
                raise EdgeProvenanceFailure("invariant_violation", "non-extracted, unbound-span, or self-loop edge cannot be support_eligible")
            e_sup += 1
        if ea["in_review_queue"] is True:
            if dt != "ambiguous" or ea["support_eligible"] is True:
                raise EdgeProvenanceFailure("invariant_violation", "review_queue edge must be ambiguous and excluded from support")
            e_rq += 1
        elif dt == "ambiguous":
            raise EdgeProvenanceFailure("invariant_violation", "ambiguous edge must be in_review_queue")

    for item in rq_list:
        if not isinstance(item, Mapping) or set(item.keys()) != REQUIRED_REVIEW_ITEM_KEYS:
            raise EdgeProvenanceFailure("missing_report_fields", "review_queue item missing/unknown keys")
        if item["absence_claimable"] is not False or item["excluded_from_support"] is not True:
            raise EdgeProvenanceFailure("invariant_violation", "review_queue invariants violated")

    gn_rep = report["god_node_report"]
    sc_rep = report["surprising_connection_report"]
    if not isinstance(gn_rep, Mapping) or gn_rep.get("absence_claimable") is not False:
        raise EdgeProvenanceFailure("invariant_violation", "god_node_report.absence_claimable must be false")
    if not isinstance(sc_rep, Mapping) or sc_rep.get("absence_claimable") is not False:
        raise EdgeProvenanceFailure("invariant_violation", "surprising_connection_report.absence_claimable must be false")
    gn_nodes = gn_rep.get("nodes")
    sc_conns = sc_rep.get("connections")
    if not isinstance(gn_nodes, list) or not isinstance(sc_conns, list):
        raise EdgeProvenanceFailure("type_error", "god_node/surprising_connection collections must be lists")
    for g in gn_nodes:
        if not isinstance(g, Mapping) or set(g.keys()) != REQUIRED_GOD_NODE_KEYS or g["absence_claimable"] is not False:
            raise EdgeProvenanceFailure("invariant_violation", "god_node item invariants violated")
    for s in sc_conns:
        if not isinstance(s, Mapping) or set(s.keys()) != REQUIRED_SURPRISING_KEYS or s["absence_claimable"] is not False:
            raise EdgeProvenanceFailure("invariant_violation", "surprising_connection item invariants violated")

    if len(na_list) != denom["node_count"]:
        raise EdgeProvenanceFailure("rederivation_mismatch", "node_audits disagrees with node_count")
    if len(ra_list) != denom["rationale_node_count"] or r_unlinked != denom["unlinked_rationale_count"]:
        raise EdgeProvenanceFailure("rederivation_mismatch", "rationale_audits disagrees with denominator")
    if len(ea_list) != denom["unique_edge_count"]:
        raise EdgeProvenanceFailure("rederivation_mismatch", "edge_audits disagrees with unique_edge_count")
    if (
        denom["unique_edge_count"]
        + denom["duplicate_edge_count"]
        + denom["duplicate_semantic_edge_count"]
        != denom["edge_record_count"]
    ):
        raise EdgeProvenanceFailure("rederivation_mismatch", "edge_record_count disagrees with unique + duplicate + semantic duplicate")
    if e_self != denom["self_loop_edge_count"]:
        raise EdgeProvenanceFailure("rederivation_mismatch", "self_loop_edge_count disagrees with edge_audits")
    if (e_ext, e_inf, e_amb, e_unk, e_sup) != (
        denom["extracted_edge_count"],
        denom["inferred_edge_count"],
        denom["ambiguous_edge_count"],
        denom["unknown_edge_count"],
        denom["support_edge_count"],
    ):
        raise EdgeProvenanceFailure("rederivation_mismatch", "tier/support counts disagree with edge_audits")
    if len(rq_list) != denom["review_queue_count"] or e_rq != denom["review_queue_count"] or e_amb != denom["review_queue_count"]:
        raise EdgeProvenanceFailure("rederivation_mismatch", "review_queue_count disagrees with ambiguous edges")
    if len(gn_nodes) != denom["god_node_count"] or gn_rep.get("god_node_count") != denom["god_node_count"]:
        raise EdgeProvenanceFailure("rederivation_mismatch", "god_node_count disagrees with god_node_report")
    if len(sc_conns) != denom["surprising_connection_count"] or sc_rep.get("surprising_connection_count") != denom["surprising_connection_count"]:
        raise EdgeProvenanceFailure("rederivation_mismatch", "surprising_connection_count disagrees with report")
    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise EdgeProvenanceFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    leaks = _scan_report_for_unmasked_identifiers(report)
    if leaks:
        raise EdgeProvenanceFailure("unmasked_identifier_leak", f"Unmasked identifier(s) in report: {leaks}")

    if verdict == "complete_extracted_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["promotion_eligible"] is not True
            or report["is_stale"] is not False
            or report["surface"] not in VALID_SURFACES
            or report["as_of_utc"] is None
            or report["refusals"]
            or report["declared_total_edges"] is None
            or report["declared_total_edges"] <= 0
            or report["declared_total_edges"] != denom["unique_edge_count"]
            or denom["extracted_edge_count"] != denom["unique_edge_count"]
            or denom["support_edge_count"] != denom["unique_edge_count"]
            or denom["inferred_edge_count"] > 0
            or denom["ambiguous_edge_count"] > 0
            or denom["unknown_edge_count"] > 0
            or denom["review_queue_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["unlinked_rationale_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["future_record_count"] > 0
            or denom["duplicate_semantic_edge_count"] > 0
            or denom["self_loop_edge_count"] > 0
            or not na_list
            or not ea_list
        ):
            raise EdgeProvenanceFailure("rederivation_mismatch", "complete_extracted_verified invariants violated")
    else:
        if report["claim_blocked"] is not True or report["partial"] is not True or report["promotion_eligible"] is not False:
            raise EdgeProvenanceFailure(
                "rederivation_mismatch",
                f"verdict {verdict!r} must set claim_blocked=true, partial=true, promotion_eligible=false",
            )
        if verdict == "partial_inferred_or_ambiguous":
            if (
                denom["inferred_edge_count"] + denom["ambiguous_edge_count"] <= 0
                or denom["unknown_edge_count"] > 0
                or report["refusals"]
                or denom["unsealed_record_count"] > 0
                or denom["unlinked_rationale_count"] > 0
                or denom["missing_gate_count"] > 0
                or report["declared_total_edges"] is None
                or report["declared_total_edges"] <= 0
                or report["declared_total_edges"] != denom["unique_edge_count"]
            ):
                raise EdgeProvenanceFailure("rederivation_mismatch", "partial_inferred_or_ambiguous invariants violated")
        if verdict == "blocked_provenance_violation":
            if denom["support_edge_count"] != 0 or any(ea["support_eligible"] is True for ea in ea_list):
                raise EdgeProvenanceFailure(
                    "rederivation_mismatch", "blocked_provenance_violation cannot retain support_eligible edges"
                )


def verify_edge_provenance(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    nodes: Sequence[Mapping[str, Any]] | None = None,
    rationale_nodes: Sequence[Mapping[str, Any]] | None = None,
    edges: Sequence[Mapping[str, Any]] | None = None,
    declared_total_edges: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, internal cross-checks, and source re-derivation when source records are supplied."""
    _verify_report_internal_consistency(report)
    if nodes is None and rationale_nodes is None and edges is None:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise EdgeProvenanceFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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
    expected = evaluate_edge_provenance(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        nodes=nodes,
        rationale_nodes=rationale_nodes,
        edges=edges,
        declared_total_edges=(
            declared_total_edges if declared_total_edges is not None else report["declared_total_edges"]
        ),
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise EdgeProvenanceFailure(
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
            raise EdgeProvenanceFailure("type_error", "verify_source must be a mapping")
        v = verify_edge_provenance(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_edge_provenance_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples verbatim."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"edge_provenance:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "ept_run_id", str(report["run_id"]))
    _add(subj, "ept_surface", str(report["surface"]))
    _add(subj, "ept_verdict", str(report["verdict"]))
    _add(subj, "ept_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "ept_partial", str(bool(report["partial"])).lower())
    _add(subj, "ept_promotion_eligible", str(bool(report["promotion_eligible"])).lower())
    _add(subj, "ept_live_parser_or_llm_executed", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"ept_{k}", str(d[k]))
    for ea in report["edge_audits"]:
        esj = f"{subj}:edge:{ea['edge_id']}"
        _add(esj, "ept_derived_tier", str(ea["derived_tier"]))
        _add(esj, "ept_support_eligible", str(bool(ea["support_eligible"])).lower())
        _add(esj, "ept_in_review_queue", str(bool(ea["in_review_queue"])).lower())
        _add(esj, "ept_edge_absence_claimable", "false")
    for ra in report["rationale_audits"]:
        rsj = f"{subj}:rationale:{ra['rationale_id']}"
        _add(rsj, "ept_rationale_target", str(ra["target_node_id"]))
        _add(rsj, "ept_rationale_linked_by_edge", str(bool(ra["linked_by_edge"])).lower())
        _add(rsj, "ept_rationale_absence_claimable", "false")
    for g in report["god_node_report"]["nodes"]:
        _add(subj, "ept_god_node", str(g["node_id"]))
    _add(subj, "ept_god_node_absence_claimable", "false")
    for sc in report["surprising_connection_report"]["connections"]:
        _add(subj, "ept_surprising_edge", str(sc["edge_id"]))
    _add(subj, "ept_surprising_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "ept_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "ept_contradiction", str(c))
    _add(subj, "ept_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "ept_export_verification", export_verification)
    _add(subj, "ept_absence_claimable", "false")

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
        "promotion_eligible": report["promotion_eligible"],
        "is_stale": report["is_stale"],
        "node_audits": list(report["node_audits"]),
        "rationale_audits": list(report["rationale_audits"]),
        "edge_audits": list(report["edge_audits"]),
        "review_queue": list(report["review_queue"]),
        "god_node_report": dict(report["god_node_report"]),
        "surprising_connection_report": dict(report["surprising_connection_report"]),
        "denominator": dict(report["denominator"]),
        "refusals": list(report["refusals"]),
        "contradictions": list(report["contradictions"]),
        "caveats": list(report["caveats"]),
        "export_verification": export_verification,
        "source_binding_verified": export_verification == "source_rederived",
        "live_parser_or_llm_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="portal_hub", verify_source=verify_source)
    proj["promotion_gate_passed"] = report["verdict"] == "complete_extracted_verified" and report["promotion_eligible"]
    proj["has_provenance_block"] = report["verdict"] == "blocked_provenance_violation"
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="model_gateway", verify_source=verify_source)
    proj["safe_to_claim_extracted_only"] = report["verdict"] == "complete_extracted_verified" and not report["claim_blocked"]
    proj["must_disclose_inferred_or_ambiguous"] = (
        report["denominator"]["inferred_edge_count"] > 0
        or report["denominator"]["ambiguous_edge_count"] > 0
        or report["denominator"]["unknown_edge_count"] > 0
    )
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["extracted_edge_count"] = report["denominator"]["extracted_edge_count"]
    proj["inferred_edge_count"] = report["denominator"]["inferred_edge_count"]
    proj["ambiguous_edge_count"] = report["denominator"]["ambiguous_edge_count"]
    proj["support_edge_count"] = report["denominator"]["support_edge_count"]
    proj["review_queue_count"] = report["denominator"]["review_queue_count"]
    proj["god_node_count"] = report["denominator"]["god_node_count"]
    proj["surprising_connection_count"] = report["denominator"]["surprising_connection_count"]
    return proj
