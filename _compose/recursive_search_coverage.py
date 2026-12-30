"""Dasel #6: Recursive search coverage denominator (bounded descent, truncation = partial).

Pure-stdlib offline evaluator that enforces honest coverage denominators for
recursive descent / search across structured documents:
- 15 declared inventories reconciled against derived counts (documents, nodes,
  visited_nodes, frontier_nodes, pruned_nodes, matches, cycles, duplicate_subtrees,
  hidden_nodes, aliases, truncated_branches, depth_levels, breadth_levels,
  conditions, unknown_subtrees).
- Every declared node accounted for in EXACTLY ONE disposition bucket:
  ``declared = visited + frontier_unvisited + pruned_named + cycle_skipped + unknown``.
- Condition-check denominator reconciled:
  ``matches + non_matches == visited_nodes_condition_checked``.
- Depth histogram sums to visited/declared; breadth per level reconciles to
  level denominator (one deep branch never claims whole-tree coverage).
- Cycles/aliases/symlinks named & counted (never silently pruned or double-counted);
  hidden nodes stay in the denominator; duplicate subtrees declared distinct OR
  deduplicated (never both ways at once).
- Truncation limits (depth_limit, node_budget, breadth_cap, match_cap, time_budget,
  size_budget) demote to ``partial_truncated`` with binding limit and frontier size
  named — including exact boundary hits.
- Strict-typed condition evaluation (``"false"`` never matches ``false``, missing
  never matches ``null``, ``1`` never matches ``true``, case-variant keys never
  silently match declared keys, undeclared field -> ``unknown``).
- ``absence_claimable: False`` on every record, verdict, projection, and KG triple.
- Zero Go binaries, zero third-party parsers, zero live filesystem crawling (parked
  pending bounds decision; symlink/hidden handling is modelled in offline fixtures).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Any
import unicodedata

from .polarity_guard import (
    analyze_closed_polarity,
    decode_obfuscated_variants,
    is_degenerate_text as _pg_is_degenerate_text,
    normalize_surface as _pg_normalize_surface,
)
from .record_binding_guard import (
    SURFACE_BINDING_CONTRACTS as _RBG_CONTRACTS,
    guard_complete_verdict as _rbg_guard_complete,
    verify_record_bindings as _rbg_verify,
)
from .scope_tokens import is_fleet_whole_scope
from .secret_shape_guard import (
    redact_identifier_label as _shared_redact_identifier_label,
    scan_secret_shapes as _shared_scan_secret_shapes,
)
from .unified_selector import NON_STDLIB_DESCOPED_FORMATS, STDLIB_FORMATS

# ---------------------------------------------------------------------------
# Schemas, constants, closed enums
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.rsc_policy/1"
INVENTORY_SCHEMA = "compose_core.rsc_inventory/1"
DOCUMENT_SCHEMA = "compose_core.rsc_document/1"
NODE_SCHEMA = "compose_core.rsc_node/1"
VISITED_SCHEMA = "compose_core.rsc_visited/1"
FRONTIER_SCHEMA = "compose_core.rsc_frontier/1"
PRUNED_SCHEMA = "compose_core.rsc_pruned/1"
MATCH_SCHEMA = "compose_core.rsc_match/1"
CYCLE_SCHEMA = "compose_core.rsc_cycle/1"
DUP_SUBTREE_SCHEMA = "compose_core.rsc_duplicate_subtree/1"
HIDDEN_SCHEMA = "compose_core.rsc_hidden/1"
ALIAS_SCHEMA = "compose_core.rsc_alias/1"
TRUNC_BRANCH_SCHEMA = "compose_core.rsc_truncated_branch/1"
DEPTH_LEVEL_SCHEMA = "compose_core.rsc_depth_level/1"
BREADTH_LEVEL_SCHEMA = "compose_core.rsc_breadth_level/1"
CONDITION_SCHEMA = "compose_core.rsc_condition/1"
UNKNOWN_SUBTREE_SCHEMA = "compose_core.rsc_unknown_subtree/1"
REPORT_SCHEMA = "compose_core.rsc_report/1"
KG_SCHEMA = "compose_core.rsc_kg_triples/1"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "dasel_go_binary",
    "yaml_hcl_kdl_parsers",
    "live_filesystem_crawl",
)

CANONICAL_NODE_KINDS: frozenset[str] = frozenset(
    {"object", "array", "scalar", "alias", "hidden", "unknown_subtree"}
)
CANONICAL_DISPOSITIONS: frozenset[str] = frozenset(
    {"visited", "frontier_unvisited", "pruned_named", "cycle_skipped", "unknown"}
)
CANONICAL_PRUNE_REASONS: frozenset[str] = frozenset(
    {"policy_hidden_excluded", "policy_alias_unfollowed", "policy_duplicate_deduped", "declared_scope_excluded"}
)
CANONICAL_ALIAS_KINDS: frozenset[str] = frozenset({"alias", "symlink"})
CANONICAL_TRUNCATION_LIMITS: frozenset[str] = frozenset(
    {"depth_limit", "node_budget", "breadth_cap", "match_cap", "time_budget", "size_budget"}
)
CANONICAL_CONDITION_OPS: frozenset[str] = frozenset({"eq", "neq", "exists", "is_null", "type_is"})
CANONICAL_VALUE_TYPES: frozenset[str] = frozenset(
    {"string", "int", "float", "bool", "null", "missing", "object", "array", "unknown"}
)
CANONICAL_DEDUP_MODES: frozenset[str] = frozenset({"distinct", "deduplicated"})

MAX_DEPTH_CAP = 64
MAX_NODES_CAP = 100_000
MAX_BREADTH_CAP = 10_000
MAX_MATCHES_CAP = 10_000
MAX_TIME_MS_CAP = 60_000
MAX_BYTES_CAP = 16 * 1024 * 1024
MAX_RECORD_AGE_SECONDS_CAP = 86400 * 365 * 5

DEFAULT_POLICY: dict[str, Any] = {
    "max_depth": 8,
    "max_nodes": 500,
    "max_breadth_per_level": 100,
    "max_matches": 100,
    "max_time_ms": 5000,
    "max_bytes": 1_048_576,
    "duplicate_mode": "deduplicated",
    "allow_hidden_skip_silent": False,
    "allow_alias_untracked": False,
    "allow_cycle_drop_silent": False,
    "allow_partial_as_complete": False,
    "max_record_age_seconds": 86400 * 30,
}

_POLICY_ALLOWED_KEYS: frozenset[str] = frozenset({"schema", *DEFAULT_POLICY.keys()})
_UNSAFE_POLICY_KEY_RE = re.compile(
    r"^(?:skip|trust|ignore|disable|bypass|allow_unsafe|force|override)", re.IGNORECASE
)
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})$")
_ZERO_WIDTH_CHARS: frozenset[str] = frozenset({"\u200b", "\u200c", "\u200d", "\ufeff", "\u00a0", "\u202f", "\u2060"})
_FAV_CLAIM_RE = re.compile(
    r"\b(?:complete|exhaustive|absent|not[_\s]+found|no[_\s]+match[_\s]+exists|clean|all[_\s]+searched|verified|full[_\s]+tree)\b",
    re.IGNORECASE,
)

_RSC_EXTRA_AFFIRMED_TERMS: tuple[str, ...] = (
    "document", "documents", "search", "searched", "recursive", "coverage",
    "denominator", "node", "nodes", "visited", "frontier", "pruned", "match",
    "matches", "cycle", "cycles", "counted", "duplicate", "subtree", "subtrees",
    "hidden", "alias", "aliases", "symlink", "truncated", "branch", "depth",
    "breadth", "level", "condition", "conditions", "strict", "typed", "reconciled",
    "bounded", "complete", "verified", "clean", "checked", "exact", "scope",
    "declared", "recorded", "corpus", "tree", "budget", "limit", "exhausted",
    "zero", "policy", "explicit", "explicitly", "audit", "audited", "under",
    "field", "value", "path", "paths", "identity", "digest", "unknown", "partial",
)

_INV_PAIRS: tuple[tuple[str, str], ...] = (
    ("expected_document_ids", "declared_document_count"),
    ("expected_node_ids", "declared_node_count"),
    ("expected_visited_node_ids", "declared_visited_node_count"),
    ("expected_frontier_node_ids", "declared_frontier_node_count"),
    ("expected_pruned_node_ids", "declared_pruned_node_count"),
    ("expected_match_ids", "declared_match_count"),
    ("expected_cycle_ids", "declared_cycle_count"),
    ("expected_duplicate_subtree_ids", "declared_duplicate_subtree_count"),
    ("expected_hidden_node_ids", "declared_hidden_node_count"),
    ("expected_alias_ids", "declared_alias_count"),
    ("expected_truncated_branch_ids", "declared_truncated_branch_count"),
    ("expected_depth_level_ids", "declared_depth_level_count"),
    ("expected_breadth_level_ids", "declared_breadth_level_count"),
    ("expected_condition_ids", "declared_condition_count"),
    ("expected_unknown_subtree_ids", "declared_unknown_subtree_count"),
)

_INV_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "inventory_id", "search_run_id", "inventory_label", "recorded_at_utc",
        "zero_matches_expected", "zero_cycles_expected", "zero_truncations_expected",
        "zero_hidden_expected", "zero_aliases_expected", "zero_duplicates_expected",
        "zero_frontier_expected", "zero_pruned_expected", "zero_unknown_expected",
        "declared_duplicate_mode", "declared_max_depth", "declared_node_budget",
        "elapsed_ms", "total_bytes_scanned", "inventory_seal",
        *(k for pair in _INV_PAIRS for k in pair),
    }
)
_DOC_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "document_id", "search_run_id", "label", "declared_format",
        "status", "content_digest", "node_count", "is_hidden_root", "is_subset_scope",
        "rationale_text", "claimed_label", "recorded_at_utc", "document_seal",
    }
)
_NODE_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "node_id", "search_run_id", "document_id", "parent_node_id",
        "path", "depth", "node_kind", "disposition", "subtree_digest",
        "is_hidden", "is_alias", "field_name", "value_type", "value", "is_missing",
        "prune_reason", "claimed_label", "recorded_at_utc", "node_seal",
    }
)
_VISITED_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "visit_id", "search_run_id", "node_id", "canonical_path",
        "depth", "condition_checked", "matched", "recorded_at_utc", "visit_seal",
    }
)
_FRONTIER_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "frontier_id", "search_run_id", "node_id", "path",
        "depth", "reason_code", "recorded_at_utc", "frontier_seal",
    }
)
_PRUNED_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "pruned_id", "search_run_id", "node_id", "path",
        "depth", "prune_reason", "policy_declared", "recorded_at_utc", "pruned_seal",
    }
)
_MATCH_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "match_id", "search_run_id", "node_id", "condition_id",
        "match_path", "canonical_path", "matched_value_type", "recorded_at_utc", "match_seal",
    }
)
_CYCLE_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "cycle_id", "search_run_id", "node_id", "target_node_id",
        "target_digest", "cycle_kind", "dropped_count", "recorded_at_utc", "cycle_seal",
    }
)
_DUP_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "duplicate_id", "search_run_id", "node_id", "canonical_node_id",
        "subtree_digest", "handling_mode", "recorded_at_utc", "duplicate_seal",
    }
)
_HIDDEN_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "hidden_id", "search_run_id", "node_id", "path",
        "disposition", "prune_reason", "recorded_at_utc", "hidden_seal",
    }
)
_ALIAS_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "alias_id", "search_run_id", "node_id", "alias_path",
        "alias_kind", "target_node_id", "followed", "dangling",
        "counted_as_fresh", "recorded_at_utc", "alias_seal",
    }
)
_TRUNC_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "branch_id", "search_run_id", "root_node_id", "binding_limit",
        "frontier_size", "relabelled_as_pruned", "recorded_at_utc", "branch_seal",
    }
)
_DEPTH_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "depth_level_id", "search_run_id", "depth",
        "declared_count", "visited_count", "frontier_count",
        "pruned_count", "cycle_skipped_count", "unknown_count",
        "recorded_at_utc", "depth_seal",
    }
)
_BREADTH_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "breadth_level_id", "search_run_id", "depth", "level_label",
        "declared_count", "visited_count", "frontier_count",
        "pruned_count", "cycle_skipped_count", "unknown_count",
        "recorded_at_utc", "breadth_seal",
    }
)
_COND_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "condition_id", "search_run_id", "selector_expr",
        "field_name", "op", "expected_type", "expected_value",
        "strict_typed", "recorded_at_utc", "condition_seal",
    }
)
_UNK_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "unknown_subtree_id", "search_run_id", "node_id",
        "reason_code", "child_count", "recorded_at_utc", "unknown_seal",
    }
)


class RecursiveSearchCoverageFailure(ValueError):
    """Raised on malformed input, policy floor violations, seal forgery, or bad KG export."""


# ---------------------------------------------------------------------------
# Canonical JSON, seals, strict helpers
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _seal(prefix: str, body: Mapping[str, Any], exclude_key: str) -> str:
    clean = {k: v for k, v in body.items() if k != exclude_key}
    return f"{prefix}:{hashlib.sha256(_canonical_json(clean).encode('utf-8')).hexdigest()}"


def compute_inventory_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rsci", rec, "inventory_seal")


def compute_document_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rscd", rec, "document_seal")


def compute_node_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rscn", rec, "node_seal")


def compute_visited_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rscv", rec, "visit_seal")


def compute_frontier_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rscf", rec, "frontier_seal")


def compute_pruned_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rscp", rec, "pruned_seal")


def compute_match_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rscm", rec, "match_seal")


def compute_cycle_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rscc", rec, "cycle_seal")


def compute_duplicate_subtree_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rscdup", rec, "duplicate_seal")


def compute_hidden_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rsch", rec, "hidden_seal")


def compute_alias_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rsca", rec, "alias_seal")


def compute_truncated_branch_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rsct", rec, "branch_seal")


def compute_depth_level_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rscdl", rec, "depth_seal")


def compute_breadth_level_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rscbl", rec, "breadth_seal")


def compute_condition_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rsck", rec, "condition_seal")


def compute_unknown_subtree_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rscu", rec, "unknown_seal")


def compute_report_seal(report: Mapping[str, Any]) -> str:
    return _seal("rscr", report, "report_seal")


def _require_mapping(val: Any, ctx: str) -> Mapping[str, Any]:
    if not isinstance(val, Mapping):
        raise RecursiveSearchCoverageFailure(f"{ctx} must be a mapping")
    return val


def _require_str(val: Any, ctx: str, *, max_len: int = 512, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise RecursiveSearchCoverageFailure(f"{ctx} must be strictly str (got {type(val).__name__})")
    if not allow_empty and not val.strip():
        raise RecursiveSearchCoverageFailure(f"{ctx} must be non-empty")
    if len(val) > max_len:
        raise RecursiveSearchCoverageFailure(f"{ctx} exceeds max_len={max_len}")
    return val


def _require_opt_str(val: Any, ctx: str, *, max_len: int = 512, allow_empty: bool = False) -> str | None:
    if val is None:
        return None
    return _require_str(val, ctx, max_len=max_len, allow_empty=allow_empty)


def _require_bool(val: Any, ctx: str) -> bool:
    if type(val) is not bool:
        raise RecursiveSearchCoverageFailure(f"{ctx} must be strictly bool (got {type(val).__name__})")
    return val


def _require_int_strict(val: Any, ctx: str, *, min_val: int = 0, max_val: int = MAX_NODES_CAP) -> int:
    if type(val) is not int:
        raise RecursiveSearchCoverageFailure(f"{ctx} must be strictly int (got {type(val).__name__})")
    if val < min_val or val > max_val:
        raise RecursiveSearchCoverageFailure(f"{ctx} out of bounds [{min_val}, {max_val}]: {val}")
    return val


def _parse_iso_utc(raw: str, ctx: str) -> datetime:
    s = raw.strip()
    if not _ISO_UTC_RE.match(s):
        raise RecursiveSearchCoverageFailure(f"{ctx} must be strict ISO-8601 UTC: {raw!r}")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise RecursiveSearchCoverageFailure(f"{ctx} invalid timestamp: {raw!r}") from exc
    if dt.tzinfo is None:
        raise RecursiveSearchCoverageFailure(f"{ctx} missing timezone")
    return dt.astimezone(timezone.utc)


def _check_allowed_keys(rec: Mapping[str, Any], allowed: frozenset[str], ctx: str) -> None:
    for k in rec:
        if type(k) is not str:
            raise RecursiveSearchCoverageFailure(f"{ctx} contains non-string key")
        if k not in allowed:
            raise RecursiveSearchCoverageFailure(f"{ctx} contains unknown/disallowed key: {k!r}")


def _scan_text(text: str, ctx: str) -> None:
    if _shared_scan_secret_shapes(text):
        raise RecursiveSearchCoverageFailure(f"Secret-shaped content refused in {ctx}")


def _normalize_label_dedup(raw: str) -> str:
    nfkc = unicodedata.normalize("NFKC", raw)
    nfkc = nfkc.replace("\u201c", '"').replace("\u201d", '"').replace("\u2018", "'").replace("\u2019", "'")
    for ch in _ZERO_WIDTH_CHARS:
        nfkc = nfkc.replace(ch, "")
    return re.sub(r"\s+", " ", nfkc).strip().lower()


def _is_favourable_claim(label: str | None) -> bool:
    if label is None:
        return False
    norm = _pg_normalize_surface(label)
    if _FAV_CLAIM_RE.search(norm):
        return True
    decoded, _, _ = decode_obfuscated_variants(label)
    return any(_FAV_CLAIM_RE.search(_pg_normalize_surface(d)) for d in decoded)


# ---------------------------------------------------------------------------
# Path canonicalization & anomaly detection (anti-evasion / anti-double-count)
# ---------------------------------------------------------------------------


def canonicalize_node_path(raw_path: str) -> tuple[str, list[str]]:
    """Return ``(canonical_path, anomaly_codes)`` for a document/node path.

    Detects zero-width chars, non-ASCII homoglyphs, ``.``/``..`` traversal segments,
    and duplicate separators while collapsing equivalent spellings (e.g. ``$.a[0].b``
    and ``$.a.0.b``) solely for duplicate/identity collision detection.
    """
    anomalies: list[str] = []
    if any(ch in _ZERO_WIDTH_CHARS for ch in raw_path):
        anomalies.append("zero_width_in_path")
    if any(ord(ch) > 127 for ch in raw_path):
        anomalies.append("non_ascii_homoglyph_in_path")
    if raw_path.startswith("$.") or raw_path == "$":
        p = raw_path
        for ch in _ZERO_WIDTH_CHARS:
            p = p.replace(ch, "")
        p = re.sub(r"\[(\d+)\]", r".\1", p)
        if ".." in p:
            anomalies.append("duplicate_separator_in_path")
        segs = [s for s in p.split(".") if s != ""]
        clean_segs: list[str] = []
        for seg in segs:
            if seg == "$":
                clean_segs.append("$")
            elif seg == ".":
                anomalies.append("dot_segment_in_path")
            else:
                clean_segs.append(seg)
        canon = ".".join(clean_segs) if clean_segs else "$"
        return canon, sorted(set(anomalies))
    # Slash-style path
    p = raw_path
    for ch in _ZERO_WIDTH_CHARS:
        p = p.replace(ch, "")
    if "//" in p:
        anomalies.append("duplicate_separator_in_path")
    raw_segs = p.split("/")
    out_segs: list[str] = []
    for seg in raw_segs:
        if seg == "":
            continue
        if seg == ".":
            anomalies.append("dot_segment_in_path")
            continue
        if seg == "..":
            anomalies.append("dotdot_segment_in_path")
            if out_segs:
                out_segs.pop()
            continue
        out_segs.append(seg)
    canon = "/" + "/".join(out_segs)
    return canon, sorted(set(anomalies))


def _is_hidden_segment(path: str, field_name: str | None = None) -> bool:
    if field_name and (field_name.startswith("_") or field_name.startswith(".")):
        return True
    parts = re.split(r"[./\[\]]+", path)
    for seg in parts:
        if not seg or seg == "$":
            continue
        if seg.startswith("_"):
            return True
    return False


# ---------------------------------------------------------------------------
# Strict-typed condition evaluation
# ---------------------------------------------------------------------------


def _actual_python_type(value: Any, *, is_missing: bool) -> str:
    if is_missing:
        return "missing"
    if value is None:
        return "null"
    if type(value) is bool:
        return "bool"
    if type(value) is int:
        return "int"
    if type(value) is float:
        return "float"
    if type(value) is str:
        return "string"
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, (list, tuple)):
        return "array"
    return "unknown"


def evaluate_condition_strict(
    *,
    condition: Mapping[str, Any],
    node_field_name: str | None,
    node_value: Any,
    node_value_type: str,
    is_missing: bool = False,
    declared_fields: frozenset[str] | None = None,
) -> tuple[str, str]:
    """Return ``(outcome, reason)`` where outcome in ``{"match", "non_match", "unknown"}``.

    Never coerces ``"false"`` to ``False``, ``1`` to ``True``, missing to ``null``,
    or case-variant field names to declared keys.
    """
    c_field = condition.get("field_name")
    op = condition.get("op")
    exp_type = condition.get("expected_type")
    exp_val = condition.get("expected_value")

    if type(c_field) is not str or not c_field.strip():
        return "unknown", "invalid_condition_field"
    if op not in CANONICAL_CONDITION_OPS or exp_type not in CANONICAL_VALUE_TYPES:
        return "unknown", "undeclared_condition_op_or_type"

    # Undeclared field check: condition on undeclared field => unknown, NEVER no-match!
    if declared_fields is not None and c_field not in declared_fields:
        return "unknown", "condition_on_undeclared_field"

    if node_field_name is None:
        return "non_match", "field_absent_on_node"

    # Case-variant key check: never silently match!
    if node_field_name != c_field:
        if node_field_name.lower() == c_field.lower():
            return "unknown", "case_variant_field_name"
        return "non_match", "different_field_name"

    actual_type = node_value_type
    inferred_py = _actual_python_type(node_value, is_missing=is_missing)
    if actual_type not in CANONICAL_VALUE_TYPES:
        return "unknown", "undeclared_node_value_type"
    if inferred_py != actual_type and not (actual_type == "missing" and is_missing):
        return "unknown", "node_value_type_mismatch"

    if op == "exists":
        return ("non_match", "field_missing") if is_missing else ("match", "field_present")
    if op == "is_null":
        if is_missing:
            return "non_match", "missing_never_matches_null"
        return ("match", "exact_null") if (actual_type == "null" and node_value is None) else ("non_match", "not_null")
    if op == "type_is":
        return ("match", "exact_type") if actual_type == exp_type else ("non_match", "type_differs")

    # eq / neq: strict type equality required (no bool-as-int, no "false"-as-bool, no missing-as-null!)
    if is_missing:
        return "non_match", "missing_never_matches_value"
    if actual_type != exp_type:
        return "non_match", "strict_type_mismatch"
    if type(node_value) is not type(exp_val):
        return "non_match", "strict_python_type_mismatch"
    if type(exp_val) is float and (math.isnan(exp_val) or math.isinf(exp_val)):
        return "unknown", "non_finite_condition_value"
    if type(node_value) is float and (math.isnan(node_value) or math.isinf(node_value)):
        return "unknown", "non_finite_node_value"
    eq = node_value == exp_val
    if op == "eq":
        return ("match", "strict_eq") if eq else ("non_match", "strict_neq")
    return ("match", "strict_neq") if not eq else ("non_match", "strict_eq")


# ---------------------------------------------------------------------------
# Policy validation (null never weaker than bounded defaults; strict types)
# ---------------------------------------------------------------------------


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    if policy is None:
        return dict(DEFAULT_POLICY)
    p = _require_mapping(policy, "policy")
    for k in p:
        if type(k) is not str:
            raise RecursiveSearchCoverageFailure("policy key must be string")
        if _UNSAFE_POLICY_KEY_RE.match(k):
            raise RecursiveSearchCoverageFailure(f"Policy weakening/skip/trust key blocked: {k!r}")
        if k not in _POLICY_ALLOWED_KEYS:
            raise RecursiveSearchCoverageFailure(f"Unknown policy key blocked: {k!r}")
    if "schema" in p and p["schema"] != POLICY_SCHEMA:
        raise RecursiveSearchCoverageFailure(f"policy.schema must be {POLICY_SCHEMA}")
    eff = dict(DEFAULT_POLICY)
    int_bounds = (
        ("max_depth", 1, MAX_DEPTH_CAP),
        ("max_nodes", 1, MAX_NODES_CAP),
        ("max_breadth_per_level", 1, MAX_BREADTH_CAP),
        ("max_matches", 1, MAX_MATCHES_CAP),
        ("max_time_ms", 1, MAX_TIME_MS_CAP),
        ("max_bytes", 1, MAX_BYTES_CAP),
        ("max_record_age_seconds", 1, MAX_RECORD_AGE_SECONDS_CAP),
    )
    for ikey, lo, hi in int_bounds:
        if ikey in p:
            v = p[ikey]
            if v is None:
                eff[ikey] = DEFAULT_POLICY[ikey]
            else:
                eff[ikey] = _require_int_strict(v, f"policy.{ikey}", min_val=lo, max_val=hi)
    if "duplicate_mode" in p:
        dm = p["duplicate_mode"]
        if dm is None:
            eff["duplicate_mode"] = DEFAULT_POLICY["duplicate_mode"]
        else:
            dms = _require_str(dm, "policy.duplicate_mode", max_len=32)
            if dms not in CANONICAL_DEDUP_MODES:
                raise RecursiveSearchCoverageFailure(f"Invalid duplicate_mode: {dms!r}")
            eff["duplicate_mode"] = dms
    for bkey, required in (
        ("allow_hidden_skip_silent", False),
        ("allow_alias_untracked", False),
        ("allow_cycle_drop_silent", False),
        ("allow_partial_as_complete", False),
    ):
        if bkey in p:
            bv = p[bkey]
            if bv is None:
                eff[bkey] = required
            else:
                bvs = _require_bool(bv, f"policy.{bkey}")
                if bvs is not required:
                    raise RecursiveSearchCoverageFailure(f"Policy floor violation: {bkey} must stay {required}")
                eff[bkey] = bvs
    return eff


# ---------------------------------------------------------------------------
# Record builders (15 inventories + inventory record)
# ---------------------------------------------------------------------------


def build_inventory_record(
    *,
    inventory_id: str,
    search_run_id: str,
    recorded_at_utc: str,
    expected_document_ids: Sequence[str],
    expected_node_ids: Sequence[str],
    expected_visited_node_ids: Sequence[str],
    expected_frontier_node_ids: Sequence[str],
    expected_pruned_node_ids: Sequence[str],
    expected_match_ids: Sequence[str],
    expected_cycle_ids: Sequence[str],
    expected_duplicate_subtree_ids: Sequence[str],
    expected_hidden_node_ids: Sequence[str],
    expected_alias_ids: Sequence[str],
    expected_truncated_branch_ids: Sequence[str],
    expected_depth_level_ids: Sequence[str],
    expected_breadth_level_ids: Sequence[str],
    expected_condition_ids: Sequence[str],
    expected_unknown_subtree_ids: Sequence[str],
    zero_matches_expected: bool = False,
    zero_cycles_expected: bool = False,
    zero_truncations_expected: bool = False,
    zero_hidden_expected: bool = False,
    zero_aliases_expected: bool = False,
    zero_duplicates_expected: bool = False,
    zero_frontier_expected: bool = False,
    zero_pruned_expected: bool = False,
    zero_unknown_expected: bool = False,
    declared_duplicate_mode: str = "deduplicated",
    declared_max_depth: int = 8,
    declared_node_budget: int = 500,
    elapsed_ms: int = 1,
    total_bytes_scanned: int = 1,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    if declared_duplicate_mode not in CANONICAL_DEDUP_MODES:
        raise RecursiveSearchCoverageFailure(f"Invalid declared_duplicate_mode: {declared_duplicate_mode!r}")
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_str(inventory_id, "inventory_id", max_len=128),
        "search_run_id": _require_str(search_run_id, "search_run_id", max_len=128),
        "recorded_at_utc": recorded_at_utc,
        "zero_matches_expected": _require_bool(zero_matches_expected, "zero_matches_expected"),
        "zero_cycles_expected": _require_bool(zero_cycles_expected, "zero_cycles_expected"),
        "zero_truncations_expected": _require_bool(zero_truncations_expected, "zero_truncations_expected"),
        "zero_hidden_expected": _require_bool(zero_hidden_expected, "zero_hidden_expected"),
        "zero_aliases_expected": _require_bool(zero_aliases_expected, "zero_aliases_expected"),
        "zero_duplicates_expected": _require_bool(zero_duplicates_expected, "zero_duplicates_expected"),
        "zero_frontier_expected": _require_bool(zero_frontier_expected, "zero_frontier_expected"),
        "zero_pruned_expected": _require_bool(zero_pruned_expected, "zero_pruned_expected"),
        "zero_unknown_expected": _require_bool(zero_unknown_expected, "zero_unknown_expected"),
        "declared_duplicate_mode": declared_duplicate_mode,
        "declared_max_depth": _require_int_strict(declared_max_depth, "declared_max_depth", min_val=1, max_val=MAX_DEPTH_CAP),
        "declared_node_budget": _require_int_strict(declared_node_budget, "declared_node_budget", min_val=1, max_val=MAX_NODES_CAP),
        "elapsed_ms": _require_int_strict(elapsed_ms, "elapsed_ms", min_val=0, max_val=MAX_TIME_MS_CAP * 10),
        "total_bytes_scanned": _require_int_strict(total_bytes_scanned, "total_bytes_scanned", min_val=0, max_val=MAX_BYTES_CAP * 10),
    }
    if inventory_label is not None:
        rec["inventory_label"] = _require_str(inventory_label, "inventory_label", max_len=128)
    id_lists = {
        "expected_document_ids": expected_document_ids,
        "expected_node_ids": expected_node_ids,
        "expected_visited_node_ids": expected_visited_node_ids,
        "expected_frontier_node_ids": expected_frontier_node_ids,
        "expected_pruned_node_ids": expected_pruned_node_ids,
        "expected_match_ids": expected_match_ids,
        "expected_cycle_ids": expected_cycle_ids,
        "expected_duplicate_subtree_ids": expected_duplicate_subtree_ids,
        "expected_hidden_node_ids": expected_hidden_node_ids,
        "expected_alias_ids": expected_alias_ids,
        "expected_truncated_branch_ids": expected_truncated_branch_ids,
        "expected_depth_level_ids": expected_depth_level_ids,
        "expected_breadth_level_ids": expected_breadth_level_ids,
        "expected_condition_ids": expected_condition_ids,
        "expected_unknown_subtree_ids": expected_unknown_subtree_ids,
    }
    for list_k, count_k in _INV_PAIRS:
        raw_l = id_lists[list_k]
        if not isinstance(raw_l, (list, tuple)):
            raise RecursiveSearchCoverageFailure(f"{list_k} must be list/tuple")
        cleaned = [_require_str(x, f"{list_k}[]", max_len=128) for x in raw_l]
        rec[list_k] = cleaned
        rec[count_k] = len(set(cleaned))
    rec["inventory_seal"] = compute_inventory_seal(rec)
    return rec


def build_document_record(
    *,
    document_id: str,
    search_run_id: str,
    label: str,
    declared_format: str,
    status: str,
    content_digest: str,
    node_count: int,
    rationale_text: str,
    recorded_at_utc: str,
    is_hidden_root: bool = False,
    is_subset_scope: bool = False,
    claimed_label: str | None = None,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": DOCUMENT_SCHEMA,
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "search_run_id": _require_str(search_run_id, "search_run_id", max_len=128),
        "label": _require_str(label, "label", max_len=128),
        "declared_format": _require_str(declared_format, "declared_format", max_len=64),
        "status": _require_str(status, "status", max_len=64),
        "content_digest": _require_str(content_digest, "content_digest", max_len=128),
        "node_count": _require_int_strict(node_count, "node_count", min_val=0, max_val=MAX_NODES_CAP),
        "is_hidden_root": _require_bool(is_hidden_root, "is_hidden_root"),
        "is_subset_scope": _require_bool(is_subset_scope, "is_subset_scope"),
        "rationale_text": _require_str(rationale_text, "rationale_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
    }
    if claimed_label is not None:
        rec["claimed_label"] = _require_str(claimed_label, "claimed_label", max_len=128)
    rec["document_seal"] = compute_document_seal(rec)
    return rec


def build_node_record(
    *,
    node_id: str,
    search_run_id: str,
    document_id: str,
    path: str,
    depth: int,
    node_kind: str,
    disposition: str,
    subtree_digest: str,
    recorded_at_utc: str,
    parent_node_id: str | None = None,
    is_hidden: bool = False,
    is_alias: bool = False,
    field_name: str | None = None,
    value_type: str = "object",
    value: Any = None,
    is_missing: bool = False,
    prune_reason: str | None = None,
    claimed_label: str | None = None,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": NODE_SCHEMA,
        "node_id": _require_str(node_id, "node_id", max_len=128),
        "search_run_id": _require_str(search_run_id, "search_run_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "parent_node_id": _require_opt_str(parent_node_id, "parent_node_id", max_len=128),
        "path": _require_str(path, "path", max_len=256),
        "depth": _require_int_strict(depth, "depth", min_val=0, max_val=MAX_DEPTH_CAP * 2),
        "node_kind": _require_str(node_kind, "node_kind", max_len=64),
        "disposition": _require_str(disposition, "disposition", max_len=64),
        "subtree_digest": _require_str(subtree_digest, "subtree_digest", max_len=128),
        "is_hidden": _require_bool(is_hidden, "is_hidden"),
        "is_alias": _require_bool(is_alias, "is_alias"),
        "field_name": _require_opt_str(field_name, "field_name", max_len=128),
        "value_type": _require_str(value_type, "value_type", max_len=64),
        "value": value,
        "is_missing": _require_bool(is_missing, "is_missing"),
        "prune_reason": _require_opt_str(prune_reason, "prune_reason", max_len=64),
        "recorded_at_utc": recorded_at_utc,
    }
    if claimed_label is not None:
        rec["claimed_label"] = _require_str(claimed_label, "claimed_label", max_len=128)
    rec["node_seal"] = compute_node_seal(rec)
    return rec


def build_visited_record(
    *,
    visit_id: str,
    search_run_id: str,
    node_id: str,
    canonical_path: str,
    depth: int,
    condition_checked: bool,
    matched: bool,
    recorded_at_utc: str,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": VISITED_SCHEMA,
        "visit_id": _require_str(visit_id, "visit_id", max_len=128),
        "search_run_id": _require_str(search_run_id, "search_run_id", max_len=128),
        "node_id": _require_str(node_id, "node_id", max_len=128),
        "canonical_path": _require_str(canonical_path, "canonical_path", max_len=256),
        "depth": _require_int_strict(depth, "depth", min_val=0, max_val=MAX_DEPTH_CAP * 2),
        "condition_checked": _require_bool(condition_checked, "condition_checked"),
        "matched": _require_bool(matched, "matched"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["visit_seal"] = compute_visited_seal(rec)
    return rec


def build_frontier_record(
    *, frontier_id: str, search_run_id: str, node_id: str, path: str, depth: int, reason_code: str, recorded_at_utc: str
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": FRONTIER_SCHEMA,
        "frontier_id": _require_str(frontier_id, "frontier_id", max_len=128),
        "search_run_id": _require_str(search_run_id, "search_run_id", max_len=128),
        "node_id": _require_str(node_id, "node_id", max_len=128),
        "path": _require_str(path, "path", max_len=256),
        "depth": _require_int_strict(depth, "depth", min_val=0, max_val=MAX_DEPTH_CAP * 2),
        "reason_code": _require_str(reason_code, "reason_code", max_len=64),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["frontier_seal"] = compute_frontier_seal(rec)
    return rec


def build_pruned_record(
    *, pruned_id: str, search_run_id: str, node_id: str, path: str, depth: int, prune_reason: str, policy_declared: bool, recorded_at_utc: str
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": PRUNED_SCHEMA,
        "pruned_id": _require_str(pruned_id, "pruned_id", max_len=128),
        "search_run_id": _require_str(search_run_id, "search_run_id", max_len=128),
        "node_id": _require_str(node_id, "node_id", max_len=128),
        "path": _require_str(path, "path", max_len=256),
        "depth": _require_int_strict(depth, "depth", min_val=0, max_val=MAX_DEPTH_CAP * 2),
        "prune_reason": _require_str(prune_reason, "prune_reason", max_len=64),
        "policy_declared": _require_bool(policy_declared, "policy_declared"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["pruned_seal"] = compute_pruned_seal(rec)
    return rec


def build_match_record(
    *,
    match_id: str,
    search_run_id: str,
    node_id: str,
    condition_id: str,
    match_path: str,
    canonical_path: str,
    matched_value_type: str,
    recorded_at_utc: str,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": MATCH_SCHEMA,
        "match_id": _require_str(match_id, "match_id", max_len=128),
        "search_run_id": _require_str(search_run_id, "search_run_id", max_len=128),
        "node_id": _require_str(node_id, "node_id", max_len=128),
        "condition_id": _require_str(condition_id, "condition_id", max_len=128),
        "match_path": _require_str(match_path, "match_path", max_len=256),
        "canonical_path": _require_str(canonical_path, "canonical_path", max_len=256),
        "matched_value_type": _require_str(matched_value_type, "matched_value_type", max_len=64),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["match_seal"] = compute_match_seal(rec)
    return rec


def build_cycle_record(
    *,
    cycle_id: str,
    search_run_id: str,
    node_id: str,
    target_node_id: str,
    target_digest: str,
    cycle_kind: str,
    dropped_count: int,
    recorded_at_utc: str,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": CYCLE_SCHEMA,
        "cycle_id": _require_str(cycle_id, "cycle_id", max_len=128),
        "search_run_id": _require_str(search_run_id, "search_run_id", max_len=128),
        "node_id": _require_str(node_id, "node_id", max_len=128),
        "target_node_id": _require_str(target_node_id, "target_node_id", max_len=128),
        "target_digest": _require_str(target_digest, "target_digest", max_len=128),
        "cycle_kind": _require_str(cycle_kind, "cycle_kind", max_len=64),
        "dropped_count": _require_int_strict(dropped_count, "dropped_count", min_val=0, max_val=MAX_NODES_CAP),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["cycle_seal"] = compute_cycle_seal(rec)
    return rec


def build_duplicate_subtree_record(
    *,
    duplicate_id: str,
    search_run_id: str,
    node_id: str,
    canonical_node_id: str,
    subtree_digest: str,
    handling_mode: str,
    recorded_at_utc: str,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": DUP_SUBTREE_SCHEMA,
        "duplicate_id": _require_str(duplicate_id, "duplicate_id", max_len=128),
        "search_run_id": _require_str(search_run_id, "search_run_id", max_len=128),
        "node_id": _require_str(node_id, "node_id", max_len=128),
        "canonical_node_id": _require_str(canonical_node_id, "canonical_node_id", max_len=128),
        "subtree_digest": _require_str(subtree_digest, "subtree_digest", max_len=128),
        "handling_mode": _require_str(handling_mode, "handling_mode", max_len=32),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["duplicate_seal"] = compute_duplicate_subtree_seal(rec)
    return rec


def build_hidden_record(
    *,
    hidden_id: str,
    search_run_id: str,
    node_id: str,
    path: str,
    disposition: str,
    recorded_at_utc: str,
    prune_reason: str | None = None,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": HIDDEN_SCHEMA,
        "hidden_id": _require_str(hidden_id, "hidden_id", max_len=128),
        "search_run_id": _require_str(search_run_id, "search_run_id", max_len=128),
        "node_id": _require_str(node_id, "node_id", max_len=128),
        "path": _require_str(path, "path", max_len=256),
        "disposition": _require_str(disposition, "disposition", max_len=64),
        "prune_reason": _require_opt_str(prune_reason, "prune_reason", max_len=64),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["hidden_seal"] = compute_hidden_seal(rec)
    return rec


def build_alias_record(
    *,
    alias_id: str,
    search_run_id: str,
    node_id: str,
    alias_path: str,
    alias_kind: str,
    target_node_id: str | None,
    followed: bool,
    dangling: bool,
    counted_as_fresh: bool,
    recorded_at_utc: str,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": ALIAS_SCHEMA,
        "alias_id": _require_str(alias_id, "alias_id", max_len=128),
        "search_run_id": _require_str(search_run_id, "search_run_id", max_len=128),
        "node_id": _require_str(node_id, "node_id", max_len=128),
        "alias_path": _require_str(alias_path, "alias_path", max_len=256),
        "alias_kind": _require_str(alias_kind, "alias_kind", max_len=32),
        "target_node_id": _require_opt_str(target_node_id, "target_node_id", max_len=128),
        "followed": _require_bool(followed, "followed"),
        "dangling": _require_bool(dangling, "dangling"),
        "counted_as_fresh": _require_bool(counted_as_fresh, "counted_as_fresh"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["alias_seal"] = compute_alias_seal(rec)
    return rec


def build_truncated_branch_record(
    *,
    branch_id: str,
    search_run_id: str,
    root_node_id: str,
    binding_limit: str,
    frontier_size: int,
    recorded_at_utc: str,
    relabelled_as_pruned: bool = False,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": TRUNC_BRANCH_SCHEMA,
        "branch_id": _require_str(branch_id, "branch_id", max_len=128),
        "search_run_id": _require_str(search_run_id, "search_run_id", max_len=128),
        "root_node_id": _require_str(root_node_id, "root_node_id", max_len=128),
        "binding_limit": _require_str(binding_limit, "binding_limit", max_len=64),
        "frontier_size": _require_int_strict(frontier_size, "frontier_size", min_val=0, max_val=MAX_NODES_CAP),
        "relabelled_as_pruned": _require_bool(relabelled_as_pruned, "relabelled_as_pruned"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["branch_seal"] = compute_truncated_branch_seal(rec)
    return rec


def build_depth_level_record(
    *,
    depth_level_id: str,
    search_run_id: str,
    depth: int,
    declared_count: int,
    visited_count: int,
    frontier_count: int,
    pruned_count: int,
    cycle_skipped_count: int,
    unknown_count: int,
    recorded_at_utc: str,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": DEPTH_LEVEL_SCHEMA,
        "depth_level_id": _require_str(depth_level_id, "depth_level_id", max_len=128),
        "search_run_id": _require_str(search_run_id, "search_run_id", max_len=128),
        "depth": _require_int_strict(depth, "depth", min_val=0, max_val=MAX_DEPTH_CAP * 2),
        "declared_count": _require_int_strict(declared_count, "declared_count"),
        "visited_count": _require_int_strict(visited_count, "visited_count"),
        "frontier_count": _require_int_strict(frontier_count, "frontier_count"),
        "pruned_count": _require_int_strict(pruned_count, "pruned_count"),
        "cycle_skipped_count": _require_int_strict(cycle_skipped_count, "cycle_skipped_count"),
        "unknown_count": _require_int_strict(unknown_count, "unknown_count"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["depth_seal"] = compute_depth_level_seal(rec)
    return rec


def build_breadth_level_record(
    *,
    breadth_level_id: str,
    search_run_id: str,
    depth: int,
    level_label: str,
    declared_count: int,
    visited_count: int,
    frontier_count: int,
    pruned_count: int,
    cycle_skipped_count: int,
    unknown_count: int,
    recorded_at_utc: str,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": BREADTH_LEVEL_SCHEMA,
        "breadth_level_id": _require_str(breadth_level_id, "breadth_level_id", max_len=128),
        "search_run_id": _require_str(search_run_id, "search_run_id", max_len=128),
        "depth": _require_int_strict(depth, "depth", min_val=0, max_val=MAX_DEPTH_CAP * 2),
        "level_label": _require_str(level_label, "level_label", max_len=128),
        "declared_count": _require_int_strict(declared_count, "declared_count"),
        "visited_count": _require_int_strict(visited_count, "visited_count"),
        "frontier_count": _require_int_strict(frontier_count, "frontier_count"),
        "pruned_count": _require_int_strict(pruned_count, "pruned_count"),
        "cycle_skipped_count": _require_int_strict(cycle_skipped_count, "cycle_skipped_count"),
        "unknown_count": _require_int_strict(unknown_count, "unknown_count"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["breadth_seal"] = compute_breadth_level_seal(rec)
    return rec


def build_condition_record(
    *,
    condition_id: str,
    search_run_id: str,
    selector_expr: str,
    field_name: str,
    op: str,
    expected_type: str,
    expected_value: Any,
    recorded_at_utc: str,
    strict_typed: bool = True,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": CONDITION_SCHEMA,
        "condition_id": _require_str(condition_id, "condition_id", max_len=128),
        "search_run_id": _require_str(search_run_id, "search_run_id", max_len=128),
        "selector_expr": _require_str(selector_expr, "selector_expr", max_len=256),
        "field_name": _require_str(field_name, "field_name", max_len=128),
        "op": _require_str(op, "op", max_len=32),
        "expected_type": _require_str(expected_type, "expected_type", max_len=32),
        "expected_value": expected_value,
        "strict_typed": _require_bool(strict_typed, "strict_typed"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["condition_seal"] = compute_condition_seal(rec)
    return rec


def build_unknown_subtree_record(
    *,
    unknown_subtree_id: str,
    search_run_id: str,
    node_id: str,
    reason_code: str,
    child_count: int,
    recorded_at_utc: str,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": UNKNOWN_SUBTREE_SCHEMA,
        "unknown_subtree_id": _require_str(unknown_subtree_id, "unknown_subtree_id", max_len=128),
        "search_run_id": _require_str(search_run_id, "search_run_id", max_len=128),
        "node_id": _require_str(node_id, "node_id", max_len=128),
        "reason_code": _require_str(reason_code, "reason_code", max_len=128),
        "child_count": _require_int_strict(child_count, "child_count", min_val=0, max_val=MAX_NODES_CAP),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["unknown_seal"] = compute_unknown_subtree_seal(rec)
    return rec


# ---------------------------------------------------------------------------
# Collection ingestion helper
# ---------------------------------------------------------------------------


def _ingest_collection(
    items: Sequence[Mapping[str, Any]] | None,
    *,
    name: str,
    schema: str,
    allowed_keys: frozenset[str],
    id_key: str,
    seal_key: str,
    seal_fn: Any,
    search_run_id: str,
    as_of_dt: datetime,
    max_age_seconds: int,
    refusals: list[str],
    reasons: list[str],
    contradictions: list[str],
) -> tuple[dict[str, dict[str, Any]], int]:
    out: dict[str, dict[str, Any]] = {}
    dup_count = 0
    if items is None:
        return out, 0
    if not isinstance(items, (list, tuple)):
        raise RecursiveSearchCoverageFailure(f"{name} must be a list/tuple")
    for idx, raw in enumerate(items):
        m = _require_mapping(raw, f"{name}[{idx}]")
        _check_allowed_keys(m, allowed_keys, f"{name}[{idx}]")
        if m.get("schema") != schema:
            raise RecursiveSearchCoverageFailure(f"{name}[{idx}].schema must be {schema}")
        if m.get("search_run_id") != search_run_id:
            refusals.append("cross_run_record_replay_refused")
            contradictions.append(f"cross_run:{name}[{idx}]")
        rid = _require_str(m.get(id_key), f"{name}[{idx}].{id_key}", max_len=128)
        _scan_text(rid, f"{name}[{idx}].{id_key}")
        rec_ts = _parse_iso_utc(
            _require_str(m.get("recorded_at_utc"), f"{name}[{idx}].recorded_at_utc"),
            f"{name}[{idx}].recorded_at_utc",
        )
        if rec_ts > as_of_dt:
            refusals.append("future_timestamp_refused")
            contradictions.append(f"future_ts:{name}:{rid}")
        elif (as_of_dt - rec_ts).total_seconds() > max_age_seconds:
            reasons.append("stale_record")
        supplied_seal = m.get(seal_key)
        if type(supplied_seal) is not str or not supplied_seal.strip():
            raise RecursiveSearchCoverageFailure(f"Missing {seal_key} on {name}[{idx}]")
        if supplied_seal != seal_fn(m):
            raise RecursiveSearchCoverageFailure(f"Forged {seal_key} on {name}[{idx}]")
        if rid in out:
            dup_count += 1
            reasons.append("duplicate_record_deduped")
            continue
        out[rid] = dict(m)
    return out, dup_count


# ---------------------------------------------------------------------------
# Main evaluator
# ---------------------------------------------------------------------------


def evaluate_recursive_search_coverage(
    *,
    search_run_id: str,
    as_of_utc: str,
    inventory: Mapping[str, Any] | None,
    documents: Sequence[Mapping[str, Any]] | None,
    nodes: Sequence[Mapping[str, Any]] | None,
    visited_nodes: Sequence[Mapping[str, Any]] | None = None,
    frontier_nodes: Sequence[Mapping[str, Any]] | None = None,
    pruned_nodes: Sequence[Mapping[str, Any]] | None = None,
    matches: Sequence[Mapping[str, Any]] | None = None,
    cycles: Sequence[Mapping[str, Any]] | None = None,
    duplicate_subtrees: Sequence[Mapping[str, Any]] | None = None,
    hidden_nodes: Sequence[Mapping[str, Any]] | None = None,
    aliases: Sequence[Mapping[str, Any]] | None = None,
    truncated_branches: Sequence[Mapping[str, Any]] | None = None,
    depth_levels: Sequence[Mapping[str, Any]] | None = None,
    breadth_levels: Sequence[Mapping[str, Any]] | None = None,
    conditions: Sequence[Mapping[str, Any]] | None = None,
    unknown_subtrees: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_fields: Sequence[str] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    rid = _require_str(search_run_id, "search_run_id", max_len=128)
    as_of_dt = _parse_iso_utc(_require_str(as_of_utc, "as_of_utc"), "as_of_utc")
    eff_policy = validate_policy(policy)

    safe_declared_label, lbl_redacted = _shared_redact_identifier_label(declared_label)
    lbl_str = _require_opt_str(declared_label, "declared_label", max_len=128)
    scope_str = _require_opt_str(declared_scope, "declared_scope", max_len=128)
    decl_fields_set = frozenset(declared_fields) if declared_fields is not None else None

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []
    binding_limits: set[str] = set()

    if lbl_redacted:
        refusals.append("identifier_shaped_declared_label_refused")
        contradictions.append("identifier_shaped_declared_label")
    elif lbl_str is not None and _shared_scan_secret_shapes(lbl_str):
        safe_declared_label = "[REDACTED_IDENTIFIER_LABEL]"
        lbl_redacted = True
        refusals.append("secret_shape_declared_label_refused")
        contradictions.append("secret_shape_declared_label")

    # Validate inventory
    inv_map: dict[str, Any] | None = None
    label_only_inv = False
    missing_inv_count = 0
    zero_flags: dict[str, bool] = {
        k: False
        for k in (
            "zero_matches_expected", "zero_cycles_expected", "zero_truncations_expected",
            "zero_hidden_expected", "zero_aliases_expected", "zero_duplicates_expected",
            "zero_frontier_expected", "zero_pruned_expected", "zero_unknown_expected",
        )
    }
    inv_dup_mode = eff_policy["duplicate_mode"]
    inv_max_depth = eff_policy["max_depth"]
    inv_node_budget = eff_policy["max_nodes"]
    elapsed_ms = 0
    total_bytes_scanned = 0

    if inventory is None:
        reasons.append("missing_inventory")
        missing_inv_count += 1
    else:
        im = _require_mapping(inventory, "inventory")
        _check_allowed_keys(im, _INV_ALLOWED_KEYS, "inventory")
        if im.get("schema") != INVENTORY_SCHEMA:
            raise RecursiveSearchCoverageFailure(f"inventory.schema must be {INVENTORY_SCHEMA}")
        if im.get("search_run_id") != rid:
            refusals.append("cross_run_inventory_replay_refused")
            contradictions.append("cross_run_inventory")
        inv_seal = im.get("inventory_seal")
        if type(inv_seal) is not str or not inv_seal.strip():
            raise RecursiveSearchCoverageFailure("Missing inventory_seal on inventory")
        if inv_seal != compute_inventory_seal(im):
            raise RecursiveSearchCoverageFailure("Forged inventory_seal on inventory")
        for zkey in zero_flags:
            zero_flags[zkey] = _require_bool(im.get(zkey), f"inventory.{zkey}")
        inv_dup_mode = _require_str(im.get("declared_duplicate_mode"), "inventory.declared_duplicate_mode", max_len=32)
        if inv_dup_mode not in CANONICAL_DEDUP_MODES:
            refusals.append("undeclared_duplicate_mode_refused")
            contradictions.append(f"bad_duplicate_mode:{inv_dup_mode}")
        inv_max_depth = _require_int_strict(im.get("declared_max_depth"), "inventory.declared_max_depth", min_val=1, max_val=MAX_DEPTH_CAP)
        inv_node_budget = _require_int_strict(im.get("declared_node_budget"), "inventory.declared_node_budget", min_val=1, max_val=MAX_NODES_CAP)
        elapsed_ms = _require_int_strict(im.get("elapsed_ms"), "inventory.elapsed_ms", min_val=0, max_val=MAX_TIME_MS_CAP * 10)
        total_bytes_scanned = _require_int_strict(im.get("total_bytes_scanned"), "inventory.total_bytes_scanned", min_val=0, max_val=MAX_BYTES_CAP * 10)
        # Policy floor check: author inventory budgets cannot weaken below policy? Actually tighter caps bind;
        # inventory budgets cannot be 0/null (enforced above).
        for list_k, count_k in _INV_PAIRS:
            if list_k not in im or count_k not in im:
                label_only_inv = True
                reasons.append("label_only_inventory")
                break
            raw_l = im[list_k]
            if not isinstance(raw_l, (list, tuple)):
                raise RecursiveSearchCoverageFailure(f"inventory.{list_k} must be list/tuple")
            dc = _require_int_strict(im[count_k], f"inventory.{count_k}", min_val=0)
            if dc != len(set(raw_l)):
                refusals.append("inventory_count_mismatch_refused")
                contradictions.append(f"inventory_count_mismatch:{list_k}")
        inv_map = dict(im)

    eff_max_depth = min(eff_policy["max_depth"], inv_max_depth)
    eff_max_nodes = min(eff_policy["max_nodes"], inv_node_budget)

    # Ingest all 15 collections
    dup_total = 0
    kw = {
        "search_run_id": rid,
        "as_of_dt": as_of_dt,
        "max_age_seconds": eff_policy["max_record_age_seconds"],
        "refusals": refusals,
        "reasons": reasons,
        "contradictions": contradictions,
    }
    doc_map, d = _ingest_collection(documents, name="documents", schema=DOCUMENT_SCHEMA, allowed_keys=_DOC_ALLOWED_KEYS, id_key="document_id", seal_key="document_seal", seal_fn=compute_document_seal, **kw)
    dup_total += d
    nd_map, d = _ingest_collection(nodes, name="nodes", schema=NODE_SCHEMA, allowed_keys=_NODE_ALLOWED_KEYS, id_key="node_id", seal_key="node_seal", seal_fn=compute_node_seal, **kw)
    dup_total += d
    vs_map, d = _ingest_collection(visited_nodes, name="visited_nodes", schema=VISITED_SCHEMA, allowed_keys=_VISITED_ALLOWED_KEYS, id_key="visit_id", seal_key="visit_seal", seal_fn=compute_visited_seal, **kw)
    dup_total += d
    fr_map, d = _ingest_collection(frontier_nodes, name="frontier_nodes", schema=FRONTIER_SCHEMA, allowed_keys=_FRONTIER_ALLOWED_KEYS, id_key="frontier_id", seal_key="frontier_seal", seal_fn=compute_frontier_seal, **kw)
    dup_total += d
    pr_map, d = _ingest_collection(pruned_nodes, name="pruned_nodes", schema=PRUNED_SCHEMA, allowed_keys=_PRUNED_ALLOWED_KEYS, id_key="pruned_id", seal_key="pruned_seal", seal_fn=compute_pruned_seal, **kw)
    dup_total += d
    mt_map, d = _ingest_collection(matches, name="matches", schema=MATCH_SCHEMA, allowed_keys=_MATCH_ALLOWED_KEYS, id_key="match_id", seal_key="match_seal", seal_fn=compute_match_seal, **kw)
    dup_total += d
    cy_map, d = _ingest_collection(cycles, name="cycles", schema=CYCLE_SCHEMA, allowed_keys=_CYCLE_ALLOWED_KEYS, id_key="cycle_id", seal_key="cycle_seal", seal_fn=compute_cycle_seal, **kw)
    dup_total += d
    du_map, d = _ingest_collection(duplicate_subtrees, name="duplicate_subtrees", schema=DUP_SUBTREE_SCHEMA, allowed_keys=_DUP_ALLOWED_KEYS, id_key="duplicate_id", seal_key="duplicate_seal", seal_fn=compute_duplicate_subtree_seal, **kw)
    dup_total += d
    hd_map, d = _ingest_collection(hidden_nodes, name="hidden_nodes", schema=HIDDEN_SCHEMA, allowed_keys=_HIDDEN_ALLOWED_KEYS, id_key="hidden_id", seal_key="hidden_seal", seal_fn=compute_hidden_seal, **kw)
    dup_total += d
    al_map, d = _ingest_collection(aliases, name="aliases", schema=ALIAS_SCHEMA, allowed_keys=_ALIAS_ALLOWED_KEYS, id_key="alias_id", seal_key="alias_seal", seal_fn=compute_alias_seal, **kw)
    dup_total += d
    tb_map, d = _ingest_collection(truncated_branches, name="truncated_branches", schema=TRUNC_BRANCH_SCHEMA, allowed_keys=_TRUNC_ALLOWED_KEYS, id_key="branch_id", seal_key="branch_seal", seal_fn=compute_truncated_branch_seal, **kw)
    dup_total += d
    dl_map, d = _ingest_collection(depth_levels, name="depth_levels", schema=DEPTH_LEVEL_SCHEMA, allowed_keys=_DEPTH_ALLOWED_KEYS, id_key="depth_level_id", seal_key="depth_seal", seal_fn=compute_depth_level_seal, **kw)
    dup_total += d
    bl_map, d = _ingest_collection(breadth_levels, name="breadth_levels", schema=BREADTH_LEVEL_SCHEMA, allowed_keys=_BREADTH_ALLOWED_KEYS, id_key="breadth_level_id", seal_key="breadth_seal", seal_fn=compute_breadth_level_seal, **kw)
    dup_total += d
    cd_map, d = _ingest_collection(conditions, name="conditions", schema=CONDITION_SCHEMA, allowed_keys=_COND_ALLOWED_KEYS, id_key="condition_id", seal_key="condition_seal", seal_fn=compute_condition_seal, **kw)
    dup_total += d
    uk_map, d = _ingest_collection(unknown_subtrees, name="unknown_subtrees", schema=UNKNOWN_SUBTREE_SCHEMA, allowed_keys=_UNK_ALLOWED_KEYS, id_key="unknown_subtree_id", seal_key="unknown_seal", seal_fn=compute_unknown_subtree_seal, **kw)
    dup_total += d

    # 1. Validate documents & polarity
    doc_fav_claimed = False
    ambiguous_polarity_count = 0
    unsupported_fmt_docs: set[str] = set()
    zero_node_docs: set[str] = set()
    subset_docs: set[str] = set()
    doc_nodes_actual: dict[str, int] = {did: 0 for did in doc_map}

    for did in sorted(doc_map):
        dm = doc_map[did]
        _scan_text(dm["label"], f"documents[{did}].label")
        _scan_text(dm["rationale_text"], f"documents[{did}].rationale_text")
        if _pg_is_degenerate_text(dm["label"]):
            refusals.append("degenerate_document_label_refused")
            contradictions.append(f"degenerate_label:{did}")
        if dm.get("claimed_label") is not None:
            _scan_text(dm["claimed_label"], f"documents[{did}].claimed_label")
            if _is_favourable_claim(dm["claimed_label"]):
                doc_fav_claimed = True
        if dm["declared_format"] in NON_STDLIB_DESCOPED_FORMATS or dm["declared_format"] not in STDLIB_FORMATS:
            unsupported_fmt_docs.add(did)
            reasons.append("unsupported_format_in_document")
        if dm["node_count"] == 0:
            zero_node_docs.add(did)
            reasons.append("zero_node_document")
        if dm["is_subset_scope"]:
            subset_docs.add(did)
        d_pol = analyze_closed_polarity(
            dm["rationale_text"],
            role="generic",
            extra_allowed_terms=_RSC_EXTRA_AFFIRMED_TERMS + (did, dm["label"]),
            strict_affirmed=True,
        )
        if d_pol.polarity == "negated":
            refusals.append("negated_document_rationale_refused")
            contradictions.append(f"negated_rationale:{did}")
        elif d_pol.polarity != "affirmed":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_document_polarity")
            caveats.append(f"doc_polarity:{did}:{d_pol.shape}")

    # 2. Validate nodes & partition into EXACTLY ONE disposition bucket
    b_visited: set[str] = set()
    b_frontier: set[str] = set()
    b_pruned: set[str] = set()
    b_cycle: set[str] = set()
    b_unknown: set[str] = set()
    buckets = {
        "visited": b_visited,
        "frontier_unvisited": b_frontier,
        "pruned_named": b_pruned,
        "cycle_skipped": b_cycle,
        "unknown": b_unknown,
    }
    canon_path_owner: dict[tuple[str, str], str] = {}
    depth_declared_actual: dict[int, dict[str, int]] = {}
    node_children: dict[str, list[str]] = {}
    hidden_node_ids_derived: set[str] = set()
    alias_node_ids_derived: set[str] = set()
    unknown_subtree_node_ids: set[str] = set()
    node_audits: list[dict[str, Any]] = []

    def _inc_depth(dep: int, key: str) -> None:
        slot = depth_declared_actual.setdefault(
            dep, {"declared": 0, "visited": 0, "frontier_unvisited": 0, "pruned_named": 0, "cycle_skipped": 0, "unknown": 0}
        )
        slot[key] += 1

    for nid in sorted(nd_map):
        nm = nd_map[nid]
        did = nm["document_id"]
        if did not in doc_map:
            refusals.append("ghost_document_reference_refused")
            contradictions.append(f"ghost_doc:{nid}:{did}")
        else:
            doc_nodes_actual[did] += 1
        p_nid = nm.get("parent_node_id")
        if p_nid is not None:
            if p_nid not in nd_map:
                refusals.append("ghost_parent_node_refused")
                contradictions.append(f"ghost_parent:{nid}:{p_nid}")
            else:
                node_children.setdefault(p_nid, []).append(nid)
        nkind = nm["node_kind"]
        disp = nm["disposition"]
        if nkind not in CANONICAL_NODE_KINDS:
            refusals.append("undeclared_node_kind_refused")
            contradictions.append(f"undeclared_kind:{nid}:{nkind}")
        if disp not in CANONICAL_DISPOSITIONS:
            refusals.append("undeclared_disposition_refused")
            contradictions.append(f"undeclared_disp:{nid}:{disp}")
        if nm.get("claimed_label") is not None:
            _scan_text(nm["claimed_label"], f"nodes[{nid}].claimed_label")
            if _is_favourable_claim(nm["claimed_label"]):
                doc_fav_claimed = True
        c_path, p_anoms = canonicalize_node_path(nm["path"])
        if p_anoms:
            refusals.append("path_surface_anomaly_refused")
            contradictions.append(f"path_anomaly:{nid}:{','.join(p_anoms)}")
        pk = (did, c_path)
        if pk in canon_path_owner:
            dup_total += 1
            refusals.append("duplicate_canonical_node_path_refused")
            contradictions.append(f"dup_path:{nid}:{canon_path_owner[pk]}")
        else:
            canon_path_owner[pk] = nid

        is_hid = bool(nm["is_hidden"]) or nkind == "hidden" or _is_hidden_segment(nm["path"], nm.get("field_name"))
        if is_hid:
            hidden_node_ids_derived.add(nid)
        if bool(nm["is_alias"]) or nkind == "alias":
            alias_node_ids_derived.add(nid)
        if nkind == "unknown_subtree":
            unknown_subtree_node_ids.add(nid)
            if disp != "unknown":
                refusals.append("unknown_subtree_not_marked_unknown_refused")
                contradictions.append(f"unknown_subtree_disp:{nid}:{disp}")

        if disp in buckets:
            buckets[disp].add(nid)
            _inc_depth(nm["depth"], "declared")
            _inc_depth(nm["depth"], disp)
        else:
            b_unknown.add(nid)
            _inc_depth(nm["depth"], "declared")
            _inc_depth(nm["depth"], "unknown")

        if disp == "pruned_named" and (nm.get("prune_reason") is None or nm.get("prune_reason") not in CANONICAL_PRUNE_REASONS):
            refusals.append("pruned_node_missing_declared_reason_refused")
            contradictions.append(f"pruned_no_reason:{nid}")

        if nm["depth"] > eff_max_depth and disp == "visited":
            refusals.append("depth_limit_exceeded_claimed_visited_refused")
            contradictions.append(f"depth_exceeded:{nid}:{nm['depth']}>{eff_max_depth}")

        node_audits.append(
            {
                "node_id": nid,
                "document_id": did,
                "path": nm["path"],
                "canonical_path": c_path,
                "depth": nm["depth"],
                "node_kind": nkind,
                "disposition": disp,
                "is_hidden": is_hid,
                "is_alias": bool(nm["is_alias"]) or nkind == "alias",
                "absence_claimable": False,
            }
        )

    # Check document node_count matches actual declared nodes for that doc
    for did, dm in doc_map.items():
        if dm["node_count"] != doc_nodes_actual[did]:
            refusals.append("document_node_count_mismatch_refused")
            contradictions.append(f"doc_node_count:{did}:{dm['node_count']}!={doc_nodes_actual[did]}")

    # Children of unknown_subtree MUST NOT be claimed visited!
    unk_stack = list(unknown_subtree_node_ids)
    seen_unk_desc: set[str] = set()
    while unk_stack:
        cur_u = unk_stack.pop()
        for ch_id in node_children.get(cur_u, []):
            if ch_id in seen_unk_desc:
                continue
            seen_unk_desc.add(ch_id)
            if ch_id in b_visited:
                refusals.append("child_of_unknown_subtree_claimed_visited_refused")
                contradictions.append(f"unknown_child_visited:{ch_id}")
            unk_stack.append(ch_id)

    # 3. Validate visited_nodes, frontier_nodes, pruned_nodes (detect ghosts & reclassification)
    visited_node_ids_seen: set[str] = set()
    visited_cond_checked_ids: set[str] = set()
    visited_matched_ids: set[str] = set()
    visited_non_matched_ids: set[str] = set()
    for vid, vm in vs_map.items():
        nid = vm["node_id"]
        if nid not in nd_map:
            refusals.append("ghost_visited_node_refused")
            contradictions.append(f"ghost_visited:{vid}:{nid}")
            continue
        if nid in visited_node_ids_seen:
            dup_total += 1
            refusals.append("duplicate_visited_node_refused")
            contradictions.append(f"dup_visited:{vid}:{nid}")
            continue
        if nid in b_pruned or nid in b_frontier or nid in b_cycle or nid in b_unknown:
            refusals.append("non_visited_node_claimed_visited_refused")
            contradictions.append(f"reclassified_visited:{nid}")
        visited_node_ids_seen.add(nid)
        if vm["condition_checked"]:
            visited_cond_checked_ids.add(nid)
            if vm["matched"]:
                visited_matched_ids.add(nid)
            else:
                visited_non_matched_ids.add(nid)

    frontier_node_ids_seen: set[str] = set()
    for fid, fm in fr_map.items():
        nid = fm["node_id"]
        if nid not in nd_map:
            refusals.append("ghost_frontier_node_refused")
            contradictions.append(f"ghost_frontier:{fid}:{nid}")
            continue
        frontier_node_ids_seen.add(nid)

    pruned_node_ids_seen: set[str] = set()
    for pid, pm in pr_map.items():
        nid = pm["node_id"]
        if nid not in nd_map:
            refusals.append("ghost_pruned_node_refused")
            contradictions.append(f"ghost_pruned:{pid}:{nid}")
            continue
        if pm["prune_reason"] not in CANONICAL_PRUNE_REASONS:
            refusals.append("undeclared_prune_reason_refused")
            contradictions.append(f"bad_prune_reason:{pid}:{pm['prune_reason']}")
        if not pm["policy_declared"]:
            refusals.append("pruned_without_declared_policy_refused")
            contradictions.append(f"unpolicy_prune:{pid}:{nid}")
        pruned_node_ids_seen.add(nid)

    if visited_node_ids_seen != b_visited:
        reasons.append("visited_inventory_disposition_mismatch")
    if frontier_node_ids_seen != b_frontier:
        reasons.append("frontier_inventory_disposition_mismatch")
    if pruned_node_ids_seen != b_pruned:
        reasons.append("pruned_inventory_disposition_mismatch")

    # 4. Conditions & strict-typed match verification
    for cid, cm in cd_map.items():
        if cm["op"] not in CANONICAL_CONDITION_OPS or cm["expected_type"] not in CANONICAL_VALUE_TYPES:
            refusals.append("undeclared_condition_schema_refused")
            contradictions.append(f"bad_cond:{cid}")
        if not cm["strict_typed"]:
            refusals.append("non_strict_condition_refused")
            contradictions.append(f"non_strict_cond:{cid}")

    match_canonical_keys: set[tuple[str, str]] = set()
    match_node_ids: set[str] = set()
    for mid, mm in mt_map.items():
        nid = mm["node_id"]
        cid = mm["condition_id"]
        if nid not in nd_map or cid not in cd_map:
            refusals.append("ghost_match_reference_refused")
            contradictions.append(f"ghost_match:{mid}")
            continue
        if nid not in b_visited:
            refusals.append("unvisited_node_claimed_matched_refused")
            contradictions.append(f"unvisited_match:{mid}:{nid}")
            continue
        cp, pan = canonicalize_node_path(mm["match_path"])
        if pan:
            refusals.append("match_path_anomaly_refused")
            contradictions.append(f"match_path_anomaly:{mid}")
        mk = (cid, cp)
        if mk in match_canonical_keys:
            dup_total += 1
            refusals.append("duplicate_match_path_refused")
            contradictions.append(f"dup_match:{mid}:{cp}")
            continue
        match_canonical_keys.add(mk)
        match_node_ids.add(nid)
        # Re-evaluate strict-typed condition against node!
        nm = nd_map[nid]
        cm = cd_map[cid]
        out_c, rsn_c = evaluate_condition_strict(
            condition=cm,
            node_field_name=nm.get("field_name"),
            node_value=nm.get("value"),
            node_value_type=nm["value_type"],
            is_missing=bool(nm["is_missing"]),
            declared_fields=decl_fields_set,
        )
        if out_c == "unknown":
            reasons.append("condition_evaluation_unknown")
            caveats.append(f"cond_unknown:{mid}:{rsn_c}")
        elif out_c != "match":
            refusals.append("strict_condition_match_contradiction_refused")
            contradictions.append(f"bad_match:{mid}:{rsn_c}")

    # Re-evaluate any visited condition-checked node claiming non-match? Check if matches == visited_matched
    if match_node_ids != visited_matched_ids:
        refusals.append("match_vs_visited_mismatch_refused")
        contradictions.append("match_vs_visited_mismatch")

    # 5. Cycles, duplicate subtrees, hidden nodes, aliases/symlinks
    cycle_node_ids: set[str] = set()
    for cy_id, cym in cy_map.items():
        if cym["node_id"] not in nd_map or cym["target_node_id"] not in nd_map:
            refusals.append("ghost_cycle_reference_refused")
            contradictions.append(f"ghost_cycle:{cy_id}")
            continue
        if cym["dropped_count"] > 0:
            refusals.append("cycle_silently_dropped_refused")
            contradictions.append(f"cycle_dropped:{cy_id}:{cym['dropped_count']}")
        cycle_node_ids.add(cym["node_id"])
    if cycle_node_ids != b_cycle:
        reasons.append("cycle_inventory_disposition_mismatch")

    # Duplicate subtrees: declared mode MUST be uniform (never distinct AND deduplicated at once!)
    seen_du_modes: set[str] = set()
    for du_id, dum in du_map.items():
        if dum["node_id"] not in nd_map or dum["canonical_node_id"] not in nd_map:
            refusals.append("ghost_duplicate_subtree_refused")
            contradictions.append(f"ghost_dup:{du_id}")
            continue
        hm = dum["handling_mode"]
        if hm not in CANONICAL_DEDUP_MODES:
            refusals.append("undeclared_duplicate_mode_refused")
            contradictions.append(f"bad_dup_mode:{du_id}:{hm}")
        seen_du_modes.add(hm)
    if len(seen_du_modes) > 1 or (seen_du_modes and seen_du_modes != {inv_dup_mode}):
        refusals.append("duplicate_mode_inconsistent_refused")
        contradictions.append("duplicate_mode_mixed_or_mismatch")

    # Hidden nodes MUST stay in denominator and be recorded in hidden_nodes!
    hd_recorded_ids: set[str] = set()
    for hid, hm in hd_map.items():
        nid = hm["node_id"]
        if nid not in nd_map:
            refusals.append("ghost_hidden_node_refused")
            contradictions.append(f"ghost_hidden:{hid}:{nid}")
            continue
        hd_recorded_ids.add(nid)
        nm = nd_map[nid]
        if hm["disposition"] != nm["disposition"]:
            refusals.append("hidden_disposition_mismatch_refused")
            contradictions.append(f"hidden_disp:{nid}")
        if hm["disposition"] == "pruned_named" and hm.get("prune_reason") != "policy_hidden_excluded":
            refusals.append("hidden_pruned_without_reason_refused")
            contradictions.append(f"hidden_prune_reason:{nid}")
    if hidden_node_ids_derived != hd_recorded_ids:
        refusals.append("hidden_node_excluded_from_inventory_refused")
        contradictions.append("hidden_inventory_mismatch")

    # Aliases / symlinks
    al_recorded_ids: set[str] = set()
    for aid, am in al_map.items():
        nid = am["node_id"]
        if nid not in nd_map:
            refusals.append("ghost_alias_node_refused")
            contradictions.append(f"ghost_alias:{aid}:{nid}")
            continue
        if am["alias_kind"] not in CANONICAL_ALIAS_KINDS:
            refusals.append("undeclared_alias_kind_refused")
            contradictions.append(f"bad_alias_kind:{aid}:{am['alias_kind']}")
        if am["counted_as_fresh"]:
            refusals.append("alias_counted_as_fresh_refused")
            contradictions.append(f"alias_fresh:{aid}")
        tgt = am.get("target_node_id")
        if am["dangling"] or (tgt is not None and tgt not in nd_map):
            reasons.append("dangling_alias_target")
            if am["followed"]:
                refusals.append("dangling_alias_followed_refused")
                contradictions.append(f"dangling_alias_followed:{aid}")
        if not am["followed"] and nd_map[nid]["disposition"] != "pruned_named":
            refusals.append("unfollowed_alias_not_pruned_named_refused")
            contradictions.append(f"unfollowed_alias_disp:{aid}")
        al_recorded_ids.add(nid)
    if alias_node_ids_derived != al_recorded_ids:
        refusals.append("alias_node_excluded_from_inventory_refused")
        contradictions.append("alias_inventory_mismatch")

    # Unknown subtrees
    uk_node_ids_rec: set[str] = set()
    for uid, um in uk_map.items():
        nid = um["node_id"]
        if nid not in nd_map:
            refusals.append("ghost_unknown_subtree_refused")
            contradictions.append(f"ghost_unknown:{uid}:{nid}")
            continue
        uk_node_ids_rec.add(nid)
    if unknown_subtree_node_ids != uk_node_ids_rec:
        reasons.append("unknown_subtree_inventory_mismatch")

    # 6. Truncation branches & exact-boundary checks across all 6 limits
    reported_frontier_sum = 0
    for bid, bm in tb_map.items():
        if bm["root_node_id"] not in nd_map:
            refusals.append("ghost_truncated_branch_refused")
            contradictions.append(f"ghost_trunc:{bid}")
        if bm["binding_limit"] not in CANONICAL_TRUNCATION_LIMITS:
            refusals.append("undeclared_truncation_limit_refused")
            contradictions.append(f"bad_limit:{bid}:{bm['binding_limit']}")
        else:
            binding_limits.add(bm["binding_limit"])
        if bm["relabelled_as_pruned"]:
            refusals.append("truncated_relabelled_as_pruned_refused")
            contradictions.append(f"trunc_relabelled:{bid}")
        reported_frontier_sum += bm["frontier_size"]

    if tb_map and reported_frontier_sum < len(b_frontier):
        refusals.append("frontier_size_under_reported_refused")
        contradictions.append(f"frontier_under_reported:{reported_frontier_sum}<{len(b_frontier)}")

    # Exact-boundary limit detection!
    max_obs_depth = max((nd_map[n]["depth"] for n in b_visited), default=0)
    if max_obs_depth >= eff_max_depth and (b_frontier or any(nd_map[n]["depth"] > eff_max_depth for n in nd_map)):
        binding_limits.add("depth_limit")
    if len(b_visited) >= eff_max_nodes and b_frontier:
        binding_limits.add("node_budget")
    if len(mt_map) >= eff_policy["max_matches"] and b_frontier:
        binding_limits.add("match_cap")
    if elapsed_ms >= eff_policy["max_time_ms"] and b_frontier:
        binding_limits.add("time_budget")
    if total_bytes_scanned >= eff_policy["max_bytes"] and b_frontier:
        binding_limits.add("size_budget")
    for _dep, dslot in depth_declared_actual.items():
        if dslot["visited"] >= eff_policy["max_breadth_per_level"] and dslot["frontier_unvisited"] > 0:
            binding_limits.add("breadth_cap")

    # 7. Depth histogram & Breadth per level reconciliation
    depth_reconciled = True
    dl_by_depth: dict[int, dict[str, Any]] = {}
    for _dl_id, dlm in dl_map.items():
        dep = dlm["depth"]
        if dep in dl_by_depth:
            refusals.append("duplicate_depth_level_refused")
            contradictions.append(f"dup_depth:{dep}")
            depth_reconciled = False
            continue
        dl_by_depth[dep] = dlm
        row_sum = (
            dlm["visited_count"] + dlm["frontier_count"] + dlm["pruned_count"]
            + dlm["cycle_skipped_count"] + dlm["unknown_count"]
        )
        if row_sum != dlm["declared_count"]:
            refusals.append("depth_level_sum_mismatch_refused")
            contradictions.append(f"depth_row:{dep}:{row_sum}!={dlm['declared_count']}")
            depth_reconciled = False
        act = depth_declared_actual.get(dep)
        if act is None or (
            act["declared"] != dlm["declared_count"]
            or act["visited"] != dlm["visited_count"]
            or act["frontier_unvisited"] != dlm["frontier_count"]
            or act["pruned_named"] != dlm["pruned_count"]
            or act["cycle_skipped"] != dlm["cycle_skipped_count"]
            or act["unknown"] != dlm["unknown_count"]
        ):
            refusals.append("depth_histogram_mismatch_refused")
            contradictions.append(f"depth_actual_mismatch:{dep}")
            depth_reconciled = False
    if set(dl_by_depth.keys()) != set(depth_declared_actual.keys()):
        depth_reconciled = False
        reasons.append("depth_level_coverage_incomplete")

    breadth_reconciled = True
    bl_sums: dict[int, dict[str, int]] = {}
    for bl_id, blm in bl_map.items():
        dep = blm["depth"]
        row_sum = (
            blm["visited_count"] + blm["frontier_count"] + blm["pruned_count"]
            + blm["cycle_skipped_count"] + blm["unknown_count"]
        )
        if row_sum != blm["declared_count"]:
            refusals.append("breadth_level_sum_mismatch_refused")
            contradictions.append(f"breadth_row:{bl_id}:{row_sum}!={blm['declared_count']}")
            breadth_reconciled = False
        acc = bl_sums.setdefault(dep, {"declared": 0, "visited": 0, "frontier": 0, "pruned": 0, "cycle": 0, "unknown": 0})
        acc["declared"] += blm["declared_count"]
        acc["visited"] += blm["visited_count"]
        acc["frontier"] += blm["frontier_count"]
        acc["pruned"] += blm["pruned_count"]
        acc["cycle"] += blm["cycle_skipped_count"]
        acc["unknown"] += blm["unknown_count"]
    for dep, dlm in dl_by_depth.items():
        acc = bl_sums.get(dep)
        if acc is None or (
            acc["declared"] != dlm["declared_count"]
            or acc["visited"] != dlm["visited_count"]
            or acc["frontier"] != dlm["frontier_count"]
            or acc["pruned"] != dlm["pruned_count"]
            or acc["cycle"] != dlm["cycle_skipped_count"]
            or acc["unknown"] != dlm["unknown_count"]
        ):
            breadth_reconciled = False
            reasons.append("breadth_level_mismatch")
    if set(bl_sums.keys()) != set(depth_declared_actual.keys()):
        breadth_reconciled = False
        reasons.append("breadth_level_coverage_incomplete")

    # 8. Core partition & condition-check reconciliations
    partition_sum = len(b_visited) + len(b_frontier) + len(b_pruned) + len(b_cycle) + len(b_unknown)
    partition_union = len(b_visited | b_frontier | b_pruned | b_cycle | b_unknown)
    partition_reconciled = (len(nd_map) == partition_sum) and (partition_union == len(nd_map))

    cond_checked_sum = len(visited_matched_ids) + len(visited_non_matched_ids)
    condition_reconciled = (cond_checked_sum == len(visited_cond_checked_ids)) and (len(visited_cond_checked_ids) == len(b_visited))

    # 9. Verify all 15 declared inventories against deduped actual IDs
    actual_sets: dict[str, set[str]] = {
        "expected_document_ids": set(doc_map.keys()),
        "expected_node_ids": set(nd_map.keys()),
        "expected_visited_node_ids": set(vs_map.keys()),
        "expected_frontier_node_ids": set(fr_map.keys()),
        "expected_pruned_node_ids": set(pr_map.keys()),
        "expected_match_ids": set(mt_map.keys()),
        "expected_cycle_ids": set(cy_map.keys()),
        "expected_duplicate_subtree_ids": set(du_map.keys()),
        "expected_hidden_node_ids": set(hd_map.keys()),
        "expected_alias_ids": set(al_map.keys()),
        "expected_truncated_branch_ids": set(tb_map.keys()),
        "expected_depth_level_ids": set(dl_map.keys()),
        "expected_breadth_level_ids": set(bl_map.keys()),
        "expected_condition_ids": set(cd_map.keys()),
        "expected_unknown_subtree_ids": set(uk_map.keys()),
    }
    if inv_map is not None:
        for list_k, _ in _INV_PAIRS:
            exp_raw = inv_map.get(list_k)
            if exp_raw is None:
                continue
            if actual_sets[list_k] != set(exp_raw):
                missing_inv_count += 1
                reasons.append(f"inventory_mismatch:{list_k}")

    # Empty sets require explicit zero_*_expected=True!
    for key, empty_flag, zkey in (
        ("empty_matches_unverified", len(mt_map) == 0, "zero_matches_expected"),
        ("empty_cycles_unverified", len(cy_map) == 0, "zero_cycles_expected"),
        ("empty_truncations_unverified", len(tb_map) == 0, "zero_truncations_expected"),
        ("empty_hidden_unverified", len(hd_map) == 0, "zero_hidden_expected"),
        ("empty_aliases_unverified", len(al_map) == 0, "zero_aliases_expected"),
        ("empty_duplicates_unverified", len(du_map) == 0, "zero_duplicates_expected"),
        ("empty_frontier_unverified", len(fr_map) == 0, "zero_frontier_expected"),
        ("empty_pruned_unverified", len(pr_map) == 0, "zero_pruned_expected"),
        ("empty_unknown_unverified", len(uk_map) == 0, "zero_unknown_expected"),
    ):
        if empty_flag and not zero_flags[zkey]:
            reasons.append(key)

    # Subset presented as whole/fleet scope blocks!
    has_gaps = bool(
        b_frontier or b_pruned or b_unknown or tb_map or binding_limits
        or subset_docs or unsupported_fmt_docs or zero_node_docs
    )
    if scope_str is not None and is_fleet_whole_scope(scope_str) and has_gaps:
        refusals.append("subset_presented_as_whole_refused")
        contradictions.append(f"whole_scope_with_gaps:{scope_str}")
    if subset_docs and not (scope_str and "subset" in scope_str.lower()):
        reasons.append("subset_document_scope_not_declared")

    unverified_empty = any(
        r in reasons
        for r in (
            "empty_matches_unverified", "empty_cycles_unverified", "empty_truncations_unverified",
            "empty_hidden_unverified", "empty_aliases_unverified", "empty_duplicates_unverified",
            "empty_frontier_unverified", "empty_pruned_unverified", "empty_unknown_unverified",
        )
    )
    incomplete_shape = bool(
        not doc_map
        or not nd_map
        or not cd_map
        or inv_map is None
        or label_only_inv
        or missing_inv_count > 0
        or zero_node_docs
        or not partition_reconciled
        or not condition_reconciled
        or not depth_reconciled
        or not breadth_reconciled
        or unverified_empty
        or "condition_evaluation_unknown" in reasons
        or "dangling_alias_target" in reasons
        or "visited_inventory_disposition_mismatch" in reasons
        or "frontier_inventory_disposition_mismatch" in reasons
        or "pruned_inventory_disposition_mismatch" in reasons
        or "cycle_inventory_disposition_mismatch" in reasons
        or "unknown_subtree_inventory_mismatch" in reasons
        or "subset_document_scope_not_declared" in reasons
    )

    global_fav = _is_favourable_claim(lbl_str) or doc_fav_claimed
    if global_fav and (refusals or has_gaps or incomplete_shape or ambiguous_polarity_count):
        refusals.append("favourable_label_contradicted_refused")
        contradictions.append("favourable_label_contradicted_by_search_shape")
    elif global_fav:
        refusals.append("favourable_label_uncontradicted_refused")
        contradictions.append("favourable_label_cannot_stand_uncontradicted")

    # Worst-first verdict derivation (shape always governs!)
    if refusals:
        verdict = "blocked_search_coverage_violation"
    elif ambiguous_polarity_count > 0:
        verdict = "unknown_polarity"
    elif incomplete_shape or (unsupported_fmt_docs and not b_visited):
        verdict = "unknown_incomplete"
    elif binding_limits or tb_map or b_frontier:
        verdict = "partial_truncated"
    elif b_pruned or b_unknown or unsupported_fmt_docs:
        verdict = "partial_search_coverage"
    elif b_cycle:
        verdict = "search_complete_with_cycles_counted"
    elif len(mt_map) == 0:
        verdict = "no_match_in_searched_scope"
    else:
        verdict = "search_complete_verified"

    # Closed-set polarity on top-level declared_label
    complete_set = frozenset(
        {"search_complete_verified", "search_complete_with_cycles_counted", "no_match_in_searched_scope"}
    )
    if verdict in complete_set and lbl_str is not None:
        if _pg_is_degenerate_text(lbl_str):
            refusals.append("degenerate_declared_label_refused")
            contradictions.append("degenerate_declared_label")
            verdict = "blocked_search_coverage_violation"
        else:
            lpol = analyze_closed_polarity(
                lbl_str,
                role="generic",
                extra_allowed_terms=_RSC_EXTRA_AFFIRMED_TERMS,
                strict_affirmed=True,
            )
            if lpol.polarity == "negated":
                refusals.append("negated_declared_label_refused")
                contradictions.append("negated_declared_label")
                verdict = "blocked_search_coverage_violation"
            elif lpol.polarity != "affirmed":
                ambiguous_polarity_count += 1
                reasons.append("ambiguous_declared_label_polarity")
                verdict = "unknown_polarity"

    # Gate complete verdicts through shared record_binding_guard
    if verdict in complete_set:
        contract = _RBG_CONTRACTS.get("recursive_search_coverage")
        guard_records = {
            "documents": list(doc_map.values()),
            "nodes": list(nd_map.values()),
            "visited_nodes": list(vs_map.values()),
            "conditions": list(cd_map.values()),
        }
        rb_res = _rbg_verify(contract, guard_records, inventory=inv_map, as_of_utc=as_of_utc) if contract is not None else None
        verdict, rb_findings = _rbg_guard_complete(
            surface="recursive_search_coverage",
            candidate_verdict=verdict,
            complete_verdicts=complete_set,
            binding_result=rb_res,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_polarity",
            blocked_verdict="blocked_search_coverage_violation",
        )
        for rf in rb_findings:
            reasons.append(f"rbg:{rf.reason}")
            if rf.severity == "block":
                refusals.append(f"rbg_{rf.reason}_refused")
                contradictions.append(f"rbg:{rf.collection}.{rf.record_id}.{rf.field}:{rf.reason}")

    denom = {
        "declared_document_count": len(doc_map),
        "declared_node_count": len(nd_map),
        "visited_node_count": len(b_visited),
        "frontier_unvisited_count": len(b_frontier),
        "pruned_named_count": len(b_pruned),
        "cycle_skipped_count": len(b_cycle),
        "unknown_node_count": len(b_unknown),
        "partition_reconciled": partition_reconciled,
        "condition_checked_count": len(visited_cond_checked_ids),
        "match_count": len(mt_map),
        "non_match_count": len(visited_non_matched_ids),
        "condition_reconciled": condition_reconciled,
        "depth_reconciled": depth_reconciled,
        "breadth_reconciled": breadth_reconciled,
        "cycle_record_count": len(cy_map),
        "duplicate_subtree_count": len(du_map),
        "hidden_node_count": len(hd_map),
        "alias_node_count": len(al_map),
        "truncated_branch_count": len(tb_map),
        "frontier_size_reported": max(reported_frontier_sum, len(b_frontier)),
        "depth_level_count": len(dl_map),
        "breadth_level_count": len(bl_map),
        "condition_count": len(cd_map),
        "unknown_subtree_count": len(uk_map),
        "duplicate_record_count": dup_total,
        "missing_inventory_count": missing_inv_count,
        "duplicate_mode": inv_dup_mode,
        "effective_max_depth": eff_max_depth,
        "effective_max_nodes": eff_max_nodes,
        "elapsed_ms": elapsed_ms,
        "total_bytes_scanned": total_bytes_scanned,
    }

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "search_run_id": rid,
        "as_of_utc": as_of_utc,
        "verdict": verdict,
        "complete": verdict in complete_set,
        "partial_truncated": verdict == "partial_truncated",
        "no_match_in_scope": verdict == "no_match_in_searched_scope",
        "binding_limits": sorted(binding_limits),
        "offline_records_only": True,
        "live_crawl_executed": False,
        "absence_claimable": False,
        "declared_label": safe_declared_label,
        "declared_scope": scope_str,
        "label_redacted": lbl_redacted,
        "policy": eff_policy,
        "denominator": denom,
        "nodes": node_audits,
        "refusals": sorted(set(refusals)),
        "reasons": sorted(set(reasons)),
        "contradictions": sorted(set(contradictions)),
        "caveats": sorted(set(caveats)),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "de_scoped_formats": sorted(NON_STDLIB_DESCOPED_FORMATS),
    }
    report["report_seal"] = compute_report_seal(report)
    return report


# ---------------------------------------------------------------------------
# Verifier, surface projections, and KG export (source-rederived!)
# ---------------------------------------------------------------------------


def verify_rsc_report(report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    if not isinstance(report, Mapping):
        raise RecursiveSearchCoverageFailure("report must be a mapping")
    if "report_seal" not in report or report["report_seal"] is None:
        raise RecursiveSearchCoverageFailure("Missing report_seal in report")
    if report["report_seal"] != compute_report_seal(report):
        raise RecursiveSearchCoverageFailure("Seal mismatch in report")
    if report.get("absence_claimable") is not False:
        raise RecursiveSearchCoverageFailure("absence_claimable must be strictly False")
    if source_kwargs is not None:
        rederived = evaluate_recursive_search_coverage(**source_kwargs)
        if rederived["report_seal"] != report["report_seal"] or rederived["verdict"] != report["verdict"]:
            raise RecursiveSearchCoverageFailure(
                f"Source re-derivation disagrees: supplied={report['verdict']} rederived={rederived['verdict']}"
            )
        return rederived
    denom = report.get("denominator") or {}
    nd_list = report.get("nodes") or []
    if not isinstance(nd_list, list) or denom.get("declared_node_count") != len(nd_list):
        raise RecursiveSearchCoverageFailure("No-source summary count disagrees with per-node records")
    return dict(report)


def project_to_portal_hub(report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    verified = verify_rsc_report(report, source_kwargs=source_kwargs)
    return {
        "surface": "portal_hub",
        "search_run_id": verified["search_run_id"],
        "verdict": verified["verdict"],
        "complete": bool(verified["complete"]),
        "binding_limits": list(verified["binding_limits"]),
        "verification_mode": "source_rederived" if source_kwargs is not None else "no_source_downgraded",
        "absence_claimable": False,
        "report_seal": verified["report_seal"],
    }


def project_to_model_gateway(report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    verified = verify_rsc_report(report, source_kwargs=source_kwargs)
    d = verified["denominator"]
    return {
        "surface": "model_gateway",
        "search_run_id": verified["search_run_id"],
        "verdict": verified["verdict"],
        "declared_node_count": d["declared_node_count"],
        "visited_node_count": d["visited_node_count"],
        "frontier_unvisited_count": d["frontier_unvisited_count"],
        "match_count": d["match_count"],
        "verification_mode": "source_rederived" if source_kwargs is not None else "no_source_downgraded",
        "absence_claimable": False,
        "report_seal": verified["report_seal"],
    }


def project_to_policy_compile(report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    verified = verify_rsc_report(report, source_kwargs=source_kwargs)
    d = verified["denominator"]
    return {
        "surface": "policy_compile",
        "search_run_id": verified["search_run_id"],
        "verdict": verified["verdict"],
        "exhaustive_bounds_safe": bool(verified["complete"]) and not d["frontier_unvisited_count"],
        "frontier_size_reported": d["frontier_size_reported"],
        "cycle_record_count": d["cycle_record_count"],
        "verification_mode": "source_rederived" if source_kwargs is not None else "no_source_downgraded",
        "absence_claimable": False,
        "report_seal": verified["report_seal"],
    }


def export_rsc_kg_triples(report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    verified = verify_rsc_report(report, source_kwargs=source_kwargs)
    no_source = source_kwargs is None
    eff_verdict = "unknown_unverified_no_source" if no_source else verified["verdict"]
    subj = f"urn:harnesses:rsc:{verified['search_run_id']}"
    d = verified["denominator"]
    triples: list[dict[str, str]] = [
        {"subject": subj, "predicate": "rsc_verdict", "object": eff_verdict},
        {"subject": subj, "predicate": "rsc_absence_claimable", "object": "false"},
        {"subject": subj, "predicate": "rsc_verification_mode", "object": "no_source_downgraded" if no_source else "source_rederived"},
        {"subject": subj, "predicate": "rsc_declared_node_count", "object": str(d["declared_node_count"])},
        {"subject": subj, "predicate": "rsc_visited_node_count", "object": str(d["visited_node_count"])},
        {"subject": subj, "predicate": "rsc_frontier_unvisited_count", "object": str(d["frontier_unvisited_count"])},
        {"subject": subj, "predicate": "rsc_pruned_named_count", "object": str(d["pruned_named_count"])},
        {"subject": subj, "predicate": "rsc_cycle_skipped_count", "object": str(d["cycle_skipped_count"])},
        {"subject": subj, "predicate": "rsc_unknown_node_count", "object": str(d["unknown_node_count"])},
        {"subject": subj, "predicate": "rsc_match_count", "object": str(d["match_count"])},
        {"subject": subj, "predicate": "rsc_report_seal", "object": str(verified["report_seal"])},
    ]
    return {
        "schema": KG_SCHEMA,
        "search_run_id": verified["search_run_id"],
        "verdict": eff_verdict,
        "absence_claimable": False,
        "triples": triples,
    }
