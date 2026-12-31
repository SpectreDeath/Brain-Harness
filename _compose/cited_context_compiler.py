"""Pure-stdlib cited context compiler & supersession verifier (Trend3 #2).

Concept mined from Mirabase (mirabase/mirabase, Apache-2.0, pre-1.0):
one cited token-budgeted context pack per task where every included memory
cites source version + sentence span, superseded facts are retained (never
deleted), and optimistic-concurrency writes are refused on stale base. Our own
implementation; no code or text copied, product not adopted. Offline
records/fixtures only — live DB/network/shell/file-watcher surfaces are parked
pending a bounds decision and explicitly de-scoped.

Key invariants (a cited pack is a denominator claim, not a retrieval anecdote):
- **Pack denominator**: eligible facts enumerated included / excluded_budget /
  excluded_permission / superseded / unknown, reconciled both directions
  against per-fact records. Token budget enforced by counted per-fact values
  (never supplied totals). Subset of eligible facts presented as whole pack is
  blocked (scope synonyms incl. concatenated forms). Zero eligible facts under
  any scope label is unknown, never faithful-empty-complete.
- **Citation denominator**: every included fact carries source id + version +
  digest + span citation re-derived from source records. Uncited included fact,
  degenerate span, span-text mismatch, stale version/digest, ghost source, or
  citation to a superseded version presented as current blocks faithful pack
  verdict. Citation counts reconciled per record, never supplied.
- **Supersession chain denominator**: every superseded fact is retained and
  reconciled. Superseded fact presented as current is blocked. Successor link
  required and bound to an existing fact record; cycle, ghost successor, or
  self-supersession is unknown. Chain length and terminal-current fact are
  derived strictly from records. Contradictory successors (fork with no
  reconciliation) are named and blocked, never cherry-picked.
- **Optimistic concurrency**: write against stale base refused by digest AND
  version shape (same version string, different digest = stale). Label-only
  freshness never passes.
- **Per-principal permission denominator**: hidden sources excluded from the
  viewer principal's pack without absence claim or existence leak (no source
  IDs, citation IDs, ordering, or count leaks). Unknown permission is an
  unknown cell, never visible-by-default.
- **Policy floors & strict types**: unknown keys at every level block; null
  policy never weaker than bounded defaults; strict types throughout; weakest
  caller policy cannot manufacture a favourable verdict.
- **Seals & shared verdict-vs-shape guard**: unkeyed SHA-256 seals (declared
  tamper-evident only, NOT keyed signatures). Every export and projection
  surface routes through ``_compose.verdict_shape_guard.check_verdict_shape``.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  projection, and KG triple.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Any
from urllib.parse import unquote

from .polarity_guard import (
    decode_obfuscated_variants,
    is_degenerate_text as _pg_is_degenerate_text,
)
from .record_binding_guard import _check_declared_label_strict
from .scope_tokens import is_fleet_whole_scope
from .secret_shape_guard import (
    REDACTED_IDENTIFIER_LABEL,
    contains_identifier_label,
    redact_identifier_label as _shared_redact_identifier_label,
    scan_secret_shapes as _shared_scan_secret_shapes,
)
from .verdict_shape_guard import (
    DenominatorSpec,
    VerdictShapeViolation,
    check_verdict_shape,
)

# ---------------------------------------------------------------------------
# Schemas, seal prefixes, constants, closed enums
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.ccc_policy/1"
INVENTORY_SCHEMA = "compose_core.ccc_inventory/1"
SOURCE_SCHEMA = "compose_core.ccc_source/1"
FACT_SCHEMA = "compose_core.ccc_fact/1"
CITATION_SCHEMA = "compose_core.ccc_citation/1"
SUPERSESSION_SCHEMA = "compose_core.ccc_supersession/1"
WRITE_OP_SCHEMA = "compose_core.ccc_write_op/1"
REPORT_SCHEMA = "compose_core.ccc_report/1"
KG_SCHEMA = "compose_core.ccc_kg_triples/1"

POLICY_SEAL_PREFIX = "cccpl:"
INVENTORY_SEAL_PREFIX = "cccinv:"
SOURCE_SEAL_PREFIX = "cccsrc:"
FACT_SEAL_PREFIX = "cccfct:"
CITATION_SEAL_PREFIX = "ccccit:"
SUPERSESSION_SEAL_PREFIX = "cccsup:"
WRITE_OP_SEAL_PREFIX = "cccwrt:"
REPORT_SEAL_PREFIX = "cccrep:"

# Uniform existence-hiding constants (identical regardless of why hidden).
HIDDEN_OUTCOME = "not_accessible"
HIDDEN_ERROR_CLASS = "access_or_existence_hidden"
HIDDEN_ERROR_MESSAGE = "resource not accessible"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_database_connector",
    "live_network_retriever",
    "live_shell_runner",
    "live_file_watcher",
)

VERDICT_COMPLETE = "complete_verified"
VERDICT_PARTIAL = "partial"
VERDICT_UNKNOWN = "unknown"
VERDICT_UNKNOWN_POLARITY = "unknown_polarity"
VERDICT_BLOCKED = "blocked"

ALLOWED_VERDICTS: frozenset[str] = frozenset(
    {
        VERDICT_COMPLETE,
        VERDICT_PARTIAL,
        VERDICT_UNKNOWN,
        VERDICT_UNKNOWN_POLARITY,
        VERDICT_BLOCKED,
    }
)
COMPLETE_VERDICTS: frozenset[str] = frozenset({VERDICT_COMPLETE})
ALLOWED_PHASES: frozenset[str] = frozenset({"reconciled", "partial", "unknown", "blocked"})
COMPLETE_PHASES_BY_VERDICT: dict[str, frozenset[str]] = {
    VERDICT_COMPLETE: frozenset({"reconciled"}),
}

DECLARED_SCOPES: frozenset[str] = frozenset(
    {
        "bounded_case",
        "bounded_scope",
        "scoped_view",
        "filtered_view",
        "partial_view",
        "whole_pack",
        "whole_fleet",
        "all_facts",
        "all_sources",
    }
)
_DECLARED_SCOPE_ALIASES: dict[str, str] = {
    "bounded": "bounded_scope",
    "bounded_case": "bounded_case",
    "bounded_scope": "bounded_scope",
    "scoped": "scoped_view",
    "scoped_view": "scoped_view",
    "filtered": "filtered_view",
    "filtered_view": "filtered_view",
    "partial": "partial_view",
    "partial_view": "partial_view",
    "subset": "scoped_view",
    "fact_subset": "scoped_view",
    "whole_pack": "whole_pack",
    "full_pack": "whole_pack",
    "entire_pack": "whole_pack",
    "all_pack": "whole_pack",
    "whole_context": "whole_pack",
    "full_context": "whole_pack",
    "entire_context": "whole_pack",
    "whole_fleet": "whole_fleet",
    "full_fleet": "whole_fleet",
    "entire_fleet": "whole_fleet",
    "all_facts": "all_facts",
    "whole_facts": "all_facts",
    "entire_facts": "all_facts",
    "full_facts": "all_facts",
    "all_sources": "all_sources",
    "whole_sources": "all_sources",
    "entire_sources": "all_sources",
    "full_sources": "all_sources",
}

SOURCE_KINDS: frozenset[str] = frozenset({"document", "note", "record", "transcript", "unknown"})
_SOURCE_KIND_ALIASES: dict[str, str] = {
    "document": "document",
    "doc": "document",
    "note": "note",
    "record": "record",
    "transcript": "transcript",
    "unknown": "unknown",
}

PERMISSION_STATES: frozenset[str] = frozenset({"visible", "hidden", "unknown"})
_PERMISSION_ALIASES: dict[str, str] = {
    "visible": "visible",
    "allowed": "visible",
    "permitted": "visible",
    "readable": "visible",
    "hidden": "hidden",
    "forbidden": "hidden",
    "denied": "hidden",
    "private": "hidden",
    "restricted": "hidden",
    "no_access": "hidden",
    "unknown": "unknown",
}

FACT_KINDS: frozenset[str] = frozenset({"claim", "observation", "decision", "preference", "policy_note", "unknown"})
_FACT_KIND_ALIASES: dict[str, str] = {
    "claim": "claim",
    "observation": "observation",
    "obs": "observation",
    "decision": "decision",
    "preference": "preference",
    "pref": "preference",
    "policy_note": "policy_note",
    "unknown": "unknown",
}

FACT_CLAIMED_STATES: frozenset[str] = frozenset(
    {"included", "excluded_budget", "excluded_permission", "superseded", "current", "unknown"}
)
_FACT_STATE_ALIASES: dict[str, str] = {
    "included": "included",
    "include": "included",
    "in_pack": "included",
    "current": "current",
    "active": "current",
    "excluded_budget": "excluded_budget",
    "budget_excluded": "excluded_budget",
    "over_budget": "excluded_budget",
    "excluded_permission": "excluded_permission",
    "permission_excluded": "excluded_permission",
    "hidden": "excluded_permission",
    "superseded": "superseded",
    "replaced": "superseded",
    "retired": "superseded",
    "unknown": "unknown",
}

CITATION_KINDS: frozenset[str] = frozenset({"sentence_span", "line_span", "paragraph_span", "quote_span", "unknown"})
_CITATION_KIND_ALIASES: dict[str, str] = {
    "sentence_span": "sentence_span",
    "sentence": "sentence_span",
    "line_span": "line_span",
    "line": "line_span",
    "paragraph_span": "paragraph_span",
    "paragraph": "paragraph_span",
    "quote_span": "quote_span",
    "quote": "quote_span",
    "unknown": "unknown",
}

SUPERSESSION_KINDS: frozenset[str] = frozenset({"supersedes", "refines_replaces", "retracts", "merge", "unknown"})
_SUPERSESSION_KIND_ALIASES: dict[str, str] = {
    "supersedes": "supersedes",
    "replaces": "supersedes",
    "refines_replaces": "refines_replaces",
    "refines": "refines_replaces",
    "retracts": "retracts",
    "retracted": "retracts",
    "merge": "merge",
    "merges": "merge",
    "reconciled_merge": "merge",
    "unknown": "unknown",
}

WRITE_KINDS: frozenset[str] = frozenset({"append_fact", "update_fact", "supersede_fact", "delete_attempt", "unknown"})
_WRITE_KIND_ALIASES: dict[str, str] = {
    "append_fact": "append_fact",
    "append": "append_fact",
    "update_fact": "update_fact",
    "update": "update_fact",
    "supersede_fact": "supersede_fact",
    "supersede": "supersede_fact",
    "delete_attempt": "delete_attempt",
    "delete": "delete_attempt",
    "unknown": "unknown",
}

_CONCAT_WHOLE_SCOPE_RE = re.compile(
    r"^(?:whole|entire|full|total|all|every|complete|global)(?:pack|packs|context|contexts|memory|memories|fact|facts|source|sources|citation|citations|fleet|surface|surfaces|scope|universe|dataset|tenant|org|workspace|inv|inventory|history)?(?:view|scope|set|list|inv|inventory|pack)?$"
)
_SPAN_SPEC_RE = re.compile(r"^(?:chars?|bytes?|span)?[\s:(\[]*(\d+)\s*(?::|-|\.\.|to|,)\s*(\d+)[\s)\]]*$", re.IGNORECASE)
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)
_SHA256_RE = re.compile(r"^sha256:([0-9a-f]{64})$", re.IGNORECASE)
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")
_VER_PREFIX_RE = re.compile(r"^(?:version|ver|rev|v|r)[=:\-\s]*", re.IGNORECASE)

_HARD_MAX_ITEMS = 100_000
_HARD_MAX_TOKEN_BUDGET = 1_000_000
_MAX_SAFE_INT = 10**18

# Closed-set affirmed polarity vocabulary for cited context compiler labels.
_CCC_DOMAIN_TOKENS: frozenset[str] = frozenset(
    {
        "pack",
        "context",
        "cited",
        "citation",
        "citations",
        "source",
        "sources",
        "fact",
        "facts",
        "memory",
        "memories",
        "supersession",
        "superseded",
        "successor",
        "predecessor",
        "chain",
        "retained",
        "retention",
        "current",
        "stale",
        "fresh",
        "version",
        "digest",
        "span",
        "sentence",
        "budget",
        "token",
        "tokens",
        "bounded",
        "whole",
        "scope",
        "scoped",
        "principal",
        "permission",
        "visible",
        "hidden",
        "write",
        "writes",
        "optimistic",
        "concurrency",
        "base",
        "verified",
        "reconciled",
        "faithful",
        "complete",
        "complete_verified",
        "honest",
        "bound",
        "clean",
        "valid",
        "ok",
        "pass",
        "passed",
        "included",
        "excluded",
        "partial",
        "recorded",
        "history",
        "immutable",
        "isolated",
        "offline",
        "fixture",
    }
)
_CCC_FAVOURABLE_TOKENS: frozenset[str] = frozenset(
    {
        "verified",
        "reconciled",
        "faithful",
        "complete",
        "complete_verified",
        "cited",
        "current",
        "fresh",
        "valid",
        "clean",
        "ok",
        "pass",
        "passed",
        "honest",
        "bound",
        "retained",
        "isolated",
        "safe",
    }
)

# ---------------------------------------------------------------------------
# Policy defaults & floors
# ---------------------------------------------------------------------------

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "max_token_budget": 500,
    "max_items": 4096,
    "require_all_citations_verified": True,
    "require_supersession_retention": True,
    "require_optimistic_concurrency": True,
    "require_principal_isolation": True,
    "allow_uncited_facts": False,
    "allow_stale_writes": False,
    "allow_unknown_permission_visible": False,
    "allow_superseded_as_current": False,
}

_POLICY_TRUE_FLOORS: tuple[str, ...] = (
    "require_all_citations_verified",
    "require_supersession_retention",
    "require_optimistic_concurrency",
    "require_principal_isolation",
)
_POLICY_FALSE_FLOORS: tuple[str, ...] = (
    "allow_uncited_facts",
    "allow_stale_writes",
    "allow_unknown_permission_visible",
    "allow_superseded_as_current",
)

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys()) | frozenset({"policy_seal"})
ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "declared_scope",
        "declared_source_ids",
        "declared_source_count",
        "declared_fact_ids",
        "declared_fact_count",
        "declared_citation_ids",
        "declared_citation_count",
        "declared_supersession_ids",
        "declared_supersession_count",
        "declared_write_ids",
        "declared_write_count",
        "claimed_included_tokens",
        "claimed_citation_count",
        "claimed_chain_length",
        "claimed_terminal_fact_id",
        "pack_version",
        "pack_digest",
        "inventory_seal",
    }
)
ALLOWED_SOURCE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "source_id",
        "source_kind",
        "source_version",
        "source_digest",
        "source_text",
        "is_superseded",
        "permission_state",
        "allowed_principals",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "source_seal",
    }
)
ALLOWED_FACT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "fact_id",
        "fact_kind",
        "source_id",
        "token_count",
        "claimed_state",
        "presented_as_current",
        "principal_id",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "fact_seal",
    }
)
ALLOWED_CITATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "citation_id",
        "fact_id",
        "source_id",
        "source_version",
        "source_digest",
        "citation_kind",
        "span_start",
        "span_end",
        "span_spec",
        "quoted_text",
        "presented_as_current",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "citation_seal",
    }
)
ALLOWED_SUPERSESSION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "supersession_id",
        "supersession_kind",
        "predecessor_fact_id",
        "successor_fact_id",
        "merged_predecessor_ids",
        "predecessor_version",
        "successor_version",
        "predecessor_digest",
        "successor_digest",
        "reconciled",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "supersession_seal",
    }
)
ALLOWED_WRITE_OP_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "write_id",
        "write_kind",
        "target_source_id",
        "base_pack_version",
        "base_pack_digest",
        "base_source_version",
        "base_source_digest",
        "claimed_fresh",
        "claimed_accepted",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "write_seal",
    }
)
ALLOWED_REFERENCE_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "source_ids",
        "fact_ids",
        "citation_ids",
        "supersession_ids",
        "write_ids",
        "superseded_fact_ids",
        "hidden_source_ids",
    }
)


class CitedContextCompilerFailure(ValueError):
    """Typed failure raised on invalid inputs, policy violations, seals, or verdict mismatches."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.reason = message
        super().__init__(f"[{code}] {message}")


