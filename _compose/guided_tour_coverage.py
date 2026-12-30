"""Skills2 #7 — Dependency-ordered guided tour coverage + diff-impact reader.

Pure-stdlib offline evaluator over a single canonical graph artifact. Thin
readers (guided tour, domain view, diff-impact blast radius) read strictly from
that canonical graph artifact and never re-analyse raw source trees. Concept
mined from Understand Anything (``skills2-mining-2026-12-27.md`` #7); original
implementation, zero external code/text copied, zero new dependencies,
manifests parsed strictly as inert JSON and never executed.

Core invariants:
- **Single canonical graph artifact**: ``artifact_digest`` hashes the canonical
  nodes and edges. Every tour step, diff request, and reader verdict is bound
  to that ``artifact_digest``; mismatches refuse as
  ``artifact_digest_mismatch_refused``.
- **Edge provenance tiers (reuses Skills2 #2 vocabulary)**: every dependency
  edge tier (``extracted`` / ``inferred`` / ``ambiguous`` / ``unknown``) is
  derived from extraction method shape, parser kind, span, non-degenerate
  ``sha256:`` digest, candidate count, and confidence floor. Label upgrades
  refuse as ``tier_upgrade_refused``.
- **Dependency-ordered guided tour & honest coverage**: tour steps carry
  explicit ``order_index`` and ``dependency_edge_ids`` verified against the
  canonical graph. ``coverage_denominator`` equals ALL in-scope nodes; omitted
  and unknown nodes are explicitly named and never implied covered.
- **Stale node = unknown step**: any node whose ``source_digest`` is missing or
  disagrees with ``current_source_digest`` yields ``step_status="unknown_stale"``
  and counts in ``unknown_node_ids`` / ``unknown_step_count``, never covered.
- **Derived domain view & diff-impact blast radius**: domain coverage summaries
  and reverse-dependency diff-impact sets derive strictly from the canonical
  graph edges (bounded by ``max_impact_depth``). ``ambiguous`` and ``unknown``
  impact nodes are listed separately (``ambiguous_impact_set``,
  ``unknown_impact_set``) and never merged silently into confirmed impact.
- **Policy floors**: unknown keys at every level block; ``null`` policy
  resolves strictly to bounded ``DEFAULT_POLICY``; strict types throughout.
- **Unkeyed SHA-256 seals** (``gtcpl:``, ``gtcga:``, ``gtcst:``, ``gtcdf:``,
  ``gtcev:``): tamper-evident checksums, declared as recorded claims not
  attestation. Verifier, KG export, and projections re-derive verdicts/counts
  when source records are supplied and reject supplied/re-sealed disagreements.
- **Absence never claimable**: ``absence_claimable: false`` on every record,
  step audit, domain view, impact entry, report, projection, and KG triple.
  Unknown is never safe, absent, unrestricted, or complete.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "guided_tour_coverage.policy/1"
GRAPH_ARTIFACT_SCHEMA = "guided_tour_coverage.graph_artifact/1"
TOUR_STEP_SCHEMA = "guided_tour_coverage.tour_step/1"
DIFF_REQUEST_SCHEMA = "guided_tour_coverage.diff_request/1"
EVALUATION_SCHEMA = "guided_tour_coverage.evaluation/1"
KG_TRIPLES_SCHEMA = "guided_tour_coverage.kg_triples/1"

POLICY_SEAL_PREFIX = "gtcpl:"
GRAPH_SEAL_PREFIX = "gtcga:"
STEP_SEAL_PREFIX = "gtcst:"
DIFF_SEAL_PREFIX = "gtcdf:"
EVAL_SEAL_PREFIX = "gtcev:"
DIGEST_PREFIX = "sha256:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_ide_tour_player",
    "live_git_diff_hook",
    "live_repo_watcher",
    "live_cloud_graph_reader",
)

DERIVED_TIERS: tuple[str, ...] = ("extracted", "inferred", "ambiguous", "unknown")
TIER_RANK: dict[str, int] = {
    "unknown": 0,
    "ambiguous": 1,
    "inferred": 2,
    "extracted": 3,
}

VERDICTS: tuple[str, ...] = (
    "complete_tour_verified",
    "partial_tour_gaps",
    "unknown_incomplete",
    "blocked_tour_violation",
)

ALLOWED_RELATIONS: frozenset[str] = frozenset(
    {"depends_on", "imports", "calls", "reads", "configures", "tests"}
)
EXTRACTED_METHODS: frozenset[str] = frozenset(
    {"ast_import", "ast_call", "schema_fk", "manifest_ref", "config_bind", "test_target"}
)
INFERRED_METHODS: frozenset[str] = frozenset(
    {"semantic_similarity", "naming_heuristic", "doc_mention", "cochange_heuristic"}
)
AMBIGUOUS_METHODS: frozenset[str] = frozenset(
    {"multi_candidate_resolve", "dynamic_dispatch", "reflection_hint", "unresolved_alias"}
)
ALLOWED_PARSER_KINDS: frozenset[str] = frozenset(
    {"deterministic_parser", "semantic_heuristic", "manual_hint"}
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "complete",
        "verified",
        "safe",
        "full_coverage",
        "all_covered",
        "no_impact",
        "zero_blast_radius",
        "zero_impact",
        "approved",
        "pass",
        "ok",
        "production_ready",
    }
)
ZERO_IMPACT_LABELS: frozenset[str] = frozenset({"no_impact", "zero_blast_radius", "zero_impact"})

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Offline records and synthetic fixtures only; live_ide_tour_player, live_git_diff_hook, live_repo_watcher, and live_cloud_graph_reader are de-scoped pending a separate bounds decision.",
    "Unkeyed SHA-256 seals (gtcpl:/gtcga:/gtcst:/gtcdf:/gtcev:) provide tamper-evidence against accidental edits, not keyed cryptographic attestation or runtime origin proof.",
    "Records are recorded claims derived from a canonical graph artifact snapshot, not live filesystem probes or AST re-parsing.",
    "Thin readers do not re-analyse source trees; stale or missing source digests downgrade affected tour steps to unknown_stale instead of inferring freshness.",
    "No-source verification/export validates seal and internal summary-to-record cross-checks only (seal_and_shape_only_not_source_rederived); full source re-derivation requires raw graph_artifact, tour_steps, and diff_request.",
    "Manifests are parsed as inert JSON with strict type/duplicate-key/non-finite checks and are never executed.",
)

MAX_FUTURE_SKEW_SECONDS = 300
MAX_SUMMARY_LEN = 512
MAX_SPAN_LEN = 256
MAX_NODES_HARD = 512
MAX_EDGES_HARD = 2048
MAX_STEPS_HARD = 512
MAX_CHANGED_HARD = 256
MAX_DEPTH_HARD = 32
MAX_STALENESS_HARD = 604_800
MIN_STALENESS_FLOOR = 60
EXTRACTED_MIN_CONFIDENCE_BPS = 9000
INFERRED_MIN_CONFIDENCE_BPS = 6000

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_stale_nodes_covered",
    "allow_omitted_nodes_implied",
    "allow_dependency_order_skip",
    "allow_tier_upgrade",
    "allow_reanalysis_by_reader",
    "allow_trust_supplied_counts",
    "allow_skip_seal_verification",
    "allow_unverified_complete",
    "allow_live_surface_probe",
)

POLICY_BOUND_KEYS: tuple[str, ...] = (
    "max_nodes",
    "max_edges",
    "max_steps",
    "max_changed_nodes",
    "max_impact_depth",
    "max_staleness_seconds",
    "min_tour_coverage_bps",
)

ALLOWED_POLICY_KEYS: frozenset[str] = (
    frozenset({"schema"}) | frozenset(POLICY_FLOOR_FLAG_KEYS) | frozenset(POLICY_BOUND_KEYS)
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_stale_nodes_covered": False,
    "allow_omitted_nodes_implied": False,
    "allow_dependency_order_skip": False,
    "allow_tier_upgrade": False,
    "allow_reanalysis_by_reader": False,
    "allow_trust_supplied_counts": False,
    "allow_skip_seal_verification": False,
    "allow_unverified_complete": False,
    "allow_live_surface_probe": False,
    "max_nodes": 256,
    "max_edges": 1024,
    "max_steps": 256,
    "max_changed_nodes": 128,
    "max_impact_depth": 8,
    "max_staleness_seconds": 86_400,
    "min_tour_coverage_bps": 10000,
}

REQUIRED_NODE_KEYS: frozenset[str] = frozenset(
    {
        "node_id",
        "domain",
        "in_scope",
        "source_digest",
        "current_source_digest",
        "summary",
    }
)
REQUIRED_EDGE_KEYS: frozenset[str] = frozenset(
    {
        "edge_id",
        "from_node",
        "to_node",
        "relation",
        "extraction_method",
        "parser_kind",
        "source_span",
        "evidence_digest",
        "candidate_count",
        "confidence_bps",
    }
)
OPTIONAL_EDGE_KEYS: frozenset[str] = frozenset({"declared_tier"})
ALLOWED_EDGE_KEYS: frozenset[str] = REQUIRED_EDGE_KEYS | OPTIONAL_EDGE_KEYS

REQUIRED_GRAPH_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "artifact_id",
        "run_id",
        "recorded_at_utc",
        "nodes",
        "edges",
        "artifact_digest",
        "graph_seal",
    }
)

REQUIRED_STEP_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "step_id",
        "run_id",
        "artifact_digest",
        "order_index",
        "node_id",
        "dependency_edge_ids",
        "step_summary",
        "reanalysis_performed",
        "recorded_at_utc",
        "step_seal",
    }
)

REQUIRED_DIFF_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "diff_id",
        "run_id",
        "artifact_digest",
        "changed_node_ids",
        "reanalysis_performed",
        "recorded_at_utc",
        "diff_seal",
    }
)
OPTIONAL_DIFF_KEYS: frozenset[str] = frozenset(
    {
        "declared_impact_count",
        "declared_ambiguous_count",
        "declared_covered_count",
        "declared_covered_node_ids",
        "declared_label",
    }
)
ALLOWED_DIFF_KEYS: frozenset[str] = REQUIRED_DIFF_KEYS | OPTIONAL_DIFF_KEYS

REQUIRED_STEP_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "step_id",
        "node_id",
        "domain",
        "order_index",
        "in_scope",
        "step_status",
        "is_stale",
        "artifact_bound",
        "dependency_edge_ids",
        "missing_dependency_nodes",
        "ungrounded_dependency_edge_ids",
        "reanalysis_performed",
        "absence_claimable",
    }
)

REQUIRED_DOMAIN_VIEW_KEYS: frozenset[str] = frozenset(
    {
        "domain",
        "in_scope_node_count",
        "covered_node_count",
        "omitted_node_count",
        "unknown_node_count",
        "out_of_scope_node_count",
        "coverage_bps",
        "domain_complete",
        "absence_claimable",
    }
)

REQUIRED_IMPACT_ENTRY_KEYS: frozenset[str] = frozenset(
    {
        "node_id",
        "domain",
        "tier",
        "hop_depth",
        "via_edge_ids",
        "in_scope",
        "is_stale",
        "absence_claimable",
    }
)

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "graph_node_count",
        "scope_node_count",
        "excluded_out_of_scope_node_count",
        "declared_total_nodes",
        "graph_edge_count",
        "duplicate_semantic_edge_count",
        "extracted_edge_count",
        "inferred_edge_count",
        "ambiguous_edge_count",
        "unknown_edge_count",
        "tour_step_count",
        "unique_step_count",
        "duplicate_step_count",
        "covered_node_count",
        "omitted_node_count",
        "unknown_node_count",
        "unknown_step_count",
        "stale_node_count",
        "coverage_bps",
        "dependency_violation_count",
        "changed_node_count",
        "impact_node_count",
        "extracted_impact_count",
        "inferred_impact_count",
        "ambiguous_impact_count",
        "unknown_impact_count",
        "stale_excluded_impact_count",
        "unsealed_record_count",
        "stale_record_count",
        "future_record_count",
        "missing_gate_count",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "as_of_utc",
        "artifact_id",
        "artifact_digest",
        "reader_mode",
        "reanalysis_performed",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "promotion_eligible",
        "is_stale",
        "depth_truncated",
        "step_audits",
        "domain_views",
        "covered_node_ids",
        "omitted_node_ids",
        "unknown_node_ids",
        "excluded_out_of_scope_node_ids",
        "changed_node_ids",
        "stale_changed_node_ids",
        "impact_set",
        "ambiguous_impact_set",
        "unknown_impact_set",
        "denominator",
        "declared_label",
        "declared_scope",
        "declared_total_nodes",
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
        "live_probe_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,95}$")
_SHA256_RE = re.compile(r"^sha256:([0-9a-f]{64})$")
_UTC_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})Z$")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\b")
_UNIX_HOME_RE = re.compile(r"(?:/home/|/Users/)[A-Za-z0-9._-]+(?:/[^\s]*)?")
_WIN_USER_RE = re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+(?:\\[^\s]*)?")
_HOST_TLD_RE = re.compile(r"\b[a-z0-9][a-z0-9-]*\.(?:com|net|org|io|dev|internal|local|lan|xyz)\b", re.IGNORECASE)
_SECRET_TOKEN_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{12,}|AKIA[0-9A-Z]{16})\b")


class GuidedTourCoverageFailure(ValueError):
    """Typed failure for Skills2 #7 guided tour coverage validation, policy, or verification errors."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _norm_key(val: str) -> str:
    return re.sub(r"[\s\-]+", "_", val.strip().lower())