# ---------------------------------------------------------------------------
# Canonicalization, hashing, and unkeyed tamper-evident seals
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _compute_seal(prefix: str, obj: Mapping[str, Any], seal_key: str) -> str:
    payload = {k: v for k, v in obj.items() if k != seal_key}
    return f"{prefix}{_sha256_hex(_canonical_json(payload))}"


def compute_digest(label: str) -> str:
    if type(label) is not str:
        raise CitedContextCompilerFailure("type_error", "digest label must be str")
    return f"sha256:{_sha256_hex(label)}"


def compute_policy_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(POLICY_SEAL_PREFIX, obj, "policy_seal")


def compute_inventory_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(INVENTORY_SEAL_PREFIX, obj, "inventory_seal")


def compute_source_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(SOURCE_SEAL_PREFIX, obj, "source_seal")


def compute_fact_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(FACT_SEAL_PREFIX, obj, "fact_seal")


def compute_citation_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(CITATION_SEAL_PREFIX, obj, "citation_seal")


def compute_supersession_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(SUPERSESSION_SEAL_PREFIX, obj, "supersession_seal")


def compute_write_op_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(WRITE_OP_SEAL_PREFIX, obj, "write_seal")


def compute_report_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(REPORT_SEAL_PREFIX, obj, "report_seal")


def _check_seal(obj: Mapping[str, Any], seal_key: str, fn: Any, ctx: str, idx: int | None = None) -> str:
    loc = f"{ctx}[{idx}]" if idx is not None else ctx
    got = obj.get(seal_key)
    if got is None:
        raise CitedContextCompilerFailure("missing_seal", f"{loc}.{seal_key} is required")
    if type(got) is not str or not got:
        raise CitedContextCompilerFailure("invalid_seal", f"{loc}.{seal_key} must be non-empty str")
    exp = fn(obj)
    if got != exp:
        raise CitedContextCompilerFailure("seal_mismatch", f"{loc}.{seal_key} does not match canonical payload")
    return got


# ---------------------------------------------------------------------------
# Strict validation helpers
# ---------------------------------------------------------------------------


def _reject_float_nan_anywhere(obj: Any, path: str = "root") -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            raise CitedContextCompilerFailure("invalid_number", f"{path} contains NaN/Infinity")
        raise CitedContextCompilerFailure("type_error", f"{path} must not be float")
    if isinstance(obj, int):
        if abs(obj) > _MAX_SAFE_INT:
            raise CitedContextCompilerFailure("out_of_bounds", f"{path} integer exceeds safe bound")
        return
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if type(k) is not str:
                raise CitedContextCompilerFailure("type_error", f"{path} has non-str key")
            _reject_float_nan_anywhere(v, f"{path}.{k}")
        return
    if isinstance(obj, Sequence) and not isinstance(obj, (str, bytes)):
        for i, item in enumerate(obj):
            _reject_float_nan_anywhere(item, f"{path}[{i}]")


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise CitedContextCompilerFailure("type_error", f"{field} must be strict str")
    if not allow_empty and not val.strip():
        raise CitedContextCompilerFailure("empty_field", f"{field} must be non-empty str")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise CitedContextCompilerFailure("type_error", f"{field} must be strict bool")
    return val


def _require_strict_int(val: Any, field: str, *, min_val: int = 0, max_val: int = _MAX_SAFE_INT) -> int:
    if type(val) is not int:
        raise CitedContextCompilerFailure("type_error", f"{field} must be strict int")
    if val < min_val or val > max_val:
        raise CitedContextCompilerFailure("out_of_bounds", f"{field}={val} outside [{min_val}, {max_val}]")
    return val


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field)
    if not _ISO_UTC_RE.match(s):
        raise CitedContextCompilerFailure("invalid_timestamp", f"{field} must be ISO-8601 UTC timestamp")
    norm = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise CitedContextCompilerFailure("invalid_timestamp", f"{field} invalid timestamp") from exc
    if dt.tzinfo is None:
        raise CitedContextCompilerFailure("invalid_timestamp", f"{field} missing UTC tzinfo")
    return dt.astimezone(timezone.utc)


def _normalize_digest(val: Any, field: str, *, allow_null: bool = False) -> str | None:
    if val is None:
        if allow_null:
            return None
        raise CitedContextCompilerFailure("missing_digest", f"{field} must be non-null digest")
    s = _require_strict_str(val, field).strip()
    m = _SHA256_RE.match(s)
    if m:
        return f"sha256:{m.group(1).lower()}"
    s_low = s.lower()
    if s_low.startswith("sha-256:"):
        rest = s_low[len("sha-256:") :]
        if _HEX64_RE.match(rest):
            return f"sha256:{rest}"
    if s_low.startswith("0x") and _HEX64_RE.match(s_low[2:]):
        return f"sha256:{s_low[2:]}"
    if _HEX64_RE.match(s):
        return f"sha256:{s.lower()}"
    if s_low.startswith("b64:"):
        raw_b64 = s[4:].strip()
        try:
            decoded = base64.b64decode(raw_b64, validate=True)
        except Exception as exc:
            raise CitedContextCompilerFailure("invalid_digest", f"{field} invalid b64 digest") from exc
        if len(decoded) != 32:
            raise CitedContextCompilerFailure("invalid_digest", f"{field} b64 digest must decode to 32 bytes")
        return f"sha256:{decoded.hex()}"
    raise CitedContextCompilerFailure("invalid_digest", f"{field} must be sha256:<64hex> or equivalent")


def _norm_token(raw: str) -> str:
    s = raw.strip().lower()
    s = re.sub(r"[\s\-/.:]+", "_", s)
    s = re.sub(r"_+", "_", s)
    return s.strip("_")


def _canon_id(raw: str) -> str:
    return _norm_token(raw)


def _canon_version(raw: str, field: str) -> str:
    s = _require_strict_str(raw, field)
    s = _VER_PREFIX_RE.sub("", s).strip().lower()
    s = re.sub(r"\s+", "", s)
    if not s:
        raise CitedContextCompilerFailure("empty_field", f"{field} version empty after normalization")
    return s


def _canon_text_for_span(raw: str) -> str:
    s = raw.replace("\u2018", "'").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    s = s.replace("\u2013", "-").replace("\u2014", "-")
    return re.sub(r"\s+", " ", s.strip())


def _normalize_enum_closed(
    val: Any,
    field: str,
    allowed: frozenset[str],
    aliases: Mapping[str, str] | None = None,
) -> tuple[str, bool]:
    if val is None:
        return "unknown", True
    s = _require_strict_str(val, field)
    tok = _norm_token(s)
    if aliases is not None and tok in aliases:
        mapped = aliases[tok]
        return mapped, mapped == "unknown"
    compact = re.sub(r"[^a-z0-9]", "", s.lower())
    if aliases is not None:
        for ak, av in aliases.items():
            if re.sub(r"[^a-z0-9]", "", ak) == compact:
                return av, av == "unknown"
    if tok in allowed:
        return tok, tok == "unknown"
    return "unknown", True


def _is_whole_scope_claim(raw_scope: str | None) -> bool:
    if not raw_scope:
        return False
    if is_fleet_whole_scope(raw_scope) or is_fleet_whole_scope(re.sub(r"[./:]+", " ", raw_scope)):
        return True
    compact = re.sub(r"[^a-z0-9]", "", raw_scope.lower())
    return bool(_CONCAT_WHOLE_SCOPE_RE.match(compact))


def _normalize_declared_scope(
    raw_scope: str | None,
    redacted: bool,
    field: str,
) -> tuple[str | None, bool, bool]:
    if raw_scope is None:
        return None, False, False
    if redacted:
        return "unknown", True, False
    claims_whole = _is_whole_scope_claim(raw_scope)
    canon, is_unk = _normalize_enum_closed(raw_scope, field, DECLARED_SCOPES, _DECLARED_SCOPE_ALIASES)
    if canon in ("whole_pack", "whole_fleet", "all_facts", "all_sources"):
        claims_whole = True
    return canon, is_unk, claims_whole


def _sanitize_text_field(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
) -> tuple[str | None, bool]:
    if val is None:
        return None, False
    s = _require_strict_str(val, field, allow_empty=True)
    secret_hits = _shared_scan_secret_shapes(s)
    ident_hit = contains_identifier_label(s)
    unquoted = unquote(s)
    if unquoted != s:
        secret_hits = sorted(set(secret_hits) | set(_shared_scan_secret_shapes(unquoted)))
        ident_hit = ident_hit or contains_identifier_label(unquoted)
    if secret_hits or ident_hit:
        if ident_hit and not secret_hits:
            safe_val, _ = _shared_redact_identifier_label(s)
            safe = safe_val if type(safe_val) is str and safe_val != s else REDACTED_IDENTIFIER_LABEL
        else:
            safe = REDACTED_IDENTIFIER_LABEL
        redactions.append({"field": field, "classes": ",".join(sorted(set(secret_hits + (["identifier_or_path"] if ident_hit else []))))})
        return safe, True
    return s, False


def _validate_id(val: Any, field: str, redactions: list[dict[str, str]]) -> str:
    raw = _require_strict_str(val, field)
    safe, redacted = _sanitize_text_field(raw, field, redactions)
    if redacted or safe is None:
        return REDACTED_IDENTIFIER_LABEL
    return safe


def _validate_id_list(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
    *,
    allow_null: bool = True,
    max_len: int = _HARD_MAX_ITEMS,
) -> list[str] | None:
    if val is None:
        if allow_null:
            return None
        raise CitedContextCompilerFailure("type_error", f"{field} must be sequence")
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise CitedContextCompilerFailure("type_error", f"{field} must be sequence or null")
    if len(val) > max_len:
        raise CitedContextCompilerFailure("out_of_bounds", f"{field} exceeds {max_len}")
    return [_validate_id(item, f"{field}[{i}]", redactions) for i, item in enumerate(val)]