def _is_whole_scope(scope: str | None) -> bool:
    if not scope:
        return False
    norm = _norm_key(scope)
    if norm in {"all_nodes", "full_graph", "full_tour", "full_repo", "full_run", "full_suite", "fleet", "whole", "all"}:
        return True
    return is_fleet_whole_scope(scope)


def _int_bps(num: int, den: int) -> int:
    if den <= 0:
        return 0
    if num >= 0:
        return (num * 10000 + den // 2) // den
    return -((-num * 10000 + den // 2) // den)


def _no_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise GuidedTourCoverageFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_constant(token: str) -> Any:
    raise GuidedTourCoverageFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw_text: str) -> Any:
    if not isinstance(raw_text, str):
        raise GuidedTourCoverageFailure("type_error", "JSON input must be str")
    try:
        return json.loads(raw_text, object_pairs_hook=_no_duplicate_pairs, parse_constant=_reject_constant)
    except GuidedTourCoverageFailure:
        raise
    except (ValueError, TypeError) as exc:
        raise GuidedTourCoverageFailure("invalid_json", f"Invalid JSON: {exc}") from exc


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise GuidedTourCoverageFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int = 0, hi: int | None = 1_000_000) -> int:
    if type(val) is not int:
        raise GuidedTourCoverageFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise GuidedTourCoverageFailure("bound_error", f"{field}={val} below minimum {lo}")
    if hi is not None and val > hi:
        raise GuidedTourCoverageFailure("bound_error", f"{field}={val} exceeds maximum {hi}")
    return val


def _require_opt_int(val: Any, field: str, *, lo: int = 0, hi: int | None = 1_000_000) -> int | None:
    if val is None:
        return None
    return _require_strict_int(val, field, lo=lo, hi=hi)


def _require_clean_id(val: Any, field: str) -> str:
    if type(val) is not str or not _ID_RE.match(val):
        raise GuidedTourCoverageFailure("invalid_id", f"{field} must match clean ID format")
    return val


def _require_text(val: Any, field: str, *, max_len: int = MAX_SUMMARY_LEN, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise GuidedTourCoverageFailure("type_error", f"{field} must be strict str")
    if not allow_empty and not val.strip():
        raise GuidedTourCoverageFailure("empty_text", f"{field} must be non-empty")
    if len(val) > max_len:
        raise GuidedTourCoverageFailure("bound_error", f"{field} exceeds max length {max_len}")
    return val


def _require_opt_text(val: Any, field: str, *, max_len: int = MAX_SUMMARY_LEN) -> str | None:
    if val is None:
        return None
    return _require_text(val, field, max_len=max_len, allow_empty=True)


def _is_valid_non_degenerate_digest(val: Any) -> bool:
    if type(val) is not str:
        return False
    m = _SHA256_RE.match(val)
    if not m:
        return False
    hx = m.group(1)
    # Reject trivial repeated-char / degenerate digests.
    return len(set(hx)) > 2


def _require_opt_digest(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if type(val) is not str or not _SHA256_RE.match(val):
        raise GuidedTourCoverageFailure("invalid_digest", f"{field} must be sha256:<64 hex> or null")
    return val


def _require_id_list(val: Any, field: str, *, max_len: int = MAX_NODES_HARD) -> list[str]:
    if not isinstance(val, list):
        raise GuidedTourCoverageFailure("type_error", f"{field} must be a list of clean IDs")
    if len(val) > max_len:
        raise GuidedTourCoverageFailure("bound_error", f"{field} length {len(val)} exceeds {max_len}")
    return [_require_clean_id(item, f"{field}[{i}]") for i, item in enumerate(val)]


def _redact_text(val: str) -> tuple[str, bool]:
    hit = False

    def _sub(pat: re.Pattern[str], repl: str, text: str) -> str:
        nonlocal hit
        new_text, n = pat.subn(repl, text)
        if n:
            hit = True
        return new_text

    out = _sub(_SECRET_TOKEN_RE, "[REDACTED_SECRET]", val)
    out = _sub(_EMAIL_RE, "[REDACTED_EMAIL]", out)
    out = _sub(_UNIX_HOME_RE, "[REDACTED_PATH]", out)
    out = _sub(_WIN_USER_RE, "[REDACTED_PATH]", out)
    out = _sub(_HOST_TLD_RE, "[REDACTED_HOST]", out)
    return out, hit


def _has_identifier_leak(val: str) -> bool:
    _, hit = _redact_text(val)
    return hit


def parse_iso_utc(val: Any, field: str) -> datetime:
    if type(val) is not str:
        raise GuidedTourCoverageFailure("type_error", f"{field} must be ISO-8601 UTC str")
    m = _UTC_RE.match(val)
    if not m:
        raise GuidedTourCoverageFailure("invalid_timestamp", f"{field} must be YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime(
            int(m.group(1)),
            int(m.group(2)),
            int(m.group(3)),
            int(m.group(4)),
            int(m.group(5)),
            int(m.group(6)),
            tzinfo=timezone.utc,
        )
    except ValueError as exc:
        raise GuidedTourCoverageFailure("invalid_timestamp", f"{field} invalid calendar date: {exc}") from exc


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy resolves to bounded DEFAULT_POLICY."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise GuidedTourCoverageFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise GuidedTourCoverageFailure("unknown_key", f"Unknown key(s) in policy: {unknown}")

    eff = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise GuidedTourCoverageFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise GuidedTourCoverageFailure("invalid_policy_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    for flag in POLICY_FLOOR_FLAG_KEYS:
        if flag in policy:
            raw = policy[flag]
            if raw is None:
                raise GuidedTourCoverageFailure("null_policy_field", f"policy.{flag} cannot be null")
            val = _require_strict_bool(raw, f"policy.{flag}")
            if val is not False:
                raise GuidedTourCoverageFailure("policy_floor_violation", f"policy.{flag} cannot be weakened to true")
            eff[flag] = False

    bounds_spec: dict[str, tuple[int, int]] = {
        "max_nodes": (1, MAX_NODES_HARD),
        "max_edges": (0, MAX_EDGES_HARD),
        "max_steps": (0, MAX_STEPS_HARD),
        "max_changed_nodes": (0, MAX_CHANGED_HARD),
        "max_impact_depth": (1, MAX_DEPTH_HARD),
        "max_staleness_seconds": (MIN_STALENESS_FLOOR, MAX_STALENESS_HARD),
        "min_tour_coverage_bps": (5000, 10000),
    }
    for key, (lo, hi) in bounds_spec.items():
        if key in policy:
            raw = policy[key]
            if raw is None:
                raise GuidedTourCoverageFailure("null_policy_field", f"policy.{key} cannot be null")
            eff[key] = _require_strict_int(raw, f"policy.{key}", lo=lo, hi=hi)
    return eff


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def compute_artifact_digest(artifact: Mapping[str, Any]) -> str:
    body = {k: v for k, v in artifact.items() if k not in {"artifact_digest", "graph_seal"}}
    return DIGEST_PREFIX + _sha256_hex(canonical_json(body))


def compute_graph_seal(artifact: Mapping[str, Any]) -> str:
    body = {k: v for k, v in artifact.items() if k != "graph_seal"}
    return GRAPH_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_step_seal(step: Mapping[str, Any]) -> str:
    body = {k: v for k, v in step.items() if k != "step_seal"}
    return STEP_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_diff_seal(diff_req: Mapping[str, Any]) -> str:
    body = {k: v for k, v in diff_req.items() if k != "diff_seal"}
    return DIFF_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


_PLACEHOLDER_SPANS: frozenset[str] = frozenset(
    {
        "todo",
        "tbd",
        "tbc",
        "fixme",
        "n/a",
        "na",
        "none",
        "null",
        "skip",
        "skipped",
        "placeholder",
        "unknown",
        "lorem",
        "xxx",
        "wip",
        "stub",
        "dummy",
        "temp",
        "fake",
        "pending",
        "later",
        "tbd.",
        "todo:",
    }
)


def _is_valid_source_span(span: Any) -> bool:
    if type(span) is not str:
        return False
    stripped = span.strip()
    if len(stripped) < 3:
        return False
    low = stripped.lower()
    if low in _PLACEHOLDER_SPANS:
        return False
    if re.search(r"\b(?:todo|tbd|tbc|fixme|placeholder|lorem\s+ipsum)\b", low):
        return False
    alnum = [ch for ch in stripped if ch.isalnum()]
    if len(alnum) < 2 or len({ch.lower() for ch in alnum}) < 2:
        return False
    return True


def derive_edge_tier(edge: Mapping[str, Any]) -> str:
    """Derive Skills2 #2 provenance tier strictly from edge shape (labels never upgrade)."""
    method = edge.get("extraction_method")
    parser_kind = edge.get("parser_kind")
    span = edge.get("source_span")
    digest = edge.get("evidence_digest")
    cand_cnt = edge.get("candidate_count")
    conf = edge.get("confidence_bps")

    if method is None or type(method) is not str:
        return "unknown"
    if method in AMBIGUOUS_METHODS:
        return "ambiguous"
    if cand_cnt is not None and type(cand_cnt) is int and cand_cnt > 1:
        return "ambiguous"
    if not _is_valid_non_degenerate_digest(digest):
        return "unknown"

    if method in EXTRACTED_METHODS:
        if parser_kind != "deterministic_parser" or not _is_valid_source_span(span):
            return "unknown"
        if conf is None or type(conf) is not int:
            return "unknown"
        if conf >= EXTRACTED_MIN_CONFIDENCE_BPS:
            return "extracted"
        if conf >= INFERRED_MIN_CONFIDENCE_BPS:
            return "inferred"
        return "ambiguous"

    if method in INFERRED_METHODS:
        if conf is None or type(conf) is not int:
            return "unknown"
        if conf >= INFERRED_MIN_CONFIDENCE_BPS:
            return "inferred"
        return "ambiguous"

    return "unknown"


def _normalize_node_obj(raw: Any, idx: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise GuidedTourCoverageFailure("type_error", f"nodes[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - REQUIRED_NODE_KEYS)
    if unknown:
        raise GuidedTourCoverageFailure("unknown_key", f"Unknown key(s) in nodes[{idx}]: {unknown}")
    missing = sorted(REQUIRED_NODE_KEYS - set(raw.keys()))
    if missing:
        raise GuidedTourCoverageFailure("missing_field", f"nodes[{idx}] missing required field(s): {missing}")
    nid = _require_clean_id(raw["node_id"], f"nodes[{idx}].node_id")
    dom = _require_clean_id(raw["domain"], f"nodes[{idx}].domain")
    in_scope = _require_strict_bool(raw["in_scope"], f"nodes[{idx}].in_scope")
    src_d = _require_opt_digest(raw["source_digest"], f"nodes[{idx}].source_digest")
    cur_d = _require_opt_digest(raw["current_source_digest"], f"nodes[{idx}].current_source_digest")
    summ = _require_text(raw["summary"], f"nodes[{idx}].summary", max_len=MAX_SUMMARY_LEN)
    return {
        "node_id": nid,
        "domain": dom,
        "in_scope": in_scope,
        "source_digest": src_d,
        "current_source_digest": cur_d,
        "summary": summ,
    }


def _normalize_edge_obj(raw: Any, idx: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise GuidedTourCoverageFailure("type_error", f"edges[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_EDGE_KEYS)
    if unknown:
        raise GuidedTourCoverageFailure("unknown_key", f"Unknown key(s) in edges[{idx}]: {unknown}")
    missing = sorted(REQUIRED_EDGE_KEYS - set(raw.keys()))
    if missing:
        raise GuidedTourCoverageFailure("missing_field", f"edges[{idx}] missing required field(s): {missing}")
    eid = _require_clean_id(raw["edge_id"], f"edges[{idx}].edge_id")
    fn = _require_clean_id(raw["from_node"], f"edges[{idx}].from_node")
    tn = _require_clean_id(raw["to_node"], f"edges[{idx}].to_node")
    rel = raw["relation"]
    if type(rel) is not str or rel not in ALLOWED_RELATIONS:
        raise GuidedTourCoverageFailure("invalid_relation", f"edges[{idx}].relation invalid: {rel!r}")
    method = raw["extraction_method"]
    if method is not None and (type(method) is not str or not method.strip()):
        raise GuidedTourCoverageFailure("type_error", f"edges[{idx}].extraction_method must be non-empty str or null")
    pk = raw["parser_kind"]
    if pk is not None and (type(pk) is not str or pk not in ALLOWED_PARSER_KINDS):
        raise GuidedTourCoverageFailure("invalid_parser_kind", f"edges[{idx}].parser_kind invalid: {pk!r}")
    span = _require_opt_text(raw["source_span"], f"edges[{idx}].source_span", max_len=MAX_SPAN_LEN)
    dig = _require_opt_digest(raw["evidence_digest"], f"edges[{idx}].evidence_digest")
    cc = _require_opt_int(raw["candidate_count"], f"edges[{idx}].candidate_count", lo=1, hi=1000)
    conf = _require_opt_int(raw["confidence_bps"], f"edges[{idx}].confidence_bps", lo=0, hi=10000)
    dt = raw.get("declared_tier")
    if dt is not None and (type(dt) is not str or dt not in DERIVED_TIERS):
        raise GuidedTourCoverageFailure("invalid_tier", f"edges[{idx}].declared_tier invalid: {dt!r}")
    out: dict[str, Any] = {
        "edge_id": eid,
        "from_node": fn,
        "to_node": tn,
        "relation": rel,
        "extraction_method": method,
        "parser_kind": pk,
        "source_span": span,
        "evidence_digest": dig,
        "candidate_count": cc,
        "confidence_bps": conf,
    }
    if dt is not None:
        out["declared_tier"] = dt
    return out


def build_graph_artifact(
    *,
    artifact_id: str,
    run_id: str,
    recorded_at_utc: str,
    nodes: Sequence[Mapping[str, Any]],
    edges: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Construct a sealed canonical graph_artifact/1 bound to artifact_digest."""
    aid = _require_clean_id(artifact_id, "graph.artifact_id")
    rid = _require_clean_id(run_id, "graph.run_id")
    parse_iso_utc(recorded_at_utc, "graph.recorded_at_utc")
    if not isinstance(nodes, Sequence) or isinstance(nodes, (str, bytes)):
        raise GuidedTourCoverageFailure("type_error", "graph.nodes must be a sequence")
    if not isinstance(edges, Sequence) or isinstance(edges, (str, bytes)):
        raise GuidedTourCoverageFailure("type_error", "graph.edges must be a sequence")
    norm_nodes = sorted((_normalize_node_obj(n, i) for i, n in enumerate(nodes)), key=lambda x: x["node_id"])
    norm_edges = sorted((_normalize_edge_obj(e, i) for i, e in enumerate(edges)), key=lambda x: x["edge_id"])
    art: dict[str, Any] = {
        "schema": GRAPH_ARTIFACT_SCHEMA,
        "artifact_id": aid,
        "run_id": rid,
        "recorded_at_utc": recorded_at_utc,
        "nodes": norm_nodes,
        "edges": norm_edges,
    }
    art["artifact_digest"] = compute_artifact_digest(art)
    art["graph_seal"] = compute_graph_seal(art)
    return art


def build_tour_step(
    *,
    step_id: str,
    run_id: str,
    artifact_digest: str,
    order_index: int,
    node_id: str,
    dependency_edge_ids: Sequence[str] | None = None,
    step_summary: str,
    reanalysis_performed: bool = False,
    recorded_at_utc: str,
) -> dict[str, Any]:
    """Construct a sealed tour_step/1 bound to a canonical graph artifact_digest."""
    sid = _require_clean_id(step_id, "step.step_id")
    rid = _require_clean_id(run_id, "step.run_id")
    ad = _require_opt_digest(artifact_digest, "step.artifact_digest")
    if ad is None:
        raise GuidedTourCoverageFailure("invalid_digest", "step.artifact_digest cannot be null")
    oi = _require_strict_int(order_index, "step.order_index", lo=1, hi=MAX_STEPS_HARD * 10)
    nid = _require_clean_id(node_id, "step.node_id")
    eids = sorted(set(_require_id_list(list(dependency_edge_ids or []), "step.dependency_edge_ids", max_len=MAX_EDGES_HARD)))
    summ = _require_text(step_summary, "step.step_summary", max_len=MAX_SUMMARY_LEN)
    reanal = _require_strict_bool(reanalysis_performed, "step.reanalysis_performed")
    parse_iso_utc(recorded_at_utc, "step.recorded_at_utc")
    step: dict[str, Any] = {
        "schema": TOUR_STEP_SCHEMA,
        "step_id": sid,
        "run_id": rid,
        "artifact_digest": ad,
        "order_index": oi,
        "node_id": nid,
        "dependency_edge_ids": eids,
        "step_summary": summ,
        "reanalysis_performed": reanal,
        "recorded_at_utc": recorded_at_utc,
    }
    step["step_seal"] = compute_step_seal(step)
    return step


def build_diff_request(
    *,
    diff_id: str,
    run_id: str,
    artifact_digest: str,
    changed_node_ids: Sequence[str],
    reanalysis_performed: bool = False,
    recorded_at_utc: str,
    declared_impact_count: int | None = None,
    declared_ambiguous_count: int | None = None,
    declared_covered_count: int | None = None,
    declared_covered_node_ids: Sequence[str] | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Construct a sealed diff_request/1 bound to a canonical graph artifact_digest."""
    did = _require_clean_id(diff_id, "diff.diff_id")
    rid = _require_clean_id(run_id, "diff.run_id")
    ad = _require_opt_digest(artifact_digest, "diff.artifact_digest")
    if ad is None:
        raise GuidedTourCoverageFailure("invalid_digest", "diff.artifact_digest cannot be null")
    cids = sorted(set(_require_id_list(list(changed_node_ids), "diff.changed_node_ids", max_len=MAX_CHANGED_HARD)))
    reanal = _require_strict_bool(reanalysis_performed, "diff.reanalysis_performed")
    parse_iso_utc(recorded_at_utc, "diff.recorded_at_utc")
    req: dict[str, Any] = {
        "schema": DIFF_REQUEST_SCHEMA,
        "diff_id": did,
        "run_id": rid,
        "artifact_digest": ad,
        "changed_node_ids": cids,
        "reanalysis_performed": reanal,
        "recorded_at_utc": recorded_at_utc,
    }
    if declared_impact_count is not None:
        req["declared_impact_count"] = _require_strict_int(declared_impact_count, "diff.declared_impact_count", lo=0, hi=MAX_NODES_HARD)
    if declared_ambiguous_count is not None:
        req["declared_ambiguous_count"] = _require_strict_int(declared_ambiguous_count, "diff.declared_ambiguous_count", lo=0, hi=MAX_NODES_HARD)
    if declared_covered_count is not None:
        req["declared_covered_count"] = _require_strict_int(declared_covered_count, "diff.declared_covered_count", lo=0, hi=MAX_NODES_HARD)
    if declared_covered_node_ids is not None:
        req["declared_covered_node_ids"] = sorted(
            set(_require_id_list(list(declared_covered_node_ids), "diff.declared_covered_node_ids", max_len=MAX_NODES_HARD))
        )
    if declared_label is not None:
        req["declared_label"] = _require_text(declared_label, "diff.declared_label", max_len=128)
    req["diff_seal"] = compute_diff_seal(req)
    return req


def _validate_graph_artifact(raw: Any, policy: Mapping[str, Any]) -> tuple[dict[str, Any], bool, bool, bool]:
    """Validate graph_artifact strictly. Returns (norm, unsealed, forged_seal, digest_mismatch)."""
    if not isinstance(raw, Mapping):
        raise GuidedTourCoverageFailure("type_error", "graph_artifact must be an object or null")
    unknown = sorted(set(raw.keys()) - REQUIRED_GRAPH_KEYS)
    if unknown:
        raise GuidedTourCoverageFailure("unknown_key", f"Unknown key(s) in graph_artifact: {unknown}")
    missing = sorted(REQUIRED_GRAPH_KEYS - set(raw.keys()))
    if missing:
        raise GuidedTourCoverageFailure("missing_field", f"graph_artifact missing required field(s): {missing}")
    if raw["schema"] != GRAPH_ARTIFACT_SCHEMA:
        raise GuidedTourCoverageFailure("invalid_schema", f"graph_artifact.schema must be {GRAPH_ARTIFACT_SCHEMA!r}")

    aid = _require_clean_id(raw["artifact_id"], "graph_artifact.artifact_id")
    rid = _require_clean_id(raw["run_id"], "graph_artifact.run_id")
    parse_iso_utc(raw["recorded_at_utc"], "graph_artifact.recorded_at_utc")
    nodes_raw = raw["nodes"]
    edges_raw = raw["edges"]
    if not isinstance(nodes_raw, list) or not isinstance(edges_raw, list):
        raise GuidedTourCoverageFailure("type_error", "graph_artifact nodes and edges must be lists")
    if len(nodes_raw) > policy["max_nodes"]:
        raise GuidedTourCoverageFailure("bound_error", f"node count {len(nodes_raw)} exceeds max_nodes={policy['max_nodes']}")
    if len(edges_raw) > policy["max_edges"]:
        raise GuidedTourCoverageFailure("bound_error", f"edge count {len(edges_raw)} exceeds max_edges={policy['max_edges']}")

    nodes = [_normalize_node_obj(n, i) for i, n in enumerate(nodes_raw)]
    edges = [_normalize_edge_obj(e, i) for i, e in enumerate(edges_raw)]

    ad = _require_opt_digest(raw["artifact_digest"], "graph_artifact.artifact_digest")
    seal = raw["graph_seal"]
    unsealed = False
    forged = False
    if seal is None:
        unsealed = True
    elif type(seal) is not str or not seal.startswith(GRAPH_SEAL_PREFIX):
        forged = True
    elif seal != compute_graph_seal(raw):
        forged = True

    expected_ad = compute_artifact_digest(raw)
    digest_mismatch = ad != expected_ad

    return (
        {
            "artifact_id": aid,
            "run_id": rid,
            "recorded_at_utc": raw["recorded_at_utc"],
            "nodes": nodes,
            "edges": edges,
            "artifact_digest": ad,
            "expected_artifact_digest": expected_ad,
            "graph_seal": seal,
        },
        unsealed,
        forged,
        digest_mismatch,
    )


def _validate_tour_step(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    if not isinstance(raw, Mapping):
        raise GuidedTourCoverageFailure("type_error", f"tour_steps[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - REQUIRED_STEP_KEYS)
    if unknown:
        raise GuidedTourCoverageFailure("unknown_key", f"Unknown key(s) in tour_steps[{idx}]: {unknown}")
    missing = sorted(REQUIRED_STEP_KEYS - set(raw.keys()))
    if missing:
        raise GuidedTourCoverageFailure("missing_field", f"tour_steps[{idx}] missing required field(s): {missing}")
    if raw["schema"] != TOUR_STEP_SCHEMA:
        raise GuidedTourCoverageFailure("invalid_schema", f"tour_steps[{idx}].schema must be {TOUR_STEP_SCHEMA!r}")

    sid = _require_clean_id(raw["step_id"], f"tour_steps[{idx}].step_id")
    rid = _require_clean_id(raw["run_id"], f"tour_steps[{idx}].run_id")
    ad = _require_opt_digest(raw["artifact_digest"], f"tour_steps[{idx}].artifact_digest")
    oi = _require_strict_int(raw["order_index"], f"tour_steps[{idx}].order_index", lo=1, hi=MAX_STEPS_HARD * 10)
    nid = _require_clean_id(raw["node_id"], f"tour_steps[{idx}].node_id")
    eids = _require_id_list(raw["dependency_edge_ids"], f"tour_steps[{idx}].dependency_edge_ids", max_len=MAX_EDGES_HARD)
    summ = _require_text(raw["step_summary"], f"tour_steps[{idx}].step_summary", max_len=MAX_SUMMARY_LEN)
    reanal = _require_strict_bool(raw["reanalysis_performed"], f"tour_steps[{idx}].reanalysis_performed")
    parse_iso_utc(raw["recorded_at_utc"], f"tour_steps[{idx}].recorded_at_utc")

    seal = raw["step_seal"]
    unsealed = False
    forged = False
    if seal is None:
        unsealed = True
    elif type(seal) is not str or not seal.startswith(STEP_SEAL_PREFIX):
        forged = True
    elif seal != compute_step_seal(raw):
        forged = True

    return (
        {
            "step_id": sid,
            "run_id": rid,
            "artifact_digest": ad,
            "order_index": oi,
            "node_id": nid,
            "dependency_edge_ids": sorted(set(eids)),
            "step_summary": summ,
            "reanalysis_performed": reanal,
            "recorded_at_utc": raw["recorded_at_utc"],
            "step_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_diff_request(raw: Any, policy: Mapping[str, Any]) -> tuple[dict[str, Any], bool, bool]:
    if not isinstance(raw, Mapping):
        raise GuidedTourCoverageFailure("type_error", "diff_request must be an object or null")
    unknown = sorted(set(raw.keys()) - ALLOWED_DIFF_KEYS)
    if unknown:
        raise GuidedTourCoverageFailure("unknown_key", f"Unknown key(s) in diff_request: {unknown}")
    missing = sorted(REQUIRED_DIFF_KEYS - set(raw.keys()))
    if missing:
        raise GuidedTourCoverageFailure("missing_field", f"diff_request missing required field(s): {missing}")
    if raw["schema"] != DIFF_REQUEST_SCHEMA:
        raise GuidedTourCoverageFailure("invalid_schema", f"diff_request.schema must be {DIFF_REQUEST_SCHEMA!r}")

    did = _require_clean_id(raw["diff_id"], "diff_request.diff_id")
    rid = _require_clean_id(raw["run_id"], "diff_request.run_id")
    ad = _require_opt_digest(raw["artifact_digest"], "diff_request.artifact_digest")
    cids = _require_id_list(raw["changed_node_ids"], "diff_request.changed_node_ids", max_len=policy["max_changed_nodes"])
    reanal = _require_strict_bool(raw["reanalysis_performed"], "diff_request.reanalysis_performed")
    parse_iso_utc(raw["recorded_at_utc"], "diff_request.recorded_at_utc")

    decl_imp = _require_opt_int(raw.get("declared_impact_count"), "diff_request.declared_impact_count", lo=0, hi=MAX_NODES_HARD)
    decl_amb = _require_opt_int(raw.get("declared_ambiguous_count"), "diff_request.declared_ambiguous_count", lo=0, hi=MAX_NODES_HARD)
    decl_cov = _require_opt_int(raw.get("declared_covered_count"), "diff_request.declared_covered_count", lo=0, hi=MAX_NODES_HARD)
    decl_cov_ids_raw = raw.get("declared_covered_node_ids")
    decl_cov_ids = (
        sorted(set(_require_id_list(decl_cov_ids_raw, "diff_request.declared_covered_node_ids", max_len=MAX_NODES_HARD)))
        if decl_cov_ids_raw is not None
        else None
    )
    decl_lbl = _require_opt_text(raw.get("declared_label"), "diff_request.declared_label", max_len=128)

    seal = raw["diff_seal"]
    unsealed = False
    forged = False
    if seal is None:
        unsealed = True
    elif type(seal) is not str or not seal.startswith(DIFF_SEAL_PREFIX):
        forged = True
    elif seal != compute_diff_seal(raw):
        forged = True

    return (
        {
            "diff_id": did,
            "run_id": rid,
            "artifact_digest": ad,
            "changed_node_ids": sorted(set(cids)),
            "reanalysis_performed": reanal,
            "recorded_at_utc": raw["recorded_at_utc"],
            "declared_impact_count": decl_imp,
            "declared_ambiguous_count": decl_amb,
            "declared_covered_count": decl_cov,
            "declared_covered_node_ids": decl_cov_ids,
            "declared_label": decl_lbl,
            "diff_seal": seal,
        },
        unsealed,
        forged,
    )


def _node_is_stale(node: Mapping[str, Any]) -> bool:
    sd = node["source_digest"]
    cd = node["current_source_digest"]
    if not _is_valid_non_degenerate_digest(sd) or not _is_valid_non_degenerate_digest(cd):
        return True
    return sd != cd


def evaluate_guided_tour_audit(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    graph_artifact: Mapping[str, Any] | None = None,
    tour_steps: Sequence[Mapping[str, Any]] | None = None,
    diff_request: Mapping[str, Any] | None = None,
    declared_total_nodes: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Deterministically evaluate tour coverage, domain view, and diff-impact over one canonical graph artifact."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    if surface is not None:
        if type(surface) is not str:
            raise GuidedTourCoverageFailure("type_error", "surface must be str or null")
        if surface in DE_SCOPED_SURFACES:
            raise GuidedTourCoverageFailure("unsupported_surface", f"De-scoped live surface rejected: {surface!r}")
        if surface not in WIRED_SURFACES:
            raise GuidedTourCoverageFailure("unsupported_surface", f"Unknown surface: {surface!r}")

    eff_rid = _require_clean_id(run_id, "run_id") if run_id is not None else None
    eff_node = _require_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _require_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _require_opt_text(declared_scope, "declared_scope", max_len=64)
    decl_total = _require_opt_int(declared_total_nodes, "declared_total_nodes", lo=0, hi=eff_policy["max_nodes"])

    as_of_dt: datetime | None = None
    if as_of_utc is not None:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise GuidedTourCoverageFailure("future_timestamp", "as_of_utc exceeds current UTC time")

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []

    if eff_rid is not None and _has_identifier_leak(eff_rid):
        refusals.append("identifier_shaped_token_refused")
        contradictions.append("identifier_shaped_run_id")
        eff_rid, _ = _redact_text(eff_rid)
    if eff_node is not None and _has_identifier_leak(eff_node):
        refusals.append("identifier_shaped_token_refused")
        contradictions.append("identifier_shaped_node_id")
        eff_node, _ = _redact_text(eff_node)
    if eff_lbl is not None and _has_identifier_leak(eff_lbl):
        refusals.append("identifier_shaped_token_refused")
        contradictions.append("identifier_shaped_declared_label")
        eff_lbl, _ = _redact_text(eff_lbl)

    unsealed_record_count = 0
    stale_record_count = 0
    future_record_count = 0
    missing_gate_count = 0
    is_stale = False
    reanalysis_any = False

    def _check_freshness(ts_str: str, label: str) -> bool:
        nonlocal stale_record_count, future_record_count, is_stale
        if as_of_dt is None:
            return False
        dt = parse_iso_utc(ts_str, label)
        if dt > as_of_dt + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            future_record_count += 1
            refusals.append("future_timestamp_refused")
            contradictions.append(f"future_record:{label}")
            return False
        age = (as_of_dt - dt).total_seconds()
        if age > eff_policy["max_staleness_seconds"]:
            stale_record_count += 1
            is_stale = True
            reasons.append("stale_record_present")
            return False
        return True

    artifact_id = "unknown"
    artifact_digest: str | None = None
    nodes_by_id: dict[str, dict[str, Any]] = {}
    edges_by_id: dict[str, dict[str, Any]] = {}
    seen_semantic_edges: dict[tuple[str, str, str], str] = {}
    duplicate_semantic_edge_count = 0
    edge_tiers: dict[str, str] = {}
    # Outgoing dependency edges: node_id -> list of edge objects where edge.from_node == node_id (node depends on edge.to_node)
    deps_of: dict[str, list[dict[str, Any]]] = {}
    # Reverse dependency edges: dep_node_id -> list of edge objects where edge.to_node == dep_node_id (changing dep impacts edge.from_node)
    dependents_of: dict[str, list[dict[str, Any]]] = {}

    if graph_artifact is None:
        missing_gate_count += 1
        reasons.append("missing_graph_artifact")
    else:
        g_norm, g_unsealed, g_forged, g_dmis = _validate_graph_artifact(graph_artifact, eff_policy)
        artifact_id, _ = _redact_text(g_norm["artifact_id"])
        artifact_digest = g_norm["artifact_digest"]
        if _has_identifier_leak(g_norm["artifact_id"]) or _has_identifier_leak(g_norm["run_id"]):
            refusals.append("identifier_shaped_token_refused")
            contradictions.append("identifier_shaped_graph_artifact")
        if g_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_graph_artifact")
        if g_forged:
            refusals.append("forged_graph_seal_refused")
            contradictions.append("forged_graph_seal")
        if g_dmis:
            refusals.append("artifact_digest_mismatch_refused")
            contradictions.append("graph_artifact_digest_mismatch")
        if eff_rid is not None and g_norm["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_graph_artifact")
        _check_freshness(g_norm["recorded_at_utc"], "graph_artifact")

        for n in g_norm["nodes"]:
            nid = n["node_id"]
            if _has_identifier_leak(nid) or _has_identifier_leak(n["domain"]) or _has_identifier_leak(n["summary"]):
                red_n, _ = _redact_text(nid)
                refusals.append("identifier_shaped_token_refused")
                contradictions.append(f"identifier_shaped_node:{red_n}")
            if nid in nodes_by_id:
                red_n, _ = _redact_text(nid)
                refusals.append("duplicate_node_refused")
                contradictions.append(f"duplicate_node:{red_n}")
                continue
            nodes_by_id[nid] = n

        for e in g_norm["edges"]:
            eid = e["edge_id"]
            if eid in edges_by_id:
                red_e, _ = _redact_text(eid)
                refusals.append("duplicate_edge_refused")
                contradictions.append(f"duplicate_edge:{red_e}")
                continue
            if e["from_node"] not in nodes_by_id or e["to_node"] not in nodes_by_id:
                red_e, _ = _redact_text(eid)
                refusals.append("ungrounded_dependency_edge_refused")
                contradictions.append(f"edge_endpoint_missing:{red_e}")
                continue
            if e["from_node"] == e["to_node"]:
                red_e, _ = _redact_text(eid)
                refusals.append("self_loop_edge_refused")
                contradictions.append(f"self_loop_edge:{red_e}")
            sem_key = (e["from_node"], e["to_node"], e["relation"])
            if sem_key in seen_semantic_edges:
                duplicate_semantic_edge_count += 1
                red_e, _ = _redact_text(eid)
                refusals.append("duplicate_semantic_edge_refused")
                contradictions.append(f"duplicate_semantic_edge:{red_e}:{seen_semantic_edges[sem_key]}")
                continue
            seen_semantic_edges[sem_key] = eid
            tier = derive_edge_tier(e)
            decl_t = e.get("declared_tier")
            if decl_t is not None and TIER_RANK[decl_t] > TIER_RANK[tier]:
                red_e, _ = _redact_text(eid)
                refusals.append("tier_upgrade_refused")
                contradictions.append(f"edge_tier_upgrade:{red_e}:{decl_t}>{tier}")
            edges_by_id[eid] = e
            edge_tiers[eid] = tier
            deps_of.setdefault(e["from_node"], []).append(e)
            dependents_of.setdefault(e["to_node"], []).append(e)

    # Sort adjacency deterministically.
    for k in deps_of:
        deps_of[k].sort(key=lambda e: e["edge_id"])
    for k in dependents_of:
        dependents_of[k].sort(key=lambda e: e["edge_id"])

    scope_node_ids = sorted(nid for nid, n in nodes_by_id.items() if n["in_scope"] is True)
    excluded_out_of_scope_node_ids = sorted(nid for nid, n in nodes_by_id.items() if n["in_scope"] is False)
    stale_node_ids = sorted(nid for nid, n in nodes_by_id.items() if _node_is_stale(n))
    stale_scope_node_ids = sorted(nid for nid in scope_node_ids if nid in set(stale_node_ids))
    if stale_scope_node_ids:
        is_stale = True
        reasons.append("stale_node_in_scope")

    if not scope_node_ids:
        missing_gate_count += 1
        reasons.append("empty_scope_nodes")

    if decl_total is not None:
        if decl_total == 0:
            reasons.append("declared_total_nodes_zero")
            contradictions.append("declared_total_nodes_zero")
        elif decl_total != len(scope_node_ids):
            refusals.append(
                "subset_presented_whole_refused"
                if (_is_whole_scope(eff_scope) and len(scope_node_ids) < decl_total)
                else "denominator_mismatch_refused"
            )
            contradictions.append(f"declared_total_nodes_mismatch:{decl_total}!={len(scope_node_ids)}")
    else:
        missing_gate_count += 1
        reasons.append("missing_declared_total_nodes")
        if _is_whole_scope(eff_scope):
            contradictions.append("whole_scope_missing_nodes_denominator")

    # Validate tour steps.
    if tour_steps is None:
        raw_steps: list[Any] = []
        missing_gate_count += 1
        reasons.append("missing_tour_steps")
    elif not isinstance(tour_steps, Sequence) or isinstance(tour_steps, (str, bytes)):
        raise GuidedTourCoverageFailure("type_error", "tour_steps must be a sequence or null")
    else:
        if len(tour_steps) > eff_policy["max_steps"]:
            raise GuidedTourCoverageFailure("bound_error", f"tour_steps count {len(tour_steps)} exceeds max_steps={eff_policy['max_steps']}")
        raw_steps = list(tour_steps)

    norm_steps: list[tuple[dict[str, Any], bool, bool]] = [_validate_tour_step(s, i) for i, s in enumerate(raw_steps)]
    norm_steps.sort(key=lambda item: (item[0]["order_index"], item[0]["step_id"]))

    seen_step_ids: set[str] = set()
    seen_step_nodes: dict[str, str] = {}
    duplicate_step_count = 0
    step_order_by_node: dict[str, int] = {}
    step_audits: list[dict[str, Any]] = []
    covered_node_set: set[str] = set()
    unknown_node_set: set[str] = set(stale_scope_node_ids)
    dependency_violation_count = 0
    gapped_order_index = False
    duplicate_order_indices: set[int] = set()

    # First pass: collect unique valid node order_index map (ignoring duplicates/orphans).
    prelim_steps: list[tuple[dict[str, Any], bool, bool]] = []
    seen_order_indices: set[int] = set()
    for st, s_unsealed, s_forged in norm_steps:
        sid = st["step_id"]
        nid = st["node_id"]
        red_sid, _ = _redact_text(sid)
        red_nid, _ = _redact_text(nid)
        if _has_identifier_leak(sid) or _has_identifier_leak(nid) or _has_identifier_leak(st["step_summary"]):
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_step:{red_sid}")
        if sid in seen_step_ids:
            duplicate_step_count += 1
            refusals.append("duplicate_step_refused")
            contradictions.append(f"duplicate_step:{red_sid}")
            continue
        if nid in seen_step_nodes:
            duplicate_step_count += 1
            refusals.append("semantic_duplicate_step_refused")
            contradictions.append(f"duplicate_node_step:{red_sid}:{red_nid}")
            continue
        seen_step_ids.add(sid)
        seen_step_nodes[nid] = sid
        step_order_by_node[nid] = st["order_index"]
        if st["order_index"] in seen_order_indices:
            duplicate_order_indices.add(st["order_index"])
        seen_order_indices.add(st["order_index"])
        prelim_steps.append((st, s_unsealed, s_forged))

    if duplicate_order_indices:
        refusals.append("duplicate_order_index_refused")
        contradictions.append(f"duplicate_order_index:{','.join(str(x) for x in sorted(duplicate_order_indices))}")
    elif prelim_steps:
        observed_orders = [item[0]["order_index"] for item in prelim_steps]
        expected_orders = list(range(1, len(prelim_steps) + 1))
        if observed_orders != expected_orders:
            gapped_order_index = True
            caveats.append(f"gapped_order_index:{observed_orders}!={expected_orders}")

    # Second pass: evaluate each unique tour step.
    for st, s_unsealed, s_forged in prelim_steps:
        sid = st["step_id"]
        nid = st["node_id"]
        red_sid, _ = _redact_text(sid)
        red_nid, _ = _redact_text(nid)
        step_refused = False
        step_unknown = False

        if s_unsealed:
            unsealed_record_count += 1
            step_unknown = True
            reasons.append("unsealed_tour_step")
        if s_forged:
            step_refused = True
            refusals.append("forged_step_seal_refused")
            contradictions.append(f"forged_step_seal:{red_sid}")
        if not _check_freshness(st["recorded_at_utc"], f"step.{red_sid}"):
            step_unknown = True
        if eff_rid is not None and st["run_id"] != eff_rid:
            step_refused = True
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_step:{red_sid}")
        if st["reanalysis_performed"] is True:
            reanalysis_any = True
            step_refused = True
            refusals.append("reanalysis_bypass_refused")
            contradictions.append(f"reanalysis_performed_step:{red_sid}")

        artifact_bound = artifact_digest is not None and st["artifact_digest"] == artifact_digest
        if not artifact_bound:
            step_refused = True
            refusals.append("artifact_digest_mismatch_refused")
            contradictions.append(f"step_artifact_digest_mismatch:{red_sid}")

        if nid not in nodes_by_id:
            step_refused = True
            refusals.append("orphan_tour_step_refused")
            contradictions.append(f"orphan_tour_step:{red_sid}:{red_nid}")
            step_audits.append(
                {
                    "step_id": red_sid,
                    "node_id": red_nid,
                    "domain": "unknown",
                    "order_index": st["order_index"],
                    "in_scope": False,
                    "step_status": "blocked_orphan",
                    "is_stale": False,
                    "artifact_bound": artifact_bound,
                    "dependency_edge_ids": st["dependency_edge_ids"],
                    "missing_dependency_nodes": [],
                    "ungrounded_dependency_edge_ids": [],
                    "reanalysis_performed": st["reanalysis_performed"],
                    "absence_claimable": False,
                }
            )
            continue

        node_obj = nodes_by_id[nid]
        in_scope = node_obj["in_scope"] is True
        node_stale = nid in set(stale_node_ids)

        # Verify cited dependency_edge_ids exist in graph and belong to this node.
        ungrounded_eids: list[str] = []
        for eid in st["dependency_edge_ids"]:
            e_obj = edges_by_id.get(eid)
            if e_obj is None or e_obj["from_node"] != nid:
                ungrounded_eids.append(eid)
        if ungrounded_eids:
            dependency_violation_count += 1
            step_refused = True
            refusals.append("ungrounded_dependency_edge_refused")
            contradictions.append(f"ungrounded_dep_edge:{red_sid}:{','.join(ungrounded_eids)}")

        # Check dependency order across ALL declared in-scope edges from nid.
        missing_dep_nodes: list[str] = []
        for e_obj in deps_of.get(nid, []):
            dep_id = e_obj["to_node"]
            dep_node = nodes_by_id[dep_id]
            if not dep_node["in_scope"]:
                continue
            eid = e_obj["edge_id"]
            tier = edge_tiers[eid]
            if tier in {"extracted", "inferred"}:
                if eid not in st["dependency_edge_ids"]:
                    missing_dep_nodes.append(dep_id)
                elif dep_id not in step_order_by_node or step_order_by_node[dep_id] >= st["order_index"]:
                    missing_dep_nodes.append(dep_id)
            else:
                # Ambiguous / unknown-tier dependency edges cannot be silently ignored.
                if eid not in st["dependency_edge_ids"] or dep_id not in step_order_by_node or step_order_by_node[dep_id] >= st["order_index"]:
                    caveats.append(f"uncited_or_inverted_non_extracted_dep:{red_sid}:{_redact_text(eid)[0]}:{tier}")
        missing_dep_nodes = sorted(set(missing_dep_nodes))
        if missing_dep_nodes:
            dependency_violation_count += 1
            step_refused = True
            refusals.append("dependency_order_violation_refused")
            contradictions.append(f"dependency_order_violation:{red_sid}:{','.join(missing_dep_nodes)}")
        if st["order_index"] in duplicate_order_indices:
            step_refused = True

        if step_refused:
            status = "blocked"
            if in_scope:
                unknown_node_set.add(nid)
        elif node_stale:
            status = "unknown_stale"
            if in_scope:
                unknown_node_set.add(nid)
        elif step_unknown:
            status = "unknown_incomplete"
            if in_scope:
                unknown_node_set.add(nid)
        else:
            status = "covered"
            if in_scope:
                covered_node_set.add(nid)

        step_audits.append(
            {
                "step_id": red_sid,
                "node_id": red_nid,
                "domain": _redact_text(node_obj["domain"])[0],
                "order_index": st["order_index"],
                "in_scope": in_scope,
                "step_status": status,
                "is_stale": node_stale,
                "artifact_bound": artifact_bound,
                "dependency_edge_ids": st["dependency_edge_ids"],
                "missing_dependency_nodes": missing_dep_nodes,
                "ungrounded_dependency_edge_ids": ungrounded_eids,
                "reanalysis_performed": st["reanalysis_performed"],
                "absence_claimable": False,
            }
        )

    # Ensure covered, omitted, unknown are cleanly partitioned over scope_node_ids.
    covered_node_ids = sorted(covered_node_set - unknown_node_set)
    unknown_node_ids = sorted(unknown_node_set & set(scope_node_ids))
    omitted_node_ids = sorted(set(scope_node_ids) - set(covered_node_ids) - set(unknown_node_ids))
    coverage_bps = _int_bps(len(covered_node_ids), len(scope_node_ids))

    # Derive domain views strictly from canonical graph nodes + step statuses.
    domains: dict[str, dict[str, int]] = {}
    cov_set = set(covered_node_ids)
    omi_set = set(omitted_node_ids)
    unk_set = set(unknown_node_ids)
    for nid, n_obj in nodes_by_id.items():
        dom = _redact_text(n_obj["domain"])[0]
        rec = domains.setdefault(dom, {"in_scope": 0, "covered": 0, "omitted": 0, "unknown": 0, "out_of_scope": 0})
        if n_obj["in_scope"]:
            rec["in_scope"] += 1
            if nid in cov_set:
                rec["covered"] += 1
            elif nid in omi_set:
                rec["omitted"] += 1
            elif nid in unk_set:
                rec["unknown"] += 1
        else:
            rec["out_of_scope"] += 1
    domain_views: list[dict[str, Any]] = []
    for dom in sorted(domains.keys()):
        st_d = domains[dom]
        d_bps = _int_bps(st_d["covered"], st_d["in_scope"])
        domain_views.append(
            {
                "domain": dom,
                "in_scope_node_count": st_d["in_scope"],
                "covered_node_count": st_d["covered"],
                "omitted_node_count": st_d["omitted"],
                "unknown_node_count": st_d["unknown"],
                "out_of_scope_node_count": st_d["out_of_scope"],
                "coverage_bps": d_bps,
                "domain_complete": st_d["in_scope"] > 0 and st_d["covered"] == st_d["in_scope"] and st_d["unknown"] == 0,
                "absence_claimable": False,
            }
        )

    # Derive diff-impact set from canonical graph edges.
    changed_node_ids: list[str] = []
    stale_changed_node_ids: list[str] = []
    impact_set: list[dict[str, Any]] = []
    ambiguous_impact_set: list[dict[str, Any]] = []
    unknown_impact_set: list[dict[str, Any]] = []
    depth_truncated = False
    diff_lbl: str | None = None

    if diff_request is None:
        missing_gate_count += 1
        reasons.append("missing_diff_request")
    else:
        dr, d_unsealed, d_forged = _validate_diff_request(diff_request, eff_policy)
        diff_lbl = dr["declared_label"]
        if _has_identifier_leak(dr["diff_id"]) or (diff_lbl is not None and _has_identifier_leak(diff_lbl)):
            refusals.append("identifier_shaped_token_refused")
            contradictions.append("identifier_shaped_diff_request")
        if d_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_diff_request")
        if d_forged:
            refusals.append("forged_diff_seal_refused")
            contradictions.append("forged_diff_seal")
        if not _check_freshness(dr["recorded_at_utc"], "diff_request"):
            pass
        if eff_rid is not None and dr["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_diff_request")
        if dr["reanalysis_performed"] is True:
            reanalysis_any = True
            refusals.append("reanalysis_bypass_refused")
            contradictions.append("reanalysis_performed_diff")
        if artifact_digest is None or dr["artifact_digest"] != artifact_digest:
            refusals.append("artifact_digest_mismatch_refused")
            contradictions.append("diff_artifact_digest_mismatch")

        for cid in dr["changed_node_ids"]:
            if _has_identifier_leak(cid):
                refusals.append("identifier_shaped_token_refused")
                contradictions.append("identifier_shaped_changed_node")
            if cid not in nodes_by_id:
                red_c, _ = _redact_text(cid)
                refusals.append("unknown_changed_node_refused")
                contradictions.append(f"unknown_changed_node:{red_c}")
            else:
                changed_node_ids.append(cid)
                if cid in set(stale_node_ids):
                    stale_changed_node_ids.append(cid)
        changed_node_ids = sorted(set(changed_node_ids))
        stale_changed_node_ids = sorted(set(stale_changed_node_ids))

        # BFS over reverse dependencies; track best (highest-rank) tier path to each impacted node.
        best_tier: dict[str, str] = {}
        best_depth: dict[str, int] = {}
        via_edges: dict[str, set[str]] = {}
        max_depth = eff_policy["max_impact_depth"]
        changed_set = set(changed_node_ids)
        q: deque[tuple[str, int, str]] = deque((cid, 0, "extracted") for cid in changed_node_ids)
        # Keep visited (node, tier_rank) states bounded so we find best tier without cycles.
        visited_rank: dict[str, int] = {cid: 3 for cid in changed_node_ids}

        while q:
            cur, depth, path_tier = q.popleft()
            outs = dependents_of.get(cur, [])
            if not outs:
                continue
            if depth >= max_depth:
                depth_truncated = True
                continue
            for e_obj in outs:
                nxt = e_obj["from_node"]
                eid = e_obj["edge_id"]
                e_tier = edge_tiers[eid]
                nxt_tier = path_tier if TIER_RANK[path_tier] <= TIER_RANK[e_tier] else e_tier
                nxt_rank = TIER_RANK[nxt_tier]
                if nxt in changed_set:
                    continue
                if nxt not in best_tier or nxt_rank > TIER_RANK[best_tier[nxt]] or (
                    nxt_rank == TIER_RANK[best_tier[nxt]] and depth + 1 < best_depth[nxt]
                ):
                    best_tier[nxt] = nxt_tier
                    best_depth[nxt] = depth + 1
                    via_edges.setdefault(nxt, set()).add(eid)
                elif nxt_rank == TIER_RANK[best_tier[nxt]]:
                    via_edges.setdefault(nxt, set()).add(eid)
                if nxt not in visited_rank or nxt_rank > visited_rank[nxt]:
                    visited_rank[nxt] = nxt_rank
                    q.append((nxt, depth + 1, nxt_tier))

        if depth_truncated:
            caveats.append(f"impact_depth_truncated:max_depth={max_depth}")

        for nid in sorted(best_tier.keys()):
            n_obj = nodes_by_id[nid]
            t = best_tier[nid]
            entry = {
                "node_id": _redact_text(nid)[0],
                "domain": _redact_text(n_obj["domain"])[0],
                "tier": t,
                "hop_depth": best_depth[nid],
                "via_edge_ids": sorted(via_edges[nid]),
                "in_scope": n_obj["in_scope"] is True,
                "is_stale": nid in set(stale_node_ids),
                "absence_claimable": False,
            }
            if t in {"extracted", "inferred"}:
                impact_set.append(entry)
            elif t == "ambiguous":
                ambiguous_impact_set.append(entry)
            else:
                unknown_impact_set.append(entry)

        # Supplied count / covered-set cross-checks (never trusted).
        if dr["declared_impact_count"] is not None and dr["declared_impact_count"] != len(impact_set):
            refusals.append("supplied_coverage_mismatch_refused")
            contradictions.append(f"declared_impact_count_mismatch:{dr['declared_impact_count']}!={len(impact_set)}")
        if dr["declared_ambiguous_count"] is not None and dr["declared_ambiguous_count"] != len(ambiguous_impact_set):
            refusals.append("supplied_coverage_mismatch_refused")
            contradictions.append(f"declared_ambiguous_count_mismatch:{dr['declared_ambiguous_count']}!={len(ambiguous_impact_set)}")
        if dr["declared_covered_count"] is not None and dr["declared_covered_count"] != len(covered_node_ids):
            refusals.append("supplied_coverage_mismatch_refused")
            contradictions.append(f"declared_covered_count_mismatch:{dr['declared_covered_count']}!={len(covered_node_ids)}")
        if dr["declared_covered_node_ids"] is not None:
            false_cov = sorted(set(dr["declared_covered_node_ids"]) - set(covered_node_ids))
            if false_cov:
                refusals.append("omitted_node_claimed_covered_refused")
                contradictions.append(f"omitted_or_unknown_claimed_covered:{','.join(false_cov)}")

    # Edge tier counts.
    ext_e = sum(1 for t in edge_tiers.values() if t == "extracted")
    inf_e = sum(1 for t in edge_tiers.values() if t == "inferred")
    amb_e = sum(1 for t in edge_tiers.values() if t == "ambiguous")
    unk_e = sum(1 for t in edge_tiers.values() if t == "unknown")

    ext_imp = sum(1 for x in impact_set if x["tier"] == "extracted")
    inf_imp = sum(1 for x in impact_set if x["tier"] == "inferred")
    amb_imp = len(ambiguous_impact_set)
    unk_imp = len(unknown_impact_set)
    unknown_step_count = sum(1 for sa in step_audits if sa["step_status"] in {"unknown_stale", "unknown_incomplete"})

    if omitted_node_ids:
        caveats.append(f"omitted_nodes:{','.join(omitted_node_ids)}")
    if unknown_node_ids:
        caveats.append(f"unknown_nodes:{','.join(unknown_node_ids)}")
    if ambiguous_impact_set:
        caveats.append(f"ambiguous_impact_nodes:{','.join(x['node_id'] for x in ambiguous_impact_set)}")
    if unknown_impact_set:
        caveats.append(f"unknown_impact_nodes:{','.join(x['node_id'] for x in unknown_impact_set)}")
    if excluded_out_of_scope_node_ids:
        caveats.append(f"excluded_out_of_scope_nodes:{','.join(excluded_out_of_scope_node_ids)}")
    if amb_e > 0:
        caveats.append(f"ambiguous_graph_edges:{amb_e}")
    if unk_e > 0:
        caveats.append(f"unknown_graph_edges:{unk_e}")
    stale_excluded_impact_nodes = sorted(
        {
            cid
            for cid in changed_node_ids
            if not nodes_by_id[cid]["in_scope"] and cid in set(stale_node_ids)
        }
        | {
            entry["node_id"]
            for entry in (*impact_set, *ambiguous_impact_set, *unknown_impact_set)
            if not entry["in_scope"] and entry["is_stale"]
        }
    )
    if stale_excluded_impact_nodes:
        caveats.append(f"stale_excluded_impact_nodes:{','.join(stale_excluded_impact_nodes)}")

    # Check favourable labels against contradictory shapes.
    eff_label_norm = _norm_key(eff_lbl) if eff_lbl else None
    diff_label_norm = _norm_key(diff_lbl) if diff_lbl else None
    has_any_impact = bool(impact_set or ambiguous_impact_set or unknown_impact_set)
    for lbl_norm in (eff_label_norm, diff_label_norm):
        if lbl_norm in ZERO_IMPACT_LABELS and (has_any_impact or depth_truncated or bool(stale_changed_node_ids)):
            refusals.append("label_contradicts_shape_refused")
            contradictions.append(f"zero_impact_label_contradicts_shape:{lbl_norm}")

    refusals_sorted = sorted(set(refusals))
    missing_core = (
        eff_rid is None
        or surface is None
        or eff_node is None
        or as_of_dt is None
        or graph_artifact is None
        or tour_steps is None
    )
    has_unknown_state = (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or not scope_node_ids
        or decl_total is None
        or decl_total == 0
        or bool(unknown_node_ids)
        or unk_imp > 0
        or unk_e > 0
        or bool(stale_excluded_impact_nodes)
        or depth_truncated
    )
    has_partial_gap = (
        bool(omitted_node_ids)
        or amb_imp > 0
        or amb_e > 0
        or inf_imp > 0
        or gapped_order_index
        or coverage_bps < eff_policy["min_tour_coverage_bps"]
    )

    if refusals_sorted:
        verdict = "blocked_tour_violation"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif has_unknown_state:
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif has_partial_gap:
        verdict = "partial_tour_gaps"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    else:
        verdict = "complete_tour_verified"
        claim_blocked = False
        partial = False
        promotion_eligible = True

    if eff_label_norm in FAVOURABLE_LABELS and verdict != "complete_tour_verified":
        contradictions.append(f"favourable_label_{eff_label_norm}_contradicts_{verdict}")
        if "label_contradicts_shape_refused" not in refusals_sorted:
            refusals_sorted = sorted(set(refusals_sorted + ["label_contradicts_shape_refused"]))
            verdict = "blocked_tour_violation"
            claim_blocked = True
            partial = True
            promotion_eligible = False

    denom = {
        "graph_node_count": len(nodes_by_id),
        "scope_node_count": len(scope_node_ids),
        "excluded_out_of_scope_node_count": len(excluded_out_of_scope_node_ids),
        "declared_total_nodes": decl_total if decl_total is not None else 0,
        "graph_edge_count": len(edges_by_id),
        "duplicate_semantic_edge_count": duplicate_semantic_edge_count,
        "extracted_edge_count": ext_e,
        "inferred_edge_count": inf_e,
        "ambiguous_edge_count": amb_e,
        "unknown_edge_count": unk_e,
        "tour_step_count": len(norm_steps),
        "unique_step_count": len(step_audits),
        "duplicate_step_count": duplicate_step_count,
        "covered_node_count": len(covered_node_ids),
        "omitted_node_count": len(omitted_node_ids),
        "unknown_node_count": len(unknown_node_ids),
        "unknown_step_count": unknown_step_count,
        "stale_node_count": len(stale_scope_node_ids),
        "coverage_bps": coverage_bps,
        "dependency_violation_count": dependency_violation_count,
        "changed_node_count": len(changed_node_ids),
        "impact_node_count": len(impact_set),
        "extracted_impact_count": ext_imp,
        "inferred_impact_count": inf_imp,
        "ambiguous_impact_count": amb_imp,
        "unknown_impact_count": unk_imp,
        "stale_excluded_impact_count": len(stale_excluded_impact_nodes),
        "unsealed_record_count": unsealed_record_count,
        "stale_record_count": stale_record_count,
        "future_record_count": future_record_count,
        "missing_gate_count": missing_gate_count,
    }

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="guided_tour_coverage",
        candidate_verdict=verdict,
        records={"graph_artifact": graph_artifact, "tour_steps": tour_steps, "diff_request": diff_request},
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
        "surface": surface or "unknown",
        "node_id": eff_node or "unknown",
        "as_of_utc": as_of_utc,
        "artifact_id": artifact_id,
        "artifact_digest": artifact_digest,
        "reader_mode": "thin_reader_no_reanalysis",
        "reanalysis_performed": reanalysis_any,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "promotion_eligible": promotion_eligible,
        "is_stale": is_stale,
        "depth_truncated": depth_truncated,
        "step_audits": step_audits,
        "domain_views": domain_views,
        "covered_node_ids": [_redact_text(x)[0] for x in covered_node_ids],
        "omitted_node_ids": [_redact_text(x)[0] for x in omitted_node_ids],
        "unknown_node_ids": [_redact_text(x)[0] for x in unknown_node_ids],
        "excluded_out_of_scope_node_ids": [_redact_text(x)[0] for x in excluded_out_of_scope_node_ids],
        "changed_node_ids": [_redact_text(x)[0] for x in changed_node_ids],
        "stale_changed_node_ids": [_redact_text(x)[0] for x in stale_changed_node_ids],
        "impact_set": impact_set,
        "ambiguous_impact_set": ambiguous_impact_set,
        "unknown_impact_set": unknown_impact_set,
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "declared_total_nodes": decl_total,
        "refusals": refusals_sorted,
        "reasons": sorted(set(reasons + refusals_sorted)),
        "contradictions": sorted(set(contradictions)),
        "caveats": sorted(set(caveats)),
        "label_contradicts_shape": bool(contradictions),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(DETECTOR_LIMITATIONS),
        "offline_records_only": True,
        "manifest_parsed_never_executed": True,
        "live_probe_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise GuidedTourCoverageFailure("type_error", "report must be a mapping")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise GuidedTourCoverageFailure("missing_report_fields", f"report missing required key(s): {missing}")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise GuidedTourCoverageFailure("unknown_key", f"report contains unknown key(s): {unknown}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise GuidedTourCoverageFailure("invalid_schema", f"report.schema must be {EVALUATION_SCHEMA!r}")

    seal = report["evaluation_seal"]
    if type(seal) is not str or not seal.startswith(EVAL_SEAL_PREFIX):
        raise GuidedTourCoverageFailure("forged_evaluation_seal", "evaluation_seal missing or wrong prefix")
    if seal != compute_evaluation_seal(report):
        raise GuidedTourCoverageFailure("forged_evaluation_seal", "evaluation_seal does not match report body")

    eff_pol = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_pol):
        raise GuidedTourCoverageFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    verdict = report["verdict"]
    if verdict not in VERDICTS:
        raise GuidedTourCoverageFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    if report["absence_claimable"] is not False:
        raise GuidedTourCoverageFailure("invariant_violation", "report.absence_claimable must be false")
    if report["live_probe_executed"] is not False:
        raise GuidedTourCoverageFailure("invariant_violation", "report.live_probe_executed must be false")
    if report["offline_records_only"] is not True:
        raise GuidedTourCoverageFailure("invariant_violation", "report.offline_records_only must be true")
    if report["manifest_parsed_never_executed"] is not True:
        raise GuidedTourCoverageFailure("invariant_violation", "report.manifest_parsed_never_executed must be true")
    if report["reader_mode"] != "thin_reader_no_reanalysis":
        raise GuidedTourCoverageFailure("invariant_violation", "report.reader_mode must be thin_reader_no_reanalysis")

    for bf in ("claim_blocked", "partial", "promotion_eligible", "is_stale", "depth_truncated", "reanalysis_performed", "label_contradicts_shape"):
        if type(report[bf]) is not bool:
            raise GuidedTourCoverageFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise GuidedTourCoverageFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in WIRED_SURFACES and report["surface"] != "unknown":
        raise GuidedTourCoverageFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise GuidedTourCoverageFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0, hi=100_000)

    seen_sa_ids: set[str] = set()
    seen_sa_nodes: set[str] = set()
    covered_from_audits: set[str] = set()
    covered_by_domain: dict[str, int] = {}
    sa_orders: list[int] = []
    for sa in report["step_audits"]:
        if not isinstance(sa, Mapping) or set(sa.keys()) != REQUIRED_STEP_AUDIT_KEYS:
            raise GuidedTourCoverageFailure("missing_report_fields", "step_audit missing/unknown keys")
        if sa["absence_claimable"] is not False:
            raise GuidedTourCoverageFailure("invariant_violation", "step_audit.absence_claimable must be false")
        if sa["is_stale"] is True and sa["step_status"] == "covered":
            raise GuidedTourCoverageFailure("rederivation_mismatch", "stale step cannot have step_status=covered")
        if sa["step_id"] in seen_sa_ids or sa["node_id"] in seen_sa_nodes:
            raise GuidedTourCoverageFailure("rederivation_mismatch", "duplicate step_id or node_id in step_audits")
        seen_sa_ids.add(sa["step_id"])
        seen_sa_nodes.add(sa["node_id"])
        sa_orders.append(_require_strict_int(sa["order_index"], "step_audit.order_index", lo=1, hi=MAX_STEPS_HARD * 10))
        if sa["step_status"] == "covered" and sa["in_scope"] is True:
            covered_from_audits.add(sa["node_id"])
            covered_by_domain[sa["domain"]] = covered_by_domain.get(sa["domain"], 0) + 1

    cov_ids = report["covered_node_ids"]
    omi_ids = report["omitted_node_ids"]
    unk_ids = report["unknown_node_ids"]
    exc_ids = report["excluded_out_of_scope_node_ids"]
    if (
        len(cov_ids) != len(set(cov_ids))
        or len(omi_ids) != len(set(omi_ids))
        or len(unk_ids) != len(set(unk_ids))
        or len(exc_ids) != len(set(exc_ids))
    ):
        raise GuidedTourCoverageFailure("rederivation_mismatch", "duplicate node ids in coverage partition lists")
    cov_set = set(cov_ids)
    omi_set = set(omi_ids)
    unk_set = set(unk_ids)
    exc_set = set(exc_ids)
    if (cov_set & omi_set) or (cov_set & unk_set) or (omi_set & unk_set) or (exc_set & (cov_set | omi_set | unk_set)):
        raise GuidedTourCoverageFailure("rederivation_mismatch", "coverage partition sets overlap")
    if cov_set != covered_from_audits:
        raise GuidedTourCoverageFailure(
            "rederivation_mismatch",
            "covered_node_ids disagrees with covered in-scope step_audits",
        )
    if cov_set and not report["step_audits"]:
        raise GuidedTourCoverageFailure("rederivation_mismatch", "non-empty covered_node_ids with empty step_audits")

    seen_domains: set[str] = set()
    dv_in_scope = dv_cov = dv_omi = dv_unk = dv_exc = 0
    for dv in report["domain_views"]:
        if not isinstance(dv, Mapping) or set(dv.keys()) != REQUIRED_DOMAIN_VIEW_KEYS:
            raise GuidedTourCoverageFailure("missing_report_fields", "domain_view missing/unknown keys")
        if dv["absence_claimable"] is not False:
            raise GuidedTourCoverageFailure("invariant_violation", "domain_view.absence_claimable must be false")
        dname = dv["domain"]
        if dname in seen_domains:
            raise GuidedTourCoverageFailure("rederivation_mismatch", f"duplicate domain in domain_views: {dname!r}")
        seen_domains.add(dname)
        if dv["covered_node_count"] + dv["omitted_node_count"] + dv["unknown_node_count"] != dv["in_scope_node_count"]:
            raise GuidedTourCoverageFailure("rederivation_mismatch", f"domain_view counts do not sum for {dname!r}")
        if dv["coverage_bps"] != _int_bps(dv["covered_node_count"], dv["in_scope_node_count"]):
            raise GuidedTourCoverageFailure("rederivation_mismatch", f"domain_view coverage_bps mismatch for {dname!r}")
        expected_complete = (
            dv["in_scope_node_count"] > 0
            and dv["covered_node_count"] == dv["in_scope_node_count"]
            and dv["unknown_node_count"] == 0
        )
        if dv["domain_complete"] is not expected_complete:
            raise GuidedTourCoverageFailure("rederivation_mismatch", f"domain_view domain_complete mismatch for {dname!r}")
        if dv["covered_node_count"] != covered_by_domain.get(dname, 0):
            raise GuidedTourCoverageFailure(
                "rederivation_mismatch",
                f"domain_view covered_node_count disagrees with covered step_audits for {dname!r}",
            )
        dv_in_scope += dv["in_scope_node_count"]
        dv_cov += dv["covered_node_count"]
        dv_omi += dv["omitted_node_count"]
        dv_unk += dv["unknown_node_count"]
        dv_exc += dv["out_of_scope_node_count"]
    if not set(covered_by_domain.keys()).issubset(seen_domains):
        raise GuidedTourCoverageFailure("rederivation_mismatch", "covered step_audit domain missing from domain_views")
    if (
        dv_in_scope != denom["scope_node_count"]
        or dv_cov != denom["covered_node_count"]
        or dv_omi != denom["omitted_node_count"]
        or dv_unk != denom["unknown_node_count"]
        or dv_exc != denom["excluded_out_of_scope_node_count"]
    ):
        raise GuidedTourCoverageFailure("rederivation_mismatch", "domain_views totals disagree with denominator")

    for list_name, allowed_tiers in (
        ("impact_set", {"extracted", "inferred"}),
        ("ambiguous_impact_set", {"ambiguous"}),
        ("unknown_impact_set", {"unknown"}),
    ):
        for entry in report[list_name]:
            if not isinstance(entry, Mapping) or set(entry.keys()) != REQUIRED_IMPACT_ENTRY_KEYS:
                raise GuidedTourCoverageFailure("missing_report_fields", f"{list_name} entry missing/unknown keys")
            if entry["tier"] not in allowed_tiers:
                raise GuidedTourCoverageFailure("rederivation_mismatch", f"{list_name} contains wrong tier {entry['tier']!r}")
            if entry["absence_claimable"] is not False:
                raise GuidedTourCoverageFailure("invariant_violation", f"{list_name}.absence_claimable must be false")

    if (
        len(report["step_audits"]) != denom["unique_step_count"]
        or denom["unique_step_count"] + denom["duplicate_step_count"] != denom["tour_step_count"]
        or len(report["covered_node_ids"]) != denom["covered_node_count"]
        or len(report["omitted_node_ids"]) != denom["omitted_node_count"]
        or len(report["unknown_node_ids"]) != denom["unknown_node_count"]
        or len(report["excluded_out_of_scope_node_ids"]) != denom["excluded_out_of_scope_node_count"]
        or denom["covered_node_count"] + denom["omitted_node_count"] + denom["unknown_node_count"] != denom["scope_node_count"]
        or denom["scope_node_count"] + denom["excluded_out_of_scope_node_count"] != denom["graph_node_count"]
        or denom["coverage_bps"] != _int_bps(denom["covered_node_count"], denom["scope_node_count"])
        or len(report["impact_set"]) != denom["impact_node_count"]
        or sum(1 for x in report["impact_set"] if x["tier"] == "extracted") != denom["extracted_impact_count"]
        or sum(1 for x in report["impact_set"] if x["tier"] == "inferred") != denom["inferred_impact_count"]
        or len(report["ambiguous_impact_set"]) != denom["ambiguous_impact_count"]
        or len(report["unknown_impact_set"]) != denom["unknown_impact_count"]
        or denom["extracted_edge_count"] + denom["inferred_edge_count"] + denom["ambiguous_edge_count"] + denom["unknown_edge_count"]
        != denom["graph_edge_count"]
        or sum(1 for sa in report["step_audits"] if sa["step_status"] in {"unknown_stale", "unknown_incomplete"})
        != denom["unknown_step_count"]
    ):
        raise GuidedTourCoverageFailure("rederivation_mismatch", "denominator disagrees with detailed audit collections")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise GuidedTourCoverageFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    if verdict == "complete_tour_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["promotion_eligible"] is not True
            or report["is_stale"] is not False
            or report["depth_truncated"] is not False
            or report["reanalysis_performed"] is not False
            or report["surface"] not in WIRED_SURFACES
            or report["as_of_utc"] is None
            or report["artifact_digest"] is None
            or report["refusals"]
            or report["declared_total_nodes"] is None
            or report["declared_total_nodes"] <= 0
            or report["declared_total_nodes"] != denom["scope_node_count"]
            or denom["scope_node_count"] <= 0
            or denom["omitted_node_count"] > 0
            or denom["unknown_node_count"] > 0
            or denom["stale_node_count"] > 0
            or denom["dependency_violation_count"] > 0
            or denom["ambiguous_impact_count"] > 0
            or denom["unknown_impact_count"] > 0
            or denom["inferred_impact_count"] > 0
            or denom["ambiguous_edge_count"] > 0
            or denom["unknown_edge_count"] > 0
            or denom["duplicate_semantic_edge_count"] > 0
            or denom["stale_excluded_impact_count"] > 0
            or "missing_diff_request" in report["reasons"]
            or sorted(sa_orders) != list(range(1, len(sa_orders) + 1))
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["future_record_count"] > 0
            or denom["coverage_bps"] < eff_pol["min_tour_coverage_bps"]
        ):
            raise GuidedTourCoverageFailure("rederivation_mismatch", "complete_tour_verified invariants violated")
    else:
        if report["claim_blocked"] is not True or report["partial"] is not True or report["promotion_eligible"] is not False:
            raise GuidedTourCoverageFailure(
                "rederivation_mismatch",
                f"verdict {verdict!r} must set claim_blocked=true, partial=true, promotion_eligible=false",
            )


def verify_guided_tour_audit(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    artifact_digest: str | None = None,
    graph_artifact: Mapping[str, Any] | None = None,
    tour_steps: Sequence[Mapping[str, Any]] | None = None,
    diff_request: Mapping[str, Any] | None = None,
    declared_total_nodes: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, internal consistency, artifact binding, and re-derive from sources when supplied."""
    _verify_report_internal_consistency(report)
    if graph_artifact is None and tour_steps is None and diff_request is None:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("artifact_digest", artifact_digest),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise GuidedTourCoverageFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "artifact_digest": report["artifact_digest"],
            "verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "no_source_records_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    expected = evaluate_guided_tour_audit(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        graph_artifact=graph_artifact,
        tour_steps=tour_steps,
        diff_request=diff_request,
        declared_total_nodes=declared_total_nodes if declared_total_nodes is not None else report["declared_total_nodes"],
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if artifact_digest is not None and expected["artifact_digest"] != artifact_digest:
        raise GuidedTourCoverageFailure("replay_mismatch", "artifact_digest mismatch against re-derived evaluation")
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise GuidedTourCoverageFailure(
            "rederivation_mismatch",
            f"Report disagrees with re-derived evaluation (reported={report['verdict']!r}, expected={expected['verdict']!r})",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "artifact_digest": report["artifact_digest"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "reason": "ok",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _verify_for_export(report: Mapping[str, Any], *, verify_source: Mapping[str, Any] | None) -> str:
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise GuidedTourCoverageFailure("type_error", "verify_source must be a mapping")
        v = verify_guided_tour_audit(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_guided_tour_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + internal cross-checks (and source re-derivation when supplied) before projecting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"guided_tour_coverage:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "gtc_run_id", str(report["run_id"]))
    _add(subj, "gtc_surface", str(report["surface"]))
    _add(subj, "gtc_verdict", str(report["verdict"]))
    _add(subj, "gtc_artifact_id", str(report["artifact_id"]))
    _add(subj, "gtc_artifact_digest", str(report["artifact_digest"]))
    _add(subj, "gtc_reader_mode", str(report["reader_mode"]))
    _add(subj, "gtc_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "gtc_partial", str(bool(report["partial"])).lower())
    _add(subj, "gtc_promotion_eligible", str(bool(report["promotion_eligible"])).lower())
    _add(subj, "gtc_live_probe_executed", "false")
    for k in sorted(report["denominator"].keys()):
        _add(subj, f"gtc_{k}", str(report["denominator"][k]))
    for oid in report["omitted_node_ids"]:
        _add(subj, "gtc_omitted_node", str(oid))
    for uid in report["unknown_node_ids"]:
        _add(subj, "gtc_unknown_node", str(uid))
    for sa in report["step_audits"]:
        ssj = f"{subj}:step:{sa['step_id']}"
        _add(ssj, "gtc_step_node_id", str(sa["node_id"]))
        _add(ssj, "gtc_step_status", str(sa["step_status"]))
        _add(ssj, "gtc_step_stale", str(bool(sa["is_stale"])).lower())
        _add(ssj, "gtc_step_absence_claimable", "false")
    for ie in report["impact_set"]:
        isj = f"{subj}:impact:{ie['node_id']}"
        _add(isj, "gtc_impact_tier", str(ie["tier"]))
        _add(isj, "gtc_impact_hop_depth", str(ie["hop_depth"]))
        _add(isj, "gtc_impact_absence_claimable", "false")
    for ae in report["ambiguous_impact_set"]:
        asj = f"{subj}:ambiguous_impact:{ae['node_id']}"
        _add(asj, "gtc_ambiguous_impact_tier", "ambiguous")
        _add(asj, "gtc_ambiguous_impact_hop_depth", str(ae["hop_depth"]))
        _add(asj, "gtc_ambiguous_impact_absence_claimable", "false")
    for ue in report["unknown_impact_set"]:
        usj = f"{subj}:unknown_impact:{ue['node_id']}"
        _add(usj, "gtc_unknown_impact_tier", "unknown")
        _add(usj, "gtc_unknown_impact_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "gtc_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "gtc_contradiction", str(c))
    _add(subj, "gtc_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "gtc_export_verification", export_verification)
    _add(subj, "gtc_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "run_id": report["run_id"],
        "artifact_digest": report["artifact_digest"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "export_verification": export_verification,
        "triples": triples,
        "triple_count": len(triples),
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _project_common(
    report: Mapping[str, Any],
    *,
    surface_name: str,
    verify_source: Mapping[str, Any] | None,
) -> dict[str, Any]:
    ver_mode = _verify_for_export(report, verify_source=verify_source)
    return {
        "surface": surface_name,
        "run_id": report["run_id"],
        "artifact_digest": report["artifact_digest"],
        "verdict": report["verdict"],
        "evaluation_seal": report["evaluation_seal"],
        "export_verification": ver_mode,
        "source_binding_verified": ver_mode == "source_rederived",
        "live_probe_executed": False,
        "absence_claimable": False,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="portal_hub", verify_source=verify_source)
    d = report["denominator"]
    proj["promotion_gate_passed"] = report["verdict"] == "complete_tour_verified" and report["promotion_eligible"]
    proj["has_tour_block"] = report["verdict"] == "blocked_tour_violation"
    proj["coverage_bps"] = d["coverage_bps"]
    proj["omitted_node_count"] = d["omitted_node_count"]
    proj["unknown_node_count"] = d["unknown_node_count"]
    proj["ambiguous_impact_count"] = d["ambiguous_impact_count"]
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="model_gateway", verify_source=verify_source)
    d = report["denominator"]
    proj["safe_to_claim_complete_tour"] = report["verdict"] == "complete_tour_verified" and not report["claim_blocked"]
    proj["reader_mode"] = report["reader_mode"]
    proj["coverage_bps"] = d["coverage_bps"]
    proj["impact_node_count"] = d["impact_node_count"]
    proj["ambiguous_impact_count"] = d["ambiguous_impact_count"]
    proj["unknown_impact_count"] = d["unknown_impact_count"]
    proj["must_disclose_gaps_or_ambiguity"] = bool(
        d["omitted_node_count"] > 0
        or d["unknown_node_count"] > 0
        or d["ambiguous_impact_count"] > 0
        or d["unknown_impact_count"] > 0
        or d["inferred_impact_count"] > 0
        or report["depth_truncated"]
    )
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="policy_compile", verify_source=verify_source)
    d = report["denominator"]
    proj["policy_hash"] = report["policy_hash"]
    proj["stale_node_count"] = d["stale_node_count"]
    proj["omitted_node_count"] = d["omitted_node_count"]
    proj["dependency_violation_count"] = d["dependency_violation_count"]
    proj["ambiguous_impact_count"] = d["ambiguous_impact_count"]
    proj["unknown_impact_count"] = d["unknown_impact_count"]
    proj["unsealed_record_count"] = d["unsealed_record_count"]
    return proj