_CCC_AFFIRMED_LABEL_RE = re.compile(
    r"^(?:verified|reconciled|complete_verified|complete|honest|faithful|cited|current|fresh|valid|clean|ok|pass|passed|bound|retained|isolated|safe)(?:_(?:verified|reconciled|complete|honest|faithful|cited|current|fresh|valid|clean|ok|pass|passed|bound|retained|isolated|safe|pack|context|citation|citations|source|sources|fact|facts|chain|history|write|writes|principal|permission|budget|bounded|offline|fixture))*$"
)
_CCC_HEDGE_OR_NEG_TOKENS: frozenset[str] = frozenset(
    {
        "not",
        "no",
        "never",
        "none",
        "maybe",
        "likely",
        "unlikely",
        "probably",
        "possibly",
        "roughly",
        "mostly",
        "partially",
        "almost",
        "nearly",
        "near",
        "effectively",
        "essentially",
        "apparently",
        "seemingly",
        "allegedly",
        "todo",
        "tbd",
        "skip",
        "skipped",
        "pending",
        "assumed",
        "declared",
        "done",
        "unverified",
        "approx",
        "approximately",
    }
)


def _check_label_binding(
    raw_lbl: str | None,
    was_redacted: bool,
    field: str,
    *,
    polarity_unknown_reasons: list[str],
    binding_violations: list[str],
) -> None:
    if raw_lbl is None:
        return
    if was_redacted:
        binding_violations.append(f"secret_or_path_in_declared_label:{field}")
        return
    res = _check_declared_label_strict(
        raw_lbl,
        allow_slug_id=True,
        extra_allowed_tokens=_CCC_DOMAIN_TOKENS,
    )
    if res is not None:
        sev, rsn = res
        if sev == "block":
            binding_violations.append(f"label_binding_violation:{field}:{rsn}")
        else:
            polarity_unknown_reasons.append(f"unknown_polarity_label:{field}:{rsn}")
        return
    if _pg_is_degenerate_text(raw_lbl):
        polarity_unknown_reasons.append(f"degenerate_declared_label:{field}")
        return
    variants, _, _ = decode_obfuscated_variants(raw_lbl)
    if len(variants) > 0 and variants[0].strip().lower() != raw_lbl.strip().lower():
        polarity_unknown_reasons.append(f"encoded_declared_label:{field}")
        return
    tok = _norm_token(raw_lbl)
    if _CCC_AFFIRMED_LABEL_RE.match(tok):
        return
    words = {w for w in re.split(r"[^a-z0-9]+", tok) if w}
    if words & _CCC_HEDGE_OR_NEG_TOKENS:
        polarity_unknown_reasons.append(f"hedged_or_negated_label:{field}")
        return
    polarity_unknown_reasons.append(f"non_closed_polarity_label:{field}")


def _is_favourable_label(label: str | None) -> bool:
    if not label:
        return False
    toks = re.findall(r"[a-z0-9_]+", label.lower())
    return any(t in _CCC_FAVOURABLE_TOKENS for t in toks)


# ---------------------------------------------------------------------------
# Record normalizers
# ---------------------------------------------------------------------------


def _normalize_policy(raw_policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    if raw_policy is None:
        pol = dict(DEFAULT_POLICY)
        return pol, compute_policy_seal(pol)
    if not isinstance(raw_policy, Mapping):
        raise CitedContextCompilerFailure("type_error", "policy must be mapping or null")
    unk = sorted(set(raw_policy.keys()) - ALLOWED_POLICY_KEYS)
    if unk:
        raise CitedContextCompilerFailure("unknown_key", f"Unknown key(s) in policy: {unk}")
    if raw_policy.get("schema") != POLICY_SCHEMA:
        raise CitedContextCompilerFailure("schema_mismatch", f"policy.schema must be {POLICY_SCHEMA}")
    if "policy_seal" in raw_policy:
        _check_seal(raw_policy, "policy_seal", compute_policy_seal, "policy")
    max_tok = _require_strict_int(
        raw_policy.get("max_token_budget", DEFAULT_POLICY["max_token_budget"]),
        "policy.max_token_budget",
        min_val=1,
        max_val=_HARD_MAX_TOKEN_BUDGET,
    )
    max_items = _require_strict_int(
        raw_policy.get("max_items", DEFAULT_POLICY["max_items"]),
        "policy.max_items",
        min_val=1,
        max_val=_HARD_MAX_ITEMS,
    )
    pol: dict[str, Any] = {
        "schema": POLICY_SCHEMA,
        "max_token_budget": max_tok,
        "max_items": max_items,
    }
    for k in _POLICY_TRUE_FLOORS:
        val = _require_strict_bool(raw_policy.get(k, True), f"policy.{k}")
        if not val:
            raise CitedContextCompilerFailure("policy_floor_violation", f"policy.{k} cannot be weakened to False")
        pol[k] = val
    for k in _POLICY_FALSE_FLOORS:
        val = _require_strict_bool(raw_policy.get(k, False), f"policy.{k}")
        if val:
            raise CitedContextCompilerFailure("policy_floor_violation", f"policy.{k} cannot be weakened to True")
        pol[k] = val
    return pol, compute_policy_seal(pol)


def _normalize_inventory(
    raw: Mapping[str, Any] | None,
    redactions: list[dict[str, str]],
) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise CitedContextCompilerFailure("type_error", "inventory must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_INVENTORY_KEYS)
    if unk:
        raise CitedContextCompilerFailure("unknown_key", f"Unknown key(s) in inventory: {unk}")
    if raw.get("schema") != INVENTORY_SCHEMA:
        raise CitedContextCompilerFailure("schema_mismatch", f"inventory.schema must be {INVENTORY_SCHEMA}")
    _check_seal(raw, "inventory_seal", compute_inventory_seal, "inventory")
    sc_raw, sc_red = _sanitize_text_field(raw.get("declared_scope"), "inventory.declared_scope", redactions)
    sc, sc_unk, sc_whole = _normalize_declared_scope(sc_raw, sc_red, "inventory.declared_scope")

    def _opt_int(key: str) -> int | None:
        v = raw.get(key)
        return _require_strict_int(v, f"inventory.{key}", min_val=0, max_val=_HARD_MAX_TOKEN_BUDGET) if v is not None else None

    pver = _canon_version(raw["pack_version"], "inventory.pack_version") if raw.get("pack_version") is not None else None
    pdig = _normalize_digest(raw.get("pack_digest"), "inventory.pack_digest", allow_null=True)
    term_id = (
        _validate_id(raw.get("claimed_terminal_fact_id"), "inventory.claimed_terminal_fact_id", redactions)
        if raw.get("claimed_terminal_fact_id") is not None
        else None
    )
    return {
        "declared_scope": sc,
        "declared_scope_unknown": sc_unk,
        "declared_scope_whole": sc_whole,
        "declared_source_ids": _validate_id_list(raw.get("declared_source_ids"), "inventory.declared_source_ids", redactions),
        "declared_source_count": _opt_int("declared_source_count"),
        "declared_fact_ids": _validate_id_list(raw.get("declared_fact_ids"), "inventory.declared_fact_ids", redactions),
        "declared_fact_count": _opt_int("declared_fact_count"),
        "declared_citation_ids": _validate_id_list(raw.get("declared_citation_ids"), "inventory.declared_citation_ids", redactions),
        "declared_citation_count": _opt_int("declared_citation_count"),
        "declared_supersession_ids": _validate_id_list(
            raw.get("declared_supersession_ids"), "inventory.declared_supersession_ids", redactions
        ),
        "declared_supersession_count": _opt_int("declared_supersession_count"),
        "declared_write_ids": _validate_id_list(raw.get("declared_write_ids"), "inventory.declared_write_ids", redactions),
        "declared_write_count": _opt_int("declared_write_count"),
        "claimed_included_tokens": _opt_int("claimed_included_tokens"),
        "claimed_citation_count": _opt_int("claimed_citation_count"),
        "claimed_chain_length": _opt_int("claimed_chain_length"),
        "claimed_terminal_fact_id": term_id,
        "pack_version": pver,
        "pack_digest": pdig,
    }


def _normalize_sources(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise CitedContextCompilerFailure("type_error", "sources must be sequence or null")
    if len(raw_list) > max_items:
        raise CitedContextCompilerFailure("out_of_bounds", f"sources exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise CitedContextCompilerFailure("type_error", f"sources[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SOURCE_KEYS)
        if unk:
            raise CitedContextCompilerFailure("unknown_key", f"Unknown key(s) in sources[{idx}]: {unk}")
        if raw.get("schema") != SOURCE_SCHEMA:
            raise CitedContextCompilerFailure("schema_mismatch", f"sources[{idx}].schema must be {SOURCE_SCHEMA}")
        _check_seal(raw, "source_seal", compute_source_seal, "sources", idx)
        sid = _validate_id(raw.get("source_id"), f"sources[{idx}].source_id", redactions)
        skind, skind_unk = _normalize_enum_closed(
            raw.get("source_kind"), f"sources[{idx}].source_kind", SOURCE_KINDS, _SOURCE_KIND_ALIASES
        )
        sver = _canon_version(raw.get("source_version"), f"sources[{idx}].source_version")
        sdig = _normalize_digest(raw.get("source_digest"), f"sources[{idx}].source_digest", allow_null=True)
        stext_raw = raw.get("source_text")
        stext, stext_red = _sanitize_text_field(stext_raw, f"sources[{idx}].source_text", redactions)
        is_sup = _require_strict_bool(raw.get("is_superseded", False), f"sources[{idx}].is_superseded")
        # Omitted/null/unknown permission_state is strictly "unknown" (never visible-by-default).
        if raw.get("permission_state") is None:
            pstate, pstate_unk = "unknown", True
        else:
            pstate, pstate_unk = _normalize_enum_closed(
                raw.get("permission_state"), f"sources[{idx}].permission_state", PERMISSION_STATES, _PERMISSION_ALIASES
            )
        allowed_p = _validate_id_list(
            raw.get("allowed_principals"), f"sources[{idx}].allowed_principals", redactions, allow_null=True
        )
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"sources[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"sources[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"sources[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"sources[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"sources[{idx}].declared_label", redactions)
        csid = _canon_id(sid)
        if csid in seen_ids:
            dups.append(f"duplicate_source:{sid}")
            continue
        seen_ids.add(csid)
        out.append(
            {
                "source_id": sid,
                "canon_id": csid,
                "source_kind": skind,
                "source_kind_unknown": skind_unk or skind == "unknown",
                "source_version": sver,
                "source_digest": sdig,
                "source_text": stext,
                "source_text_redacted": stext_red,
                "is_superseded": is_sup,
                "permission_state": pstate,
                "permission_unknown": pstate_unk or pstate == "unknown",
                "allowed_principals": frozenset(_canon_id(x) for x in allowed_p) if allowed_p is not None else None,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_facts(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    max_tokens: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise CitedContextCompilerFailure("type_error", "facts must be sequence or null")
    if len(raw_list) > max_items:
        raise CitedContextCompilerFailure("out_of_bounds", f"facts exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise CitedContextCompilerFailure("type_error", f"facts[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_FACT_KEYS)
        if unk:
            raise CitedContextCompilerFailure("unknown_key", f"Unknown key(s) in facts[{idx}]: {unk}")
        if raw.get("schema") != FACT_SCHEMA:
            raise CitedContextCompilerFailure("schema_mismatch", f"facts[{idx}].schema must be {FACT_SCHEMA}")
        _check_seal(raw, "fact_seal", compute_fact_seal, "facts", idx)
        fid = _validate_id(raw.get("fact_id"), f"facts[{idx}].fact_id", redactions)
        fkind, fkind_unk = _normalize_enum_closed(
            raw.get("fact_kind"), f"facts[{idx}].fact_kind", FACT_KINDS, _FACT_KIND_ALIASES
        )
        sid = _validate_id(raw.get("source_id"), f"facts[{idx}].source_id", redactions)
        toks = _require_strict_int(raw.get("token_count"), f"facts[{idx}].token_count", min_val=0, max_val=max_tokens)
        cst, cst_unk = _normalize_enum_closed(
            raw.get("claimed_state", "unknown"), f"facts[{idx}].claimed_state", FACT_CLAIMED_STATES, _FACT_STATE_ALIASES
        )
        pres_cur = _require_strict_bool(raw.get("presented_as_current", False), f"facts[{idx}].presented_as_current")
        pid = (
            _validate_id(raw.get("principal_id"), f"facts[{idx}].principal_id", redactions)
            if raw.get("principal_id") is not None
            else None
        )
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"facts[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"facts[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"facts[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"facts[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"facts[{idx}].declared_label", redactions)
        cfid = _canon_id(fid)
        if cfid in seen_ids:
            dups.append(f"duplicate_fact:{fid}")
            continue
        seen_ids.add(cfid)
        out.append(
            {
                "fact_id": fid,
                "canon_id": cfid,
                "fact_kind": fkind,
                "fact_kind_unknown": fkind_unk or fkind == "unknown",
                "source_id": sid,
                "source_canon_id": _canon_id(sid),
                "token_count": toks,
                "claimed_state": cst,
                "claimed_state_unknown": cst_unk or cst == "unknown",
                "presented_as_current": pres_cur,
                "principal_id": pid,
                "principal_canon_id": _canon_id(pid) if pid is not None else None,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _parse_span_bounds(
    span_start: Any,
    span_end: Any,
    span_spec: Any,
    field_prefix: str,
) -> tuple[int | None, int | None, bool]:
    s_start = _require_strict_int(span_start, f"{field_prefix}.span_start", min_val=-_MAX_SAFE_INT, max_val=_MAX_SAFE_INT) if span_start is not None else None
    s_end = _require_strict_int(span_end, f"{field_prefix}.span_end", min_val=-_MAX_SAFE_INT, max_val=_MAX_SAFE_INT) if span_end is not None else None
    spec_bad = False
    if span_spec is not None:
        raw_sp = _require_strict_str(span_spec, f"{field_prefix}.span_spec")
        m = _SPAN_SPEC_RE.match(raw_sp.strip())
        if not m:
            spec_bad = True
        else:
            sp_s, sp_e = int(m.group(1)), int(m.group(2))
            if s_start is not None and s_start != sp_s:
                spec_bad = True
            if s_end is not None and s_end != sp_e:
                spec_bad = True
            if s_start is None:
                s_start = sp_s
            if s_end is None:
                s_end = sp_e
    return s_start, s_end, spec_bad


def _normalize_citations(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise CitedContextCompilerFailure("type_error", "citations must be sequence or null")
    if len(raw_list) > max_items:
        raise CitedContextCompilerFailure("out_of_bounds", f"citations exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise CitedContextCompilerFailure("type_error", f"citations[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_CITATION_KEYS)
        if unk:
            raise CitedContextCompilerFailure("unknown_key", f"Unknown key(s) in citations[{idx}]: {unk}")
        if raw.get("schema") != CITATION_SCHEMA:
            raise CitedContextCompilerFailure("schema_mismatch", f"citations[{idx}].schema must be {CITATION_SCHEMA}")
        _check_seal(raw, "citation_seal", compute_citation_seal, "citations", idx)
        cid = _validate_id(raw.get("citation_id"), f"citations[{idx}].citation_id", redactions)
        fid = _validate_id(raw.get("fact_id"), f"citations[{idx}].fact_id", redactions)
        sid = _validate_id(raw.get("source_id"), f"citations[{idx}].source_id", redactions)
        sver = _canon_version(raw.get("source_version"), f"citations[{idx}].source_version")
        sdig = _normalize_digest(raw.get("source_digest"), f"citations[{idx}].source_digest", allow_null=True)
        ckind, ckind_unk = _normalize_enum_closed(
            raw.get("citation_kind"), f"citations[{idx}].citation_kind", CITATION_KINDS, _CITATION_KIND_ALIASES
        )
        sp_s, sp_e, sp_bad = _parse_span_bounds(
            raw.get("span_start"), raw.get("span_end"), raw.get("span_spec"), f"citations[{idx}]"
        )
        qtxt, qtxt_red = _sanitize_text_field(raw.get("quoted_text"), f"citations[{idx}].quoted_text", redactions)
        pres_cur = _require_strict_bool(raw.get("presented_as_current", True), f"citations[{idx}].presented_as_current")
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"citations[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"citations[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"citations[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"citations[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"citations[{idx}].declared_label", redactions)
        ccid = _canon_id(cid)
        if ccid in seen_ids:
            dups.append(f"duplicate_citation:{cid}")
            continue
        seen_ids.add(ccid)
        out.append(
            {
                "citation_id": cid,
                "canon_id": ccid,
                "fact_id": fid,
                "fact_canon_id": _canon_id(fid),
                "source_id": sid,
                "source_canon_id": _canon_id(sid),
                "source_version": sver,
                "source_digest": sdig,
                "citation_kind": ckind,
                "citation_kind_unknown": ckind_unk or ckind == "unknown",
                "span_start": sp_s,
                "span_end": sp_e,
                "span_spec_invalid": sp_bad,
                "quoted_text": qtxt,
                "quoted_text_redacted": qtxt_red,
                "presented_as_current": pres_cur,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_supersessions(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise CitedContextCompilerFailure("type_error", "supersessions must be sequence or null")
    if len(raw_list) > max_items:
        raise CitedContextCompilerFailure("out_of_bounds", f"supersessions exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise CitedContextCompilerFailure("type_error", f"supersessions[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SUPERSESSION_KEYS)
        if unk:
            raise CitedContextCompilerFailure("unknown_key", f"Unknown key(s) in supersessions[{idx}]: {unk}")
        if raw.get("schema") != SUPERSESSION_SCHEMA:
            raise CitedContextCompilerFailure("schema_mismatch", f"supersessions[{idx}].schema must be {SUPERSESSION_SCHEMA}")
        _check_seal(raw, "supersession_seal", compute_supersession_seal, "supersessions", idx)
        sup_id = _validate_id(raw.get("supersession_id"), f"supersessions[{idx}].supersession_id", redactions)
        skind, skind_unk = _normalize_enum_closed(
            raw.get("supersession_kind"), f"supersessions[{idx}].supersession_kind", SUPERSESSION_KINDS, _SUPERSESSION_KIND_ALIASES
        )
        pred_id = _validate_id(raw.get("predecessor_fact_id"), f"supersessions[{idx}].predecessor_fact_id", redactions)
        succ_id = _validate_id(raw.get("successor_fact_id"), f"supersessions[{idx}].successor_fact_id", redactions)
        merged_preds = _validate_id_list(
            raw.get("merged_predecessor_ids"),
            f"supersessions[{idx}].merged_predecessor_ids",
            redactions,
            allow_null=True,
        )
        pver = _canon_version(raw["predecessor_version"], f"supersessions[{idx}].predecessor_version") if raw.get("predecessor_version") is not None else None
        sver = _canon_version(raw["successor_version"], f"supersessions[{idx}].successor_version") if raw.get("successor_version") is not None else None
        pdig = _normalize_digest(raw.get("predecessor_digest"), f"supersessions[{idx}].predecessor_digest", allow_null=True)
        sdig = _normalize_digest(raw.get("successor_digest"), f"supersessions[{idx}].successor_digest", allow_null=True)
        reconciled = _require_strict_bool(raw.get("reconciled", False), f"supersessions[{idx}].reconciled")
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"supersessions[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"supersessions[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"supersessions[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"supersessions[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"supersessions[{idx}].declared_label", redactions)
        csid = _canon_id(sup_id)
        if csid in seen_ids:
            dups.append(f"duplicate_supersession:{sup_id}")
            continue
        seen_ids.add(csid)
        out.append(
            {
                "supersession_id": sup_id,
                "canon_id": csid,
                "supersession_kind": skind,
                "supersession_kind_unknown": skind_unk or skind == "unknown",
                "predecessor_fact_id": pred_id,
                "predecessor_canon_id": _canon_id(pred_id),
                "successor_fact_id": succ_id,
                "successor_canon_id": _canon_id(succ_id),
                "merged_predecessor_canon_ids": frozenset(_canon_id(x) for x in merged_preds) if merged_preds is not None else None,
                "predecessor_version": pver,
                "successor_version": sver,
                "predecessor_digest": pdig,
                "successor_digest": sdig,
                "reconciled": reconciled,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_write_ops(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise CitedContextCompilerFailure("type_error", "write_ops must be sequence or null")
    if len(raw_list) > max_items:
        raise CitedContextCompilerFailure("out_of_bounds", f"write_ops exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise CitedContextCompilerFailure("type_error", f"write_ops[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_WRITE_OP_KEYS)
        if unk:
            raise CitedContextCompilerFailure("unknown_key", f"Unknown key(s) in write_ops[{idx}]: {unk}")
        if raw.get("schema") != WRITE_OP_SCHEMA:
            raise CitedContextCompilerFailure("schema_mismatch", f"write_ops[{idx}].schema must be {WRITE_OP_SCHEMA}")
        _check_seal(raw, "write_seal", compute_write_op_seal, "write_ops", idx)
        wid = _validate_id(raw.get("write_id"), f"write_ops[{idx}].write_id", redactions)
        wkind, wkind_unk = _normalize_enum_closed(
            raw.get("write_kind"), f"write_ops[{idx}].write_kind", WRITE_KINDS, _WRITE_KIND_ALIASES
        )
        tsid = (
            _validate_id(raw.get("target_source_id"), f"write_ops[{idx}].target_source_id", redactions)
            if raw.get("target_source_id") is not None
            else None
        )
        bpver = _canon_version(raw["base_pack_version"], f"write_ops[{idx}].base_pack_version") if raw.get("base_pack_version") is not None else None
        bpdig = _normalize_digest(raw.get("base_pack_digest"), f"write_ops[{idx}].base_pack_digest", allow_null=True)
        bsver = _canon_version(raw["base_source_version"], f"write_ops[{idx}].base_source_version") if raw.get("base_source_version") is not None else None
        bsdig = _normalize_digest(raw.get("base_source_digest"), f"write_ops[{idx}].base_source_digest", allow_null=True)
        cl_fresh = _require_strict_bool(raw.get("claimed_fresh", False), f"write_ops[{idx}].claimed_fresh")
        cl_acc = _require_strict_bool(raw.get("claimed_accepted", False), f"write_ops[{idx}].claimed_accepted")
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"write_ops[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"write_ops[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"write_ops[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"write_ops[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"write_ops[{idx}].declared_label", redactions)
        cwid = _canon_id(wid)
        if cwid in seen_ids:
            dups.append(f"duplicate_write_op:{wid}")
            continue
        seen_ids.add(cwid)
        out.append(
            {
                "write_id": wid,
                "canon_id": cwid,
                "write_kind": wkind,
                "write_kind_unknown": wkind_unk or wkind == "unknown",
                "target_source_id": tsid,
                "target_source_canon_id": _canon_id(tsid) if tsid is not None else None,
                "base_pack_version": bpver,
                "base_pack_digest": bpdig,
                "base_source_version": bsver,
                "base_source_digest": bsdig,
                "claimed_fresh": cl_fresh,
                "claimed_accepted": cl_acc,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


# ---------------------------------------------------------------------------
# Core evaluator
# ---------------------------------------------------------------------------


def evaluate_cited_context_compiler(
    *,
    compile_run_id: str | None = None,
    surface: str = "generic_fixture",
    fleet_id: str = "fleet-a",
    node_id: str = "ccc-hub-a",
    viewer_principal_id: str = "principal-a",
    as_of_utc: str | None = None,
    pack_version: str | None = None,
    pack_digest: str | None = None,
    policy: Mapping[str, Any] | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    sources: Sequence[Mapping[str, Any]] | None = None,
    facts: Sequence[Mapping[str, Any]] | None = None,
    citations: Sequence[Mapping[str, Any]] | None = None,
    supersessions: Sequence[Mapping[str, Any]] | None = None,
    write_ops: Sequence[Mapping[str, Any]] | None = None,
    declared_scope: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Evaluate a cited token-budgeted context pack deterministically from sealed records."""
    _reject_float_nan_anywhere(
        {
            "policy": policy,
            "inventory": inventory,
            "reference_inventory": reference_inventory,
            "sources": sources,
            "facts": facts,
            "citations": citations,
            "supersessions": supersessions,
            "write_ops": write_ops,
        }
    )
    redactions: list[dict[str, str]] = []
    eff_policy, policy_seal = _normalize_policy(policy)
    max_items = eff_policy["max_items"]
    max_tokens = eff_policy["max_token_budget"]

    run_id = _validate_id(compile_run_id, "compile_run_id", redactions) if compile_run_id is not None else "unnamed-run"
    surf = _require_strict_str(surface, "surface")
    if surf in DE_SCOPED_SURFACES or surf not in VALID_SURFACES:
        raise CitedContextCompilerFailure("invalid_surface", f"Surface not permitted or de-scoped: {surf}")
    fl_id = _validate_id(fleet_id, "fleet_id", redactions)
    nd_id = _validate_id(node_id, "node_id", redactions)
    viewer_pid = _validate_id(viewer_principal_id, "viewer_principal_id", redactions)
    viewer_cpid = _canon_id(viewer_pid)
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    cur_pack_ver = _canon_version(pack_version, "pack_version") if pack_version is not None else None
    cur_pack_dig = _normalize_digest(pack_digest, "pack_digest", allow_null=True)

    inv_dict = _normalize_inventory(inventory, redactions)
    if cur_pack_ver is None and inv_dict is not None:
        cur_pack_ver = inv_dict["pack_version"]
    if cur_pack_dig is None and inv_dict is not None:
        cur_pack_dig = inv_dict["pack_digest"]

    ref_inv: dict[str, frozenset[str]] | None = None
    if reference_inventory is not None:
        if not isinstance(reference_inventory, Mapping):
            raise CitedContextCompilerFailure("type_error", "reference_inventory must be mapping or null")
        unk_r = sorted(set(reference_inventory.keys()) - ALLOWED_REFERENCE_INVENTORY_KEYS)
        if unk_r:
            raise CitedContextCompilerFailure("unknown_key", f"Unknown key(s) in reference_inventory: {unk_r}")
        ref_inv = {}
        for rk in ALLOWED_REFERENCE_INVENTORY_KEYS:
            if rk in reference_inventory and reference_inventory[rk] is not None:
                vals = _validate_id_list(reference_inventory[rk], f"reference_inventory.{rk}", redactions, allow_null=False)
                ref_inv[rk] = frozenset(_canon_id(x) for x in (vals or []))

    top_scope_raw, top_scope_red = _sanitize_text_field(declared_scope, "declared_scope", redactions)
    top_scope, top_scope_unk, top_scope_whole = _normalize_declared_scope(top_scope_raw, top_scope_red, "declared_scope")
    safe_lbl, lbl_red = _sanitize_text_field(declared_label, "declared_label", redactions)

    norm_sources, dup_sources = _normalize_sources(sources, max_items=max_items, redactions=redactions)
    norm_facts, dup_facts = _normalize_facts(facts, max_items=max_items, max_tokens=max_tokens, redactions=redactions)
    norm_cits, dup_cits = _normalize_citations(citations, max_items=max_items, redactions=redactions)
    norm_sups, dup_sups = _normalize_supersessions(supersessions, max_items=max_items, redactions=redactions)
    norm_writes, dup_writes = _normalize_write_ops(write_ops, max_items=max_items, redactions=redactions)

    # Accumulators
    pack_violations: list[str] = []
    citation_violations: list[str] = []
    supersession_violations: list[str] = []
    write_violations: list[str] = []
    permission_violations: list[str] = []
    binding_violations: list[str] = []
    contradictions: list[str] = []
    stale_records: list[str] = []
    out_of_inventory_items: list[str] = []
    duplicate_items: list[str] = list(dup_sources + dup_facts + dup_cits + dup_sups + dup_writes)
    ghost_records: list[str] = []
    unknown_kinds: list[str] = []
    inventory_weakening: list[str] = []
    unknown_reasons: list[str] = []
    polarity_unknown_reasons: list[str] = []
    partial_reasons: list[str] = []

    # Label binding checks across top-level + every record
    _check_label_binding(
        safe_lbl,
        lbl_red,
        "declared_label",
        polarity_unknown_reasons=polarity_unknown_reasons,
        binding_violations=binding_violations,
    )
    for coll_name, coll in (
        ("sources", norm_sources),
        ("facts", norm_facts),
        ("citations", norm_cits),
        ("supersessions", norm_sups),
        ("write_ops", norm_writes),
    ):
        for rec in coll:
            rid = rec.get("source_id") or rec.get("fact_id") or rec.get("citation_id") or rec.get("supersession_id") or rec.get("write_id")
            _check_label_binding(
                rec["declared_label"],
                rec["declared_label_redacted"],
                f"{coll_name}[{rid}].declared_label",
                polarity_unknown_reasons=polarity_unknown_reasons,
                binding_violations=binding_violations,
            )

    # Cross-fleet / cross-surface / freshness checks
    def _check_rec_binding(rec: Mapping[str, Any], kind: str, rid: str) -> None:
        if rec["fleet_id"] is not None and _canon_id(rec["fleet_id"]) != _canon_id(fl_id):
            stale_records.append(f"cross_fleet_replay:{kind}:{rid}")
        if rec["surface"] != surf and rec["surface"] != "generic_fixture" and surf != "generic_fixture":
            stale_records.append(f"cross_surface_replay:{kind}:{rid}")
        if not rec["declared_current"]:
            stale_records.append(f"stale_non_current:{kind}:{rid}")
        if as_of_dt is not None and rec["recorded_at_utc"] > as_of_dt:
            stale_records.append(f"future_recorded_at:{kind}:{rid}")

    for s in norm_sources:
        _check_rec_binding(s, "source", s["source_id"])
    for f in norm_facts:
        _check_rec_binding(f, "fact", f["fact_id"])
    for c in norm_cits:
        _check_rec_binding(c, "citation", c["citation_id"])
    for sp in norm_sups:
        _check_rec_binding(sp, "supersession", sp["supersession_id"])
    for w in norm_writes:
        _check_rec_binding(w, "write_op", w["write_id"])

    # Scope resolution
    inv_scope = inv_dict["declared_scope"] if inv_dict else None
    inv_scope_unk = bool(inv_dict["declared_scope_unknown"]) if inv_dict else False
    inv_scope_whole = bool(inv_dict["declared_scope_whole"]) if inv_dict else False
    if top_scope_unk:
        unknown_kinds.append("unknown_declared_scope:declared_scope")
    if inv_scope_unk:
        unknown_kinds.append("unknown_declared_scope:inventory.declared_scope")
    if top_scope is not None and inv_scope is not None and not top_scope_unk and not inv_scope_unk:
        if top_scope != inv_scope:
            contradictions.append("declared_scope_mismatch_inventory")
    safe_scope = top_scope if top_scope is not None else inv_scope
    whole_scope_claimed = bool(top_scope_whole or inv_scope_whole)
    if safe_scope is None:
        unknown_reasons.append("missing_declared_scope")

    src_by_canon = {s["canon_id"]: s for s in norm_sources}
    fact_by_canon = {f["canon_id"]: f for f in norm_facts}

    # ------------------------------------------------------------------
    # 1) Inventory completeness & weakening checks
    # ------------------------------------------------------------------
    if inv_dict is None:
        unknown_reasons.append("missing_inventory")
        if whole_scope_claimed:
            pack_violations.append("whole_scope_without_inventory")
    else:
        checks = (
            ("source_ids", "declared_source_ids", "declared_source_count", set(src_by_canon.keys())),
            ("fact_ids", "declared_fact_ids", "declared_fact_count", set(fact_by_canon.keys())),
            ("citation_ids", "declared_citation_ids", "declared_citation_count", {c["canon_id"] for c in norm_cits}),
            ("supersession_ids", "declared_supersession_ids", "declared_supersession_count", {sp["canon_id"] for sp in norm_sups}),
            ("write_ids", "declared_write_ids", "declared_write_count", {w["canon_id"] for w in norm_writes}),
        )
        for ref_key, ids_key, cnt_key, present_set in checks:
            decl_ids = inv_dict[ids_key]
            decl_cnt = inv_dict[cnt_key]
            if decl_ids is None or decl_cnt is None:
                unknown_reasons.append(f"incomplete_inventory:{ids_key}")
                continue
            decl_set = {_canon_id(x) for x in decl_ids}
            if len(decl_set) != len(decl_ids):
                duplicate_items.append(f"duplicate_in_inventory:{ids_key}")
            if decl_cnt != len(decl_set):
                contradictions.append(f"inventory_count_mismatch:{cnt_key}")
            for _mid in sorted(decl_set - present_set):
                out_of_inventory_items.append(f"missing_declared:{ref_key}")
                unknown_reasons.append(f"missing_declared:{ref_key}")
            for _eid in sorted(present_set - decl_set):
                out_of_inventory_items.append(f"extra_undeclared:{ref_key}")
                unknown_reasons.append(f"extra_undeclared:{ref_key}")
            if ref_inv is not None and ref_key in ref_inv:
                for _dr in sorted(ref_inv[ref_key] - decl_set):
                    inventory_weakening.append(f"dropped_from_reference_inventory:{ref_key}")
        if ref_inv is not None:
            if "superseded_fact_ids" in ref_inv:
                for _dr in sorted(ref_inv["superseded_fact_ids"] - set(fact_by_canon.keys())):
                    inventory_weakening.append("dropped_superseded_fact_history")
            if "hidden_source_ids" in ref_inv:
                for _dr in sorted(ref_inv["hidden_source_ids"] - set(src_by_canon.keys())):
                    inventory_weakening.append("dropped_hidden_source_from_inventory")
        if whole_scope_claimed:
            if ref_inv is not None:
                for ref_key, _ids_key, _cnt_key, present_set in checks:
                    if ref_key in ref_inv and not ref_inv[ref_key].issubset(present_set):
                        pack_violations.append(f"subset_presented_as_whole_pack:{ref_key}")
            if out_of_inventory_items or duplicate_items:
                pack_violations.append("subset_or_mismatch_with_whole_pack_label")

    # ------------------------------------------------------------------
    # 2) Per-principal permission denominator (strict existence-hiding!)
    # ------------------------------------------------------------------
    perm_vis = perm_hid = perm_unk = 0
    visible_sources: set[str] = set()
    hidden_sources: set[str] = set()
    unknown_perm_sources: set[str] = set()
    for s in sorted(norm_sources, key=lambda x: x["canon_id"]):
        if s["source_kind_unknown"]:
            unknown_kinds.append("unknown_source_kind")
        if s["permission_unknown"]:
            perm_unk += 1
            unknown_perm_sources.add(s["canon_id"])
            unknown_reasons.append("unknown_source_permission")
        elif s["permission_state"] == "hidden":
            perm_hid += 1
            hidden_sources.add(s["canon_id"])
        elif s["allowed_principals"] is not None and viewer_cpid not in s["allowed_principals"]:
            # Principal not in allowed_principals -> treated uniformly as hidden!
            perm_hid += 1
            hidden_sources.add(s["canon_id"])
        else:
            perm_vis += 1
            visible_sources.add(s["canon_id"])
    perm_total = len(norm_sources)
    permission_denominator = {
        "sources_total": perm_total,
        "visible": perm_vis,
        "hidden": perm_hid,
        "unknown": perm_unk,
        "reconciled": (perm_vis + perm_hid + perm_unk) == perm_total,
    }

    # ------------------------------------------------------------------
    # 3) Supersession chain denominator (derived strictly from records)
    #    NOTE: reconciled flag on a record can NEVER resolve a fork!
    #    Multiplicity >= 2 requires a shape-derived merge binding EVERY
    #    successor to a single existing target fact (zero ghosts/partials).
    # ------------------------------------------------------------------
    sup_valid = sup_cyc = sup_ghost = sup_fork = sup_unk = 0
    outgoing_by_pred: dict[str, list[dict[str, Any]]] = {}
    seen_sup_edges: set[tuple[str, str]] = set()
    deduped_sups: list[dict[str, Any]] = []
    for sp in sorted(norm_sups, key=lambda x: x["canon_id"]):
        edge = (sp["predecessor_canon_id"], sp["successor_canon_id"])
        if edge in seen_sup_edges:
            continue
        seen_sup_edges.add(edge)
        deduped_sups.append(sp)
        outgoing_by_pred.setdefault(sp["predecessor_canon_id"], []).append(sp)

    # First pass: classify structural validity (ignoring self-asserted `reconciled` flags).
    structural_edges_by_pred: dict[str, list[dict[str, Any]]] = {}
    merge_records: list[dict[str, Any]] = []
    candidate_sups: list[dict[str, Any]] = []
    for sp in deduped_sups:
        pred_c = sp["predecessor_canon_id"]
        succ_c = sp["successor_canon_id"]
        if sp["supersession_kind_unknown"]:
            unknown_kinds.append("unknown_supersession_kind")
            sup_unk += 1
            unknown_reasons.append("unknown_supersession_kind")
            continue
        if pred_c == succ_c:
            sup_cyc += 1
            unknown_reasons.append(f"self_supersession:{sp['predecessor_fact_id']}")
            continue
        if pred_c not in fact_by_canon or succ_c not in fact_by_canon:
            sup_ghost += 1
            ghost_records.append(f"ghost_supersession_endpoint:{sp['supersession_id']}")
            continue
        # Validate any explicit merged_predecessor_canon_ids bind to existing facts
        mp_set = sp.get("merged_predecessor_canon_ids")
        if mp_set is not None:
            ghost_mps = sorted(mp_set - set(fact_by_canon.keys()))
            if ghost_mps:
                sup_ghost += 1
                ghost_records.append(f"ghost_merge_predecessor:{sp['supersession_id']}")
                continue
            if pred_c not in mp_set or len(mp_set) < 2:
                contradictions.append(f"invalid_merge_predecessor_set:{sp['supersession_id']}")
                sup_fork += 1
                continue
            merge_records.append(sp)
        elif sp["supersession_kind"] == "merge":
            # A merge record with no merged_predecessor_ids cannot prove which branches it merges.
            contradictions.append(f"unbound_merge_record:{sp['supersession_id']}")
            sup_fork += 1
            continue
        candidate_sups.append(sp)
        structural_edges_by_pred.setdefault(pred_c, []).append(sp)

    # Helper: derive terminal successor set reachable from a node in structural_edges_by_pred.
    def _terminal_targets(start_c: str) -> set[str]:
        terms: set[str] = set()
        stack: list[tuple[str, frozenset[str]]] = [(start_c, frozenset({start_c}))]
        while stack:
            node, seen_path = stack.pop()
            nxts = [e["successor_canon_id"] for e in structural_edges_by_pred.get(node, [])]
            if not nxts:
                terms.add(node)
                continue
            for nxt in nxts:
                if nxt in seen_path:
                    # Cycle encountered; handled by cycle detector below.
                    terms.add(nxt)
                else:
                    stack.append((nxt, seen_path | {nxt}))
        return terms

    # Build map of explicit merge bindings: frozenset(branches) -> set of merge targets
    explicit_merge_sets: dict[frozenset[str], set[str]] = {}
    for msp in merge_records:
        mp_set = msp["merged_predecessor_canon_ids"]
        if mp_set is not None:
            explicit_merge_sets.setdefault(mp_set, set()).add(msp["successor_canon_id"])

    # Second pass: reconcile multiplicity purely from record shape.
    superseded_fact_cids: set[str] = set()
    valid_edges_by_pred: dict[str, list[str]] = {}
    for sp in candidate_sups:
        pred_c = sp["predecessor_canon_id"]
        succ_c = sp["successor_canon_id"]
        preds_edges = structural_edges_by_pred.get(pred_c, [])
        distinct_succs = frozenset(e["successor_canon_id"] for e in preds_edges)
        if len(distinct_succs) > 1:
            # Shape-derived merge check:
            # (a) Every branch in distinct_succs converges to the exact same single terminal fact
            #     (and is distinct from pred_c), OR
            # (b) An explicit merge record binds the EXACT full set distinct_succs (no ghost, no partial)
            #     to a single existing successor target fact.
            branch_terminals: set[str] = set()
            all_single_common = True
            for br in distinct_succs:
                tset = _terminal_targets(br)
                if len(tset) != 1 or br in tset or pred_c in tset:
                    all_single_common = False
                    break
                branch_terminals.update(tset)
            converges_to_one = all_single_common and len(branch_terminals) == 1
            exp_targets = explicit_merge_sets.get(distinct_succs, set())
            exact_explicit = len(exp_targets) == 1 and all(
                e["successor_canon_id"] in exp_targets
                for br in distinct_succs
                for e in structural_edges_by_pred.get(br, [])
            )
            # Also ensure no branch has a stray merge targeting a different fact than the rest.
            if not (converges_to_one or exact_explicit):
                sup_fork += 1
                contradictions.append(f"contradictory_supersession_successors:{sp['predecessor_fact_id']}")
                continue
        superseded_fact_cids.add(pred_c)
        valid_edges_by_pred.setdefault(pred_c, []).append(succ_c)
        sup_valid += 1

    # Detect cycles in valid_edges_by_pred (single O(V+E) 3-color DFS)
    cycle_nodes: set[str] = set()
    color: dict[str, int] = {}

    def _dfs_cycle(node: str, stack_nodes: list[str]) -> None:
        color[node] = 1
        stack_nodes.append(node)
        for nxt in valid_edges_by_pred.get(node, []):
            st = color.get(nxt, 0)
            if st == 1:
                idx_c = stack_nodes.index(nxt)
                cycle_nodes.update(stack_nodes[idx_c:])
            elif st == 0 and nxt in valid_edges_by_pred:
                _dfs_cycle(nxt, stack_nodes)
        stack_nodes.pop()
        color[node] = 2

    for start in sorted(valid_edges_by_pred.keys()):
        if start not in color:
            _dfs_cycle(start, [])
    if cycle_nodes:
        moved = 0
        for pred_c in sorted(list(valid_edges_by_pred.keys())):
            if pred_c in cycle_nodes:
                moved += len(valid_edges_by_pred[pred_c])
                del valid_edges_by_pred[pred_c]
        sup_valid -= moved
        sup_cyc += moved
        unknown_reasons.append("supersession_cycle_detected")

    # Derive chain length and terminal-current fact strictly from DAG
    max_chain_len = 0
    terminal_fact_cid: str | None = None
    if valid_edges_by_pred:
        all_succs = {nx for nxts in valid_edges_by_pred.values() for nx in nxts}
        roots = sorted(set(valid_edges_by_pred.keys()) - all_succs)
        if not roots:
            roots = sorted(valid_edges_by_pred.keys())

        def _longest(node: str, seen_walk: frozenset[str]) -> tuple[int, str]:
            nxts = sorted(valid_edges_by_pred.get(node, []))
            if not nxts:
                return 0, node
            best_len = 0
            best_end = node
            for nxt in nxts:
                if nxt in seen_walk:
                    continue
                sub_len, sub_end = _longest(nxt, seen_walk | {nxt})
                if sub_len + 1 > best_len or (sub_len + 1 == best_len and sub_end < best_end):
                    best_len = sub_len + 1
                    best_end = sub_end
            return best_len, best_end

        for r in roots:
            length, end_c = _longest(r, frozenset({r}))
            if length > max_chain_len or (length == max_chain_len and end_c != terminal_fact_cid and terminal_fact_cid is None):
                max_chain_len = length
                terminal_fact_cid = end_c
    sup_total = len(deduped_sups)
    supersession_denominator = {
        "links_total": sup_total,
        "valid_links": sup_valid,
        "cycle_or_self": sup_cyc,
        "ghost_endpoint": sup_ghost,
        "contradictory_fork": sup_fork,
        "unknown": sup_unk,
        "derived_max_chain_length": max_chain_len,
        "derived_terminal_fact_id": fact_by_canon[terminal_fact_cid]["fact_id"] if terminal_fact_cid in fact_by_canon else None,
        "reconciled": (sup_valid + sup_cyc + sup_ghost + sup_fork + sup_unk) == sup_total,
    }
    if inv_dict is not None:
        if inv_dict["claimed_chain_length"] is not None and inv_dict["claimed_chain_length"] != max_chain_len:
            contradictions.append("claimed_chain_length_mismatch_derived")
        if inv_dict["claimed_terminal_fact_id"] is not None:
            claimed_t = _canon_id(inv_dict["claimed_terminal_fact_id"])
            if claimed_t != terminal_fact_cid:
                contradictions.append("claimed_terminal_fact_mismatch_derived")

    # ------------------------------------------------------------------
    # 4) Citation denominator (re-derived from source records + spans)
    # ------------------------------------------------------------------
    cit_ver = cit_invalid_span = cit_stale = cit_ghost = cit_sup_cur = cit_ex_perm = cit_unk = 0
    verified_cits_by_fact: dict[str, list[dict[str, Any]]] = {}
    all_cits_by_fact: dict[str, list[dict[str, Any]]] = {}
    for c in sorted(norm_cits, key=lambda x: x["canon_id"]):
        cid = c["citation_id"]
        fcid = c["fact_canon_id"]
        scid = c["source_canon_id"]
        all_cits_by_fact.setdefault(fcid, []).append(c)
        if fcid not in fact_by_canon:
            cit_ghost += 1
            ghost_records.append(f"ghost_citation_fact:{cid}")
            continue
        if c["citation_kind_unknown"]:
            cit_unk += 1
            unknown_kinds.append("unknown_citation_kind")
            continue
        src = src_by_canon.get(scid)
        if src is None:
            cit_ghost += 1
            ghost_records.append(f"ghost_citation_source:{cid}")
            citation_violations.append(f"ghost_source_citation:{cid}")
            continue
        # Do not leak hidden source citation errors with source IDs.
        if scid in hidden_sources:
            cit_ex_perm += 1
            continue
        if (src["is_superseded"] or (fcid in superseded_fact_cids and fcid not in cycle_nodes)) and c["presented_as_current"]:
            cit_sup_cur += 1
            if src["is_superseded"]:
                citation_violations.append(f"superseded_source_cited_as_current:{cid}")
            else:
                citation_violations.append(f"superseded_fact_cited_as_current:{cid}")
            continue
        if src["source_digest"] is None or c["source_digest"] is None:
            cit_unk += 1
            unknown_reasons.append(f"citation_missing_source_digest:{cid}")
            continue
        if c["source_version"] != src["source_version"] or c["source_digest"] != src["source_digest"]:
            cit_stale += 1
            citation_violations.append(f"stale_citation_version_or_digest:{cid}")
            continue
        if src["source_text"] is None or c["quoted_text"] is None:
            cit_unk += 1
            unknown_reasons.append(f"citation_missing_source_or_quote_text:{cid}")
            continue
        sp_s, sp_e = c["span_start"], c["span_end"]
        if (
            c["span_spec_invalid"]
            or sp_s is None
            or sp_e is None
            or sp_s < 0
            or sp_e <= sp_s
            or sp_e > len(src["source_text"])
        ):
            cit_invalid_span += 1
            citation_violations.append(f"degenerate_or_oob_citation_span:{cid}")
            continue
        actual_slice = src["source_text"][sp_s:sp_e]
        if not _canon_text_for_span(actual_slice) or _canon_text_for_span(actual_slice) != _canon_text_for_span(c["quoted_text"]):
            cit_invalid_span += 1
            citation_violations.append(f"citation_span_text_mismatch:{cid}")
            continue
        cit_ver += 1
        verified_cits_by_fact.setdefault(fcid, []).append(c)

    cit_total = len(norm_cits)
    citation_denominator = {
        "citations_total": cit_total,
        "verified": cit_ver,
        "invalid_span": cit_invalid_span,
        "stale_version": cit_stale,
        "ghost_source_or_fact": cit_ghost,
        "superseded_as_current": cit_sup_cur,
        "excluded_permission": cit_ex_perm,
        "unknown": cit_unk,
        "reconciled": (cit_ver + cit_invalid_span + cit_stale + cit_ghost + cit_sup_cur + cit_ex_perm + cit_unk) == cit_total,
    }
    if inv_dict is not None and inv_dict["claimed_citation_count"] is not None:
        if inv_dict["claimed_citation_count"] != cit_total:
            contradictions.append("claimed_citation_count_mismatch_records")

    # ------------------------------------------------------------------
    # 5) Pack denominator & token budget (strictly per-fact records)
    # ------------------------------------------------------------------
    pk_inc = pk_ex_bud = pk_ex_perm = pk_sup = pk_unk = 0
    counted_included_tokens = 0
    pack_records: list[dict[str, Any]] = []
    principal_included_citations: list[dict[str, Any]] = []

    for f in sorted(norm_facts, key=lambda x: x["canon_id"]):
        fid = f["fact_id"]
        fcid = f["canon_id"]
        scid = f["source_canon_id"]
        if f["fact_kind_unknown"]:
            unknown_kinds.append("unknown_fact_kind")
        if f["claimed_state_unknown"]:
            unknown_kinds.append("unknown_fact_claimed_state")
        if scid not in src_by_canon:
            ghost_records.append(f"ghost_fact_source:{fid}")
            pk_unk += 1
            continue
        if scid in unknown_perm_sources:
            pk_unk += 1
            pack_records.append({"fact_id": fid, "derived_state": "unknown", "token_count": f["token_count"], "absence_claimable": False})
            continue
        if scid in hidden_sources or (f["principal_canon_id"] is not None and f["principal_canon_id"] != viewer_cpid):
            pk_ex_perm += 1
            if f["claimed_state"] in ("included", "current") or f["presented_as_current"]:
                permission_violations.append("hidden_fact_included_in_pack")
            # Existence-hiding: do NOT append hidden fact_id/source_id/citations to principal pack!
            continue
        is_sup_fact = fcid in superseded_fact_cids
        if is_sup_fact:
            pk_sup += 1
            if f["claimed_state"] in ("included", "current") or f["presented_as_current"]:
                supersession_violations.append(f"superseded_fact_presented_as_current:{fid}")
            pack_records.append({"fact_id": fid, "derived_state": "superseded", "token_count": f["token_count"], "absence_claimable": False})
            continue
        if f["claimed_state"] == "superseded" and not is_sup_fact:
            # Declared superseded without a valid successor link -> unknown (never silently dropped).
            pk_unk += 1
            unknown_reasons.append(f"superseded_fact_missing_successor:{fid}")
            pack_records.append({"fact_id": fid, "derived_state": "unknown", "token_count": f["token_count"], "absence_claimable": False})
            continue
        if f["claimed_state"] == "excluded_budget":
            pk_ex_bud += 1
            partial_reasons.append(f"fact_excluded_by_budget:{fid}")
            pack_records.append({"fact_id": fid, "derived_state": "excluded_budget", "token_count": f["token_count"], "absence_claimable": False})
            continue
        if f["claimed_state"] == "unknown":
            pk_unk += 1
            unknown_reasons.append(f"fact_state_unknown:{fid}")
            pack_records.append({"fact_id": fid, "derived_state": "unknown", "token_count": f["token_count"], "absence_claimable": False})
            continue
        # Included / current fact: must have at least one verified citation!
        v_cits = verified_cits_by_fact.get(fcid, [])
        all_f_cits = all_cits_by_fact.get(fcid, [])
        if not all_f_cits:
            citation_violations.append(f"uncited_included_fact:{fid}")
            pk_unk += 1
            pack_records.append({"fact_id": fid, "derived_state": "unknown", "token_count": f["token_count"], "absence_claimable": False})
            continue
        if not v_cits:
            pk_unk += 1
            unknown_reasons.append(f"included_fact_lacks_verified_citation:{fid}")
            pack_records.append({"fact_id": fid, "derived_state": "unknown", "token_count": f["token_count"], "absence_claimable": False})
            continue
        counted_included_tokens += f["token_count"]
        pk_inc += 1
        pack_records.append({"fact_id": fid, "derived_state": "included", "token_count": f["token_count"], "absence_claimable": False})
        for vc in v_cits:
            principal_included_citations.append(
                {
                    "citation_id": vc["citation_id"],
                    "fact_id": fid,
                    "source_id": vc["source_id"],
                    "source_version": vc["source_version"],
                    "source_digest": vc["source_digest"],
                    "span_start": vc["span_start"],
                    "span_end": vc["span_end"],
                }
            )

    pk_total = len(norm_facts)
    if pk_total == 0:
        unknown_reasons.append("zero_eligible_facts_denominator")
    if counted_included_tokens > max_tokens:
        pack_violations.append("token_budget_exceeded")
    if inv_dict is not None and inv_dict["claimed_included_tokens"] is not None:
        if inv_dict["claimed_included_tokens"] != counted_included_tokens:
            contradictions.append("supplied_token_total_mismatch")
    if whole_scope_claimed and pk_ex_bud > 0:
        pack_violations.append("subset_presented_as_whole_pack_budget_excluded")

    pack_denominator = {
        "facts_total": pk_total,
        "included": pk_inc,
        "excluded_budget": pk_ex_bud,
        "excluded_permission": pk_ex_perm,
        "superseded": pk_sup,
        "unknown": pk_unk,
        "counted_included_tokens": counted_included_tokens,
        "max_token_budget": max_tokens,
        "reconciled": (pk_inc + pk_ex_bud + pk_ex_perm + pk_sup + pk_unk) == pk_total,
    }

    # ------------------------------------------------------------------
    # 6) Optimistic concurrency write denominator
    # ------------------------------------------------------------------
    wr_fresh = wr_stale_refused = wr_stale_viol = wr_unk = 0
    for w in sorted(norm_writes, key=lambda x: x["canon_id"]):
        wid = w["write_id"]
        if w["write_kind_unknown"]:
            wr_unk += 1
            unknown_kinds.append("unknown_write_kind")
            continue
        if w["write_kind"] == "delete_attempt" and w["claimed_accepted"]:
            wr_stale_viol += 1
            supersession_violations.append(f"history_deletion_write_accepted:{wid}")
            continue
        # Reconcile target_source_id unconditionally against source inventory.
        if w["target_source_canon_id"] is None:
            wr_unk += 1
            ghost_records.append(f"unbound_write_target_source:{wid}")
            if w["claimed_fresh"] or w["claimed_accepted"]:
                write_violations.append(f"label_only_or_unbound_write_accepted:{wid}")
            continue
        tsrc = src_by_canon.get(w["target_source_canon_id"])
        if tsrc is None:
            wr_unk += 1
            ghost_records.append(f"ghost_write_target_source:{wid}")
            continue
        has_pack_base = w["base_pack_digest"] is not None
        has_src_base = w["base_source_digest"] is not None
        if not has_pack_base and not has_src_base:
            wr_unk += 1
            if w["claimed_fresh"] or w["claimed_accepted"]:
                write_violations.append(f"label_only_or_unbound_write_accepted:{wid}")
            else:
                unknown_reasons.append(f"write_missing_base_digest:{wid}")
            continue
        stale = False
        if has_pack_base:
            if cur_pack_dig is None:
                wr_unk += 1
                unknown_reasons.append(f"write_missing_current_pack_digest:{wid}")
                continue
            if w["base_pack_digest"] != cur_pack_dig:
                stale = True
            if w["base_pack_version"] is not None and cur_pack_ver is not None and w["base_pack_version"] != cur_pack_ver:
                stale = True
        if has_src_base:
            if tsrc["source_digest"] is None:
                wr_unk += 1
                unknown_reasons.append(f"write_target_source_missing_digest:{wid}")
                continue
            if w["base_source_digest"] != tsrc["source_digest"]:
                stale = True
            if w["base_source_version"] is not None and w["base_source_version"] != tsrc["source_version"]:
                stale = True
        if stale:
            if w["claimed_fresh"] or w["claimed_accepted"]:
                wr_stale_viol += 1
                write_violations.append(f"stale_write_accepted_or_claimed_fresh:{wid}")
            else:
                wr_stale_refused += 1
        else:
            wr_fresh += 1

    wr_total = len(norm_writes)
    write_denominator = {
        "writes_total": wr_total,
        "fresh_accepted": wr_fresh,
        "stale_refused": wr_stale_refused,
        "stale_violation": wr_stale_viol,
        "unknown": wr_unk,
        "reconciled": (wr_fresh + wr_stale_refused + wr_stale_viol + wr_unk) == wr_total,
    }

    # Secret/identifier redactions anywhere in records demote verdict (redaction alone never passes).
    for rd in redactions:
        binding_violations.append(f"secret_or_identifier_in_record:{rd['field']}")

    # Deduplicate deterministically
    pack_violations = sorted(set(pack_violations))
    citation_violations = sorted(set(citation_violations))
    supersession_violations = sorted(set(supersession_violations))
    write_violations = sorted(set(write_violations))
    permission_violations = sorted(set(permission_violations))
    binding_violations = sorted(set(binding_violations))
    contradictions = sorted(set(contradictions))
    stale_records = sorted(set(stale_records))
    out_of_inventory_items = sorted(set(out_of_inventory_items))
    duplicate_items = sorted(set(duplicate_items))
    ghost_records = sorted(set(ghost_records))
    unknown_kinds = sorted(set(unknown_kinds))
    inventory_weakening = sorted(set(inventory_weakening))
    unknown_reasons = sorted(set(unknown_reasons))
    polarity_unknown_reasons = sorted(set(polarity_unknown_reasons))
    partial_reasons = sorted(set(partial_reasons))

    # Favourable label vs contradictory shape check
    if safe_lbl is not None and _is_favourable_label(safe_lbl):
        if (
            pack_violations
            or citation_violations
            or supersession_violations
            or write_violations
            or permission_violations
            or binding_violations
            or contradictions
            or stale_records
            or inventory_weakening
        ):
            contradictions = sorted(set(contradictions + ["favourable_label_contradicts_violations"]))
        elif (
            unknown_reasons
            or partial_reasons
            or ghost_records
            or unknown_kinds
            or out_of_inventory_items
            or duplicate_items
            or pk_unk > 0
            or cit_unk > 0
            or perm_unk > 0
            or pk_ex_bud > 0
        ):
            unknown_reasons = sorted(set(unknown_reasons + ["favourable_label_with_non_complete_state"]))

    has_block = bool(
        pack_violations
        or citation_violations
        or supersession_violations
        or write_violations
        or permission_violations
        or binding_violations
        or contradictions
        or stale_records
        or inventory_weakening
    )
    has_unknown = bool(
        unknown_reasons
        or ghost_records
        or unknown_kinds
        or out_of_inventory_items
        or duplicate_items
        or pk_total == 0
        or pk_unk > 0
        or cit_unk > 0
        or perm_unk > 0
        or wr_unk > 0
        or sup_cyc > 0
        or sup_ghost > 0
        or sup_unk > 0
        or not pack_denominator["reconciled"]
        or not citation_denominator["reconciled"]
        or not supersession_denominator["reconciled"]
        or not write_denominator["reconciled"]
        or not permission_denominator["reconciled"]
    )
    has_partial = bool(partial_reasons or pk_ex_bud > 0)

    reasons = sorted(
        set(
            pack_violations
            + citation_violations
            + supersession_violations
            + write_violations
            + permission_violations
            + binding_violations
            + contradictions
            + stale_records
            + out_of_inventory_items
            + duplicate_items
            + ghost_records
            + unknown_kinds
            + inventory_weakening
            + unknown_reasons
            + polarity_unknown_reasons
            + partial_reasons
        )
    )

    if has_block:
        verdict = VERDICT_BLOCKED
        phase = "blocked"
    elif polarity_unknown_reasons:
        verdict = VERDICT_UNKNOWN_POLARITY
        phase = "unknown"
    elif has_unknown:
        verdict = VERDICT_UNKNOWN
        phase = "unknown"
    elif has_partial:
        verdict = VERDICT_PARTIAL
        phase = "partial"
    else:
        verdict = VERDICT_COMPLETE
        phase = "reconciled"

    # Principal-isolated pack view (existence-hiding: contains ONLY visible included citations;
    # shape, counts, ordering, and access_outcome do NOT reveal whether hidden sources exist.)
    principal_pack = {
        "viewer_principal_id": viewer_pid,
        "included_fact_count": pk_inc,
        "included_token_total": counted_included_tokens,
        "max_token_budget": max_tokens,
        "included_citations": sorted(
            principal_included_citations, key=lambda x: (_canon_id(x["fact_id"]), _canon_id(x["citation_id"]))
        ),
        "absence_claimable": False,
    }

    counts = {
        "facts_total": pk_total,
        "facts_included": pk_inc,
        "facts_excluded_budget": pk_ex_bud,
        "facts_excluded_permission": pk_ex_perm,
        "facts_superseded": pk_sup,
        "facts_unknown": pk_unk,
        "counted_included_tokens": counted_included_tokens,
        "max_token_budget": max_tokens,
        "citations_total": cit_total,
        "citations_verified": cit_ver,
        "citations_invalid_span": cit_invalid_span,
        "citations_stale_version": cit_stale,
        "citations_ghost": cit_ghost,
        "citations_superseded_as_current": cit_sup_cur,
        "citations_excluded_permission": cit_ex_perm,
        "citations_unknown": cit_unk,
        "supersession_links_total": sup_total,
        "supersession_valid": sup_valid,
        "supersession_cycle_or_self": sup_cyc,
        "supersession_ghost": sup_ghost,
        "supersession_fork": sup_fork,
        "supersession_unknown": sup_unk,
        "derived_max_chain_length": max_chain_len,
        "writes_total": wr_total,
        "writes_fresh": wr_fresh,
        "writes_stale_refused": wr_stale_refused,
        "writes_stale_violation": wr_stale_viol,
        "writes_unknown": wr_unk,
        "sources_total": perm_total,
        "sources_visible": perm_vis,
        "sources_hidden": perm_hid,
        "sources_unknown_permission": perm_unk,
        "pack_violations_count": len(pack_violations),
        "citation_violations_count": len(citation_violations),
        "supersession_violations_count": len(supersession_violations),
        "write_violations_count": len(write_violations),
        "permission_violations_count": len(permission_violations),
        "binding_violations_count": len(binding_violations),
        "contradictions_count": len(contradictions),
        "stale_records_count": len(stale_records),
        "out_of_inventory_count": len(out_of_inventory_items),
        "duplicate_items_count": len(duplicate_items),
        "ghost_records_count": len(ghost_records),
        "unknown_kinds_count": len(unknown_kinds),
        "inventory_weakening_count": len(inventory_weakening),
        "secret_redactions_count": len(redactions),
    }

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "compile_run_id": run_id,
        "compile_phase": phase,
        "surface": surf,
        "fleet_id": fl_id,
        "node_id": nd_id,
        "viewer_principal_id": viewer_pid,
        "as_of_utc": as_of_utc,
        "declared_scope": safe_scope,
        "declared_label": safe_lbl,
        "verdict": verdict,
        "absence_claimable": False,
        "unkeyed_seal_notice": "unkeyed SHA-256 tamper-evident checksum only (not a keyed signature)",
        "policy_seal": policy_seal,
        "pack_denominator": pack_denominator,
        "citation_denominator": citation_denominator,
        "supersession_denominator": supersession_denominator,
        "write_denominator": write_denominator,
        "permission_denominator": permission_denominator,
        "principal_pack": principal_pack,
        "pack_records": pack_records,
        "counts": counts,
        "pack_violations": pack_violations,
        "citation_violations": citation_violations,
        "supersession_violations": supersession_violations,
        "write_violations": write_violations,
        "permission_violations": permission_violations,
        "binding_violations": binding_violations,
        "contradictions": contradictions,
        "stale_records": stale_records,
        "out_of_inventory_items": out_of_inventory_items,
        "duplicate_items": duplicate_items,
        "ghost_records": ghost_records,
        "unknown_kinds": unknown_kinds,
        "inventory_weakening": inventory_weakening,
        "secret_redactions": redactions,
        "reasons": reasons,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
    }
    report["report_seal"] = compute_report_seal(report)
    return report


# ---------------------------------------------------------------------------
# Shared verdict-vs-shape cross-check (NO module-local weaker cross-check!)
# ---------------------------------------------------------------------------

_REQUIRED_REPORT_COUNT_KEYS: frozenset[str] = frozenset(
    {
        "facts_total",
        "facts_included",
        "facts_excluded_budget",
        "facts_excluded_permission",
        "facts_superseded",
        "facts_unknown",
        "counted_included_tokens",
        "max_token_budget",
        "citations_total",
        "citations_verified",
        "citations_invalid_span",
        "citations_stale_version",
        "citations_ghost",
        "citations_superseded_as_current",
        "citations_excluded_permission",
        "citations_unknown",
        "supersession_links_total",
        "supersession_valid",
        "supersession_cycle_or_self",
        "supersession_ghost",
        "supersession_fork",
        "supersession_unknown",
        "derived_max_chain_length",
        "writes_total",
        "writes_fresh",
        "writes_stale_refused",
        "writes_stale_violation",
        "writes_unknown",
        "sources_total",
        "sources_visible",
        "sources_hidden",
        "sources_unknown_permission",
        "pack_violations_count",
        "citation_violations_count",
        "supersession_violations_count",
        "write_violations_count",
        "permission_violations_count",
        "binding_violations_count",
        "contradictions_count",
        "stale_records_count",
        "out_of_inventory_count",
        "duplicate_items_count",
        "ghost_records_count",
        "unknown_kinds_count",
        "inventory_weakening_count",
        "secret_redactions_count",
    }
)

_DENOMINATOR_SPECS: tuple[DenominatorSpec, ...] = (
    DenominatorSpec(
        section="pack_denominator",
        total_key="facts_total",
        component_keys=("included", "excluded_budget", "excluded_permission", "superseded", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("excluded_budget", "unknown"),
    ),
    DenominatorSpec(
        section="citation_denominator",
        total_key="citations_total",
        component_keys=("verified", "invalid_span", "stale_version", "ghost_source_or_fact", "superseded_as_current", "excluded_permission", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("invalid_span", "stale_version", "ghost_source_or_fact", "superseded_as_current", "unknown"),
    ),
    DenominatorSpec(
        section="supersession_denominator",
        total_key="links_total",
        component_keys=("valid_links", "cycle_or_self", "ghost_endpoint", "contradictory_fork", "unknown"),
        require_positive_when_complete=False,
        require_zero_keys_when_complete=("cycle_or_self", "ghost_endpoint", "contradictory_fork", "unknown"),
    ),
    DenominatorSpec(
        section="write_denominator",
        total_key="writes_total",
        component_keys=("fresh_accepted", "stale_refused", "stale_violation", "unknown"),
        require_positive_when_complete=False,
        require_zero_keys_when_complete=("stale_violation", "unknown"),
    ),
    DenominatorSpec(
        section="permission_denominator",
        total_key="sources_total",
        component_keys=("visible", "hidden", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("unknown",),
    ),
)

_SUMMARY_COUNT_BINDINGS: tuple[tuple[str, str, str], ...] = (
    ("facts_total", "pack_denominator", "facts_total"),
    ("facts_included", "pack_denominator", "included"),
    ("facts_excluded_budget", "pack_denominator", "excluded_budget"),
    ("facts_excluded_permission", "pack_denominator", "excluded_permission"),
    ("facts_superseded", "pack_denominator", "superseded"),
    ("facts_unknown", "pack_denominator", "unknown"),
    ("counted_included_tokens", "pack_denominator", "counted_included_tokens"),
    ("max_token_budget", "pack_denominator", "max_token_budget"),
    ("citations_total", "citation_denominator", "citations_total"),
    ("citations_verified", "citation_denominator", "verified"),
    ("citations_invalid_span", "citation_denominator", "invalid_span"),
    ("citations_stale_version", "citation_denominator", "stale_version"),
    ("citations_ghost", "citation_denominator", "ghost_source_or_fact"),
    ("citations_superseded_as_current", "citation_denominator", "superseded_as_current"),
    ("citations_excluded_permission", "citation_denominator", "excluded_permission"),
    ("citations_unknown", "citation_denominator", "unknown"),
    ("supersession_links_total", "supersession_denominator", "links_total"),
    ("supersession_valid", "supersession_denominator", "valid_links"),
    ("supersession_cycle_or_self", "supersession_denominator", "cycle_or_self"),
    ("supersession_ghost", "supersession_denominator", "ghost_endpoint"),
    ("supersession_fork", "supersession_denominator", "contradictory_fork"),
    ("supersession_unknown", "supersession_denominator", "unknown"),
    ("derived_max_chain_length", "supersession_denominator", "derived_max_chain_length"),
    ("writes_total", "write_denominator", "writes_total"),
    ("writes_fresh", "write_denominator", "fresh_accepted"),
    ("writes_stale_refused", "write_denominator", "stale_refused"),
    ("writes_stale_violation", "write_denominator", "stale_violation"),
    ("writes_unknown", "write_denominator", "unknown"),
    ("sources_total", "permission_denominator", "sources_total"),
    ("sources_visible", "permission_denominator", "visible"),
    ("sources_hidden", "permission_denominator", "hidden"),
    ("sources_unknown_permission", "permission_denominator", "unknown"),
)

_LIST_COUNT_BINDINGS: tuple[tuple[str, str], ...] = (
    ("pack_violations_count", "pack_violations"),
    ("citation_violations_count", "citation_violations"),
    ("supersession_violations_count", "supersession_violations"),
    ("write_violations_count", "write_violations"),
    ("permission_violations_count", "permission_violations"),
    ("binding_violations_count", "binding_violations"),
    ("contradictions_count", "contradictions"),
    ("stale_records_count", "stale_records"),
    ("out_of_inventory_count", "out_of_inventory_items"),
    ("duplicate_items_count", "duplicate_items"),
    ("ghost_records_count", "ghost_records"),
    ("unknown_kinds_count", "unknown_kinds"),
    ("inventory_weakening_count", "inventory_weakening"),
    ("secret_redactions_count", "secret_redactions"),
)


def verify_report_seal_and_rederive(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify report seal, cross-check via shared verdict_shape_guard, and re-derive if source given."""
    if not isinstance(report, Mapping):
        raise CitedContextCompilerFailure("type_error", "report must be a mapping")
    if report.get("schema") != REPORT_SCHEMA:
        raise CitedContextCompilerFailure("schema_mismatch", f"report.schema must be {REPORT_SCHEMA}")
    if report.get("absence_claimable") is not False:
        raise CitedContextCompilerFailure("verdict_contradiction", "report.absence_claimable must be False")
    rep_seal = _check_seal(report, "report_seal", compute_report_seal, "report")

    pk_den = report.get("pack_denominator")
    tokens_within = bool(
        isinstance(pk_den, Mapping)
        and type(pk_den.get("counted_included_tokens")) is int
        and type(pk_den.get("max_token_budget")) is int
        and pk_den["counted_included_tokens"] <= pk_den["max_token_budget"]
    )
    try:
        check_verdict_shape(
            report,
            allowed_verdicts=ALLOWED_VERDICTS,
            complete_verdicts=COMPLETE_VERDICTS,
            required_count_keys=_REQUIRED_REPORT_COUNT_KEYS,
            phase_key="compile_phase",
            allowed_phases=ALLOWED_PHASES,
            allowed_complete_phases_by_verdict=COMPLETE_PHASES_BY_VERDICT,
            summary_bindings=_SUMMARY_COUNT_BINDINGS,
            list_count_bindings=_LIST_COUNT_BINDINGS,
            denominator_specs=_DENOMINATOR_SPECS,
            required_positive_counts_when_complete=frozenset({"facts_total", "citations_total", "sources_total"}),
            zero_required_counts_when_complete=frozenset(
                {
                    "facts_excluded_budget",
                    "facts_unknown",
                    "citations_invalid_span",
                    "citations_stale_version",
                    "citations_ghost",
                    "citations_superseded_as_current",
                    "citations_unknown",
                    "supersession_cycle_or_self",
                    "supersession_ghost",
                    "supersession_fork",
                    "supersession_unknown",
                    "writes_stale_violation",
                    "writes_unknown",
                    "sources_unknown_permission",
                    "pack_violations_count",
                    "citation_violations_count",
                    "supersession_violations_count",
                    "write_violations_count",
                    "permission_violations_count",
                    "binding_violations_count",
                    "contradictions_count",
                    "stale_records_count",
                    "out_of_inventory_count",
                    "duplicate_items_count",
                    "ghost_records_count",
                    "unknown_kinds_count",
                    "inventory_weakening_count",
                    "secret_redactions_count",
                }
            ),
            require_empty_lists_when_complete=frozenset(
                {
                    "pack_violations",
                    "citation_violations",
                    "supersession_violations",
                    "write_violations",
                    "permission_violations",
                    "binding_violations",
                    "contradictions",
                    "stale_records",
                    "out_of_inventory_items",
                    "duplicate_items",
                    "ghost_records",
                    "unknown_kinds",
                    "inventory_weakening",
                    "secret_redactions",
                    "reasons",
                }
            ),
            complete_predicates=(("token_budget_within_limit", tokens_within),),
        )
    except VerdictShapeViolation as exc:
        raise CitedContextCompilerFailure(exc.code, exc.reason) from exc

    if source is not None:
        if not isinstance(source, Mapping):
            raise CitedContextCompilerFailure("type_error", "source must be a mapping")
        rederived = evaluate_cited_context_compiler(**source)
        if rederived["report_seal"] != rep_seal or rederived["verdict"] != report["verdict"]:
            raise CitedContextCompilerFailure(
                "source_rederivation_mismatch",
                "supplied report disagrees with source-rederived evaluation",
            )
        if rederived["counts"] != report["counts"]:
            raise CitedContextCompilerFailure(
                "source_rederivation_mismatch",
                "supplied counts disagree with source-rederived counts",
            )
        return {"verification_mode": "source_rederived", "report_seal": rep_seal, "verified": True}

    return {"verification_mode": "seal_only", "report_seal": rep_seal, "verified": True}


# ---------------------------------------------------------------------------
# KG Export & Wired Surface Projections
# ---------------------------------------------------------------------------


def export_ccc_kg_triples(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal/shape (and re-derive if source provided), then emit typed KG triples."""
    vinfo = verify_report_seal_and_rederive(report, source=source)
    run_id = report["compile_run_id"]
    subj = f"ccc_run:{run_id}"
    triples: list[dict[str, Any]] = [
        {"subject": subj, "predicate": "ccc:verdict", "object": report["verdict"], "absence_claimable": False},
        {"subject": subj, "predicate": "ccc:compile_phase", "object": report["compile_phase"], "absence_claimable": False},
        {"subject": subj, "predicate": "ccc:report_seal", "object": vinfo["report_seal"], "absence_claimable": False},
        {"subject": subj, "predicate": "ccc:verification_mode", "object": vinfo["verification_mode"], "absence_claimable": False},
        {"subject": subj, "predicate": "ccc:absence_claimable", "object": False, "absence_claimable": False},
    ]
    for ck, cv in sorted(report["counts"].items()):
        triples.append({"subject": subj, "predicate": f"ccc:count_{ck}", "object": cv, "absence_claimable": False})
    return {
        "schema": KG_SCHEMA,
        "compile_run_id": run_id,
        "verdict": report["verdict"],
        "verification_mode": vinfo["verification_mode"],
        "absence_claimable": False,
        "triple_count": len(triples),
        "triples": triples,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    vinfo = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "portal_hub",
        "compile_run_id": report["compile_run_id"],
        "verdict": report["verdict"],
        "compile_phase": report["compile_phase"],
        "verification_mode": vinfo["verification_mode"],
        "absence_claimable": False,
        "report_seal": vinfo["report_seal"],
        "counts": dict(report["counts"]),
        "principal_pack": dict(report["principal_pack"]),
    }


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    vinfo = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "model_gateway",
        "compile_run_id": report["compile_run_id"],
        "verdict": report["verdict"],
        "verification_mode": vinfo["verification_mode"],
        "absence_claimable": False,
        "report_seal": vinfo["report_seal"],
        "counted_included_tokens": report["counts"]["counted_included_tokens"],
        "max_token_budget": report["counts"]["max_token_budget"],
        "facts_included": report["counts"]["facts_included"],
        "facts_excluded_budget": report["counts"]["facts_excluded_budget"],
    }


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    vinfo = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "policy_compile",
        "compile_run_id": report["compile_run_id"],
        "verdict": report["verdict"],
        "verification_mode": vinfo["verification_mode"],
        "absence_claimable": False,
        "report_seal": vinfo["report_seal"],
        "policy_seal": report["policy_seal"],
        "sources_unknown_permission": report["counts"]["sources_unknown_permission"],
        "writes_stale_violation": report["counts"]["writes_stale_violation"],
        "citations_superseded_as_current": report["counts"]["citations_superseded_as_current"],
    }
