"""Dasel #8: Selector dialect / version migration honesty (v2 is not v3).

Pure-stdlib offline evaluator ensuring every stored selector/query carries an
explicit dialect and structured version (unversioned = unknown_dialect, never
assumed current), dialect inference from shape is labelled as inference with
confidence < 1.0 (never certainty), translations are verified semantically on
fixture documents with pinned boundary semantics (leading dot, slice
inclusivity, negative index, missing-vs-null, string quoting), untranslatable
constructs fail closed as blocked/unknown (never approximated or counted as
translated-with-note), same-text-different-meaning traps are enumerated with
both meanings, and all 12 declared inventories reconcile against derived
denominators.

Zero Go binaries, zero third-party parsers, zero ``eval``/``exec``. YAML, HCL,
and KDL have no stdlib parser and stay de-scoped as ``unknown_unsupported_format``
(never regex-parsed). Live migration/execution surfaces stay offline/fixture-only.
``absence_claimable: False`` on every record, verdict, projection, and KG triple.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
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

POLICY_SCHEMA = "compose_core.sdm_policy/1"
INVENTORY_SCHEMA = "compose_core.sdm_inventory/1"
DIALECT_SCHEMA = "compose_core.sdm_dialect/1"
VERSION_SCHEMA = "compose_core.sdm_version/1"
SELECTOR_SCHEMA = "compose_core.sdm_selector/1"
CONSTRUCT_SCHEMA = "compose_core.sdm_construct/1"
TRANSLATED_SCHEMA = "compose_core.sdm_translated/1"
PARTIAL_SCHEMA = "compose_core.sdm_partial/1"
BLOCKED_SCHEMA = "compose_core.sdm_blocked/1"
UNTRANSLATABLE_SCHEMA = "compose_core.sdm_untranslatable/1"
TRAP_SCHEMA = "compose_core.sdm_trap/1"
FIXTURE_DOC_SCHEMA = "compose_core.sdm_fixture_doc/1"
SEMANTIC_DIFF_SCHEMA = "compose_core.sdm_semantic_diff/1"
UNKNOWN_DIALECT_SCHEMA = "compose_core.sdm_unknown_dialect/1"
REPORT_SCHEMA = "compose_core.sdm_report/1"
KG_SCHEMA = "compose_core.sdm_kg_triples/1"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "dasel_go_binary",
    "yaml_hcl_kdl_parsers",
    "live_selector_migration_runtime",
)

CANONICAL_DIALECT_KINDS: frozenset[str] = frozenset(
    {"dasel_selector", "jsonpath_selector", "dot_path_selector"}
)
CANONICAL_SELECTOR_VERDICTS: frozenset[str] = frozenset(
    {"translated", "partial", "blocked", "unknown_dialect"}
)
CANONICAL_VERSION_ORIGINS: frozenset[str] = frozenset(
    {"declared", "inferred", "missing"}
)
CANONICAL_QUOTING_MODES: frozenset[str] = frozenset(
    {"single_or_double_literal", "double_only_literal", "strict_key_vs_index", "unquoted_only"}
)
CANONICAL_CONSTRUCT_KINDS: frozenset[str] = frozenset(
    {
        "field_access",
        "leading_dot_root",
        "array_index",
        "array_slice",
        "negative_index",
        "quoted_key",
        "missing_check",
        "put_subcommand",
        "delete_subcommand",
        "mutate_in_place",
        "regex_backref",
        "recursive_wildcard_update",
        "dynamic_eval",
        "yaml_anchor",
        "hcl_block_expr",
        "kdl_node_prop",
    }
)
TRANSLATABLE_CONSTRUCTS: frozenset[str] = frozenset(
    {
        "field_access",
        "leading_dot_root",
        "array_index",
        "array_slice",
        "quoted_key",
        "missing_check",
    }
)
UNTRANSLATABLE_CONSTRUCTS: frozenset[str] = frozenset(
    {
        "put_subcommand",
        "delete_subcommand",
        "mutate_in_place",
        "regex_backref",
        "recursive_wildcard_update",
        "dynamic_eval",
        "yaml_anchor",
        "hcl_block_expr",
        "kdl_node_prop",
    }
)
CANONICAL_EQUIVALENCE_STATUSES: frozenset[str] = frozenset(
    {"equivalent_in_fixtures", "partial_difference", "untranslatable", "unknown_insufficient_fixtures"}
)
CANONICAL_TRAP_KINDS: frozenset[str] = frozenset(
    {
        "same_text_different_meaning",
        "slice_inclusivity_flip",
        "negative_index_behavior_flip",
        "leading_dot_parse_error",
        "missing_vs_null_conflation",
        "quoting_key_change",
    }
)
CANONICAL_DIFF_KINDS: frozenset[str] = frozenset(
    {
        "slice_inclusivity_difference",
        "negative_index_difference",
        "leading_dot_parse_error",
        "missing_vs_null_difference",
        "quoting_key_difference",
        "value_mismatch",
        "type_mismatch",
        "parse_error_in_target",
        "parse_error_in_source",
    }
)

MAX_ITEMS_CAP = 10_000
MAX_VERSION_NUM_CAP = 1_000
MAX_RECORD_AGE_SECONDS_CAP = 86400 * 365 * 5
MAX_AST_STEPS = 256

DEFAULT_POLICY: dict[str, Any] = {
    "max_selectors": 2_000,
    "max_fixtures": 500,
    "max_record_age_seconds": 86400 * 30,
    "require_explicit_version": True,
    "require_fixture_comparison": True,
    "allow_unversioned_as_current": False,
    "allow_inferred_as_certain": False,
    "allow_approximated_untranslatable": False,
    "allow_silent_trap": False,
    "allow_missing_null_conflation": False,
    "allow_ghost_version": False,
    "min_fixtures_for_equivalence": 1,
}

_POLICY_ALLOWED_KEYS: frozenset[str] = frozenset({"schema", *DEFAULT_POLICY.keys()})
_UNSAFE_POLICY_KEY_RE = re.compile(
    r"^(?:skip|trust|ignore|disable|bypass|allow_unsafe|force|override)", re.IGNORECASE
)
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})$")
_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_ZERO_WIDTH_CHARS: frozenset[str] = frozenset({"\u200b", "\u200c", "\u200d", "\ufeff", "\u00a0", "\u202f", "\u2060"})

# Meaning-inverting / antonym / scope / hedging guards for rationale & labels
_MEANING_INVERT_RE = re.compile(
    r"\b(?:not|never|no|none|untranslatable|different[_\s\-]*meaning|incompatible|exclusive|conflated|error|dropped|removed|missing\s+unverified|unverified|partial|blocked|unknown|incomplete|subset)\b",
    re.IGNORECASE,
)
_FAV_CLAIM_RE = re.compile(
    r"\b(?:complete|clean|fully[_\s\-]*migrated|equivalent|no[_\s\-]*differences|zero[_\s\-]*differences|verified|affirmed|safe|unrestricted|all[_\s\-]*migrated)\b",
    re.IGNORECASE,
)

_SDM_EXTRA_AFFIRMED_TERMS: tuple[str, ...] = (
    "selector", "selectors", "dialect", "dialects", "version", "versions",
    "migration", "migrated", "translate", "translated", "translation",
    "untranslatable", "construct", "constructs", "trap", "traps",
    "fixture", "fixtures", "document", "documents", "semantic", "semantics",
    "difference", "differences", "equivalent", "equivalence", "complete",
    "verified", "clean", "checked", "exact", "scope", "declared", "recorded",
    "source", "target", "boundary", "slice", "inclusive", "exclusive",
    "negative", "index", "leading", "dot", "quoting", "missing", "null",
    "strict", "reconciled", "zero", "unknown", "partial", "blocked", "audit",
    "audited", "digest", "inferred", "confidence", "case", "run", "mapping",
    "mapped", "preserved", "no", "none", "free", "without", "compatible",
    "proven", "field", "access", "array", "key", "keys", "path", "paths",
    "meaning", "meanings", "same", "text", "both", "enumerated",
    "dasel", "jsonpath", "value", "values", "compared", "comparison",
    "sel", "adjusted", "rewritten", "normalized", "doc",
)

_INV_PAIRS: tuple[tuple[str, str], ...] = (
    ("expected_dialect_ids", "declared_dialect_count"),
    ("expected_version_ids", "declared_version_count"),
    ("expected_selector_ids", "declared_selector_count"),
    ("expected_construct_ids", "declared_construct_count"),
    ("expected_translated_ids", "declared_translated_count"),
    ("expected_partial_ids", "declared_partial_count"),
    ("expected_blocked_ids", "declared_blocked_count"),
    ("expected_untranslatable_ids", "declared_untranslatable_count"),
    ("expected_trap_ids", "declared_trap_count"),
    ("expected_fixture_doc_ids", "declared_fixture_doc_count"),
    ("expected_difference_ids", "declared_difference_count"),
    ("expected_unknown_dialect_ids", "declared_unknown_dialect_count"),
)

_INV_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "inventory_id", "migration_run_id", "inventory_label", "recorded_at_utc",
        "zero_untranslatable_expected", "zero_differences_expected", "zero_blocked_expected",
        "zero_partial_expected", "zero_traps_expected", "zero_unknown_dialects_expected",
        "inventory_seal",
        *(k for pair in _INV_PAIRS for k in pair),
    }
)
_DIALECT_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "dialect_id", "dialect_name", "dialect_kind", "is_stdlib",
        "supported_grammar_constructs", "recorded_at_utc", "dialect_seal",
    }
)
_VERSION_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "version_id", "dialect_id", "structured_version", "label_aliases",
        "slice_inclusive", "negative_index_allowed", "leading_dot_allowed",
        "missing_vs_null_strict", "quoting_mode", "is_ghost", "recorded_at_utc",
        "version_seal",
    }
)
_SELECTOR_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "selector_id", "migration_run_id", "raw_text", "canonical_text",
        "source_dialect_id", "source_version_id", "target_dialect_id", "target_version_id",
        "target_text", "version_origin", "inferred_confidence", "inferred_certain",
        "migration_verdict", "construct_ids", "rationale_text", "declared_scope",
        "recorded_at_utc", "selector_seal",
    }
)
_CONSTRUCT_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "construct_id", "migration_run_id", "selector_id", "dialect_id",
        "construct_kind", "translatable", "target_equivalent_kind", "rationale_text",
        "recorded_at_utc", "construct_seal",
    }
)
_TRANSLATED_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "translated_id", "migration_run_id", "selector_id", "source_text",
        "target_text", "equivalence_status", "fixture_doc_ids", "rationale_text",
        "recorded_at_utc", "translated_seal",
    }
)
_PARTIAL_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "partial_id", "migration_run_id", "selector_id", "source_text",
        "target_text", "reason_code", "difference_ids", "rationale_text",
        "recorded_at_utc", "partial_seal",
    }
)
_BLOCKED_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "blocked_id", "migration_run_id", "selector_id", "source_text",
        "target_text", "reason_code", "untranslatable_construct_ids", "trap_ids",
        "rationale_text", "recorded_at_utc", "blocked_seal",
    }
)
_UNTRANSLATABLE_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "untranslatable_id", "migration_run_id", "construct_id", "selector_id",
        "construct_kind", "reason_code", "rationale_text", "recorded_at_utc",
        "untranslatable_seal",
    }
)
_TRAP_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "trap_id", "migration_run_id", "selector_id", "trap_kind",
        "selector_text", "source_meaning", "target_meaning", "fixture_doc_id",
        "rationale_text", "recorded_at_utc", "trap_seal",
    }
)
_FIXTURE_DOC_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "fixture_doc_id", "migration_run_id", "document_label",
        "declared_format", "document", "content_digest", "exercises_constructs",
        "recorded_at_utc", "fixture_doc_seal",
    }
)
_DIFF_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "difference_id", "migration_run_id", "selector_id", "fixture_doc_id",
        "difference_kind", "source_result", "target_result", "source_meaning",
        "target_meaning", "rationale_text", "recorded_at_utc", "difference_seal",
    }
)
_UNKNOWN_DIALECT_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "unknown_dialect_id", "migration_run_id", "selector_id",
        "raw_dialect_label", "raw_version_label", "reason_code", "rationale_text",
        "recorded_at_utc", "unknown_dialect_seal",
    }
)
_REPORT_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "migration_run_id", "as_of_utc", "verdict", "complete",
        "equivalent_in_migrated_scope", "absence_claimable", "declared_label",
        "declared_scope", "label_redacted", "denominator", "version_counts",
        "policy", "refusals", "reasons", "contradictions", "path_anomalies",
        "traps_derived", "differences_derived", "selector_verdicts_derived",
        "sealed_inputs", "inventory_id", "report_seal", "verification_scope",
        "wired_surfaces", "de_scoped_surfaces", "de_scoped_formats",
        "offline_records_only", "live_migration_executed", "seal_disclaimer",
    }
)

_STRUCTURED_VERSION_KEYS: frozenset[str] = frozenset({"major", "minor", "label"})

# Sentinel object distinguishing a missing key from JSON null (None)
class _MissingType:
    __slots__ = ()

    def __repr__(self) -> str:
        return "<MISSING>"


MISSING = _MissingType()


class SelectorDialectMigrationFailure(ValueError):
    """Raised on strict schema, type, policy, bound, seal, or integrity violations."""


# ---------------------------------------------------------------------------
# Pure-stdlib helpers: canonical JSON, seals, strict types, text normalization
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _seal_record(prefix: str, rec: Mapping[str, Any], seal_field: str) -> str:
    body = {k: v for k, v in rec.items() if k != seal_field}
    return f"{prefix}:{_sha256_hex(_canonical_json(body))}"


def _verify_seal(prefix: str, rec: Mapping[str, Any], seal_field: str) -> bool:
    got = rec.get(seal_field)
    if type(got) is not str or not got.startswith(f"{prefix}:"):
        return False
    return got == _seal_record(prefix, rec, seal_field)


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise SelectorDialectMigrationFailure(f"{field} must be strict str")
    if not allow_empty and not val.strip():
        raise SelectorDialectMigrationFailure(f"{field} must be non-empty strict str")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise SelectorDialectMigrationFailure(f"{field} must be strict bool")
    return val


def _require_strict_int(
    val: Any,
    field: str,
    *,
    min_val: int = 0,
    max_val: int = MAX_ITEMS_CAP,
) -> int:
    if type(val) is not int or isinstance(val, bool):
        raise SelectorDialectMigrationFailure(f"{field} must be strict int")
    if val < min_val or val > max_val:
        raise SelectorDialectMigrationFailure(f"{field} out of bounds [{min_val}, {max_val}]: {val}")
    return val


def _require_strict_float(
    val: Any,
    field: str,
    *,
    min_val: float = 0.0,
    max_val: float = 1.0,
) -> float:
    if type(val) not in (int, float) or isinstance(val, bool):
        raise SelectorDialectMigrationFailure(f"{field} must be numeric (non-bool)")
    fv = float(val)
    if not math.isfinite(fv):
        raise SelectorDialectMigrationFailure(f"{field} must be finite")
    if fv < min_val or fv > max_val:
        raise SelectorDialectMigrationFailure(f"{field} out of bounds [{min_val}, {max_val}]")
    return fv


def _check_json_safe(obj: Any, field: str, *, _depth: int = 0) -> None:
    if _depth > 64:
        raise SelectorDialectMigrationFailure(f"{field} nesting too deep")
    if obj is None or type(obj) in (bool, int, str):
        if type(obj) is int and abs(obj) > 10**100:
            raise SelectorDialectMigrationFailure(f"{field} integer magnitude exceeds bound")
        return
    if type(obj) is float:
        if not math.isfinite(obj):
            raise SelectorDialectMigrationFailure(f"{field} contains non-finite float")
        return
    if type(obj) is list:
        for idx, item in enumerate(obj):
            _check_json_safe(item, f"{field}[{idx}]", _depth=_depth + 1)
        return
    if type(obj) is dict:
        for k, v in obj.items():
            if type(k) is not str:
                raise SelectorDialectMigrationFailure(f"{field} mapping key must be strict str")
            _check_json_safe(v, f"{field}.{k}", _depth=_depth + 1)
        return
    raise SelectorDialectMigrationFailure(f"{field} unsupported value type: {type(obj).__name__}")


def _check_allowed_keys(rec: Mapping[str, Any], allowed: frozenset[str], label: str) -> None:
    if not isinstance(rec, Mapping) or type(rec) is not dict:
        raise SelectorDialectMigrationFailure(f"{label} must be a dict")
    unknown = sorted(set(rec.keys()) - allowed)
    if unknown:
        raise SelectorDialectMigrationFailure(f"Unknown key(s) in {label}: {unknown}")


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field)
    if not _ISO_UTC_RE.match(s):
        raise SelectorDialectMigrationFailure(f"{field} must be strict ISO-8601 UTC/offset timestamp: {s!r}")
    norm = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise SelectorDialectMigrationFailure(f"{field} invalid timestamp: {s!r}") from exc
    if dt.tzinfo is None:
        raise SelectorDialectMigrationFailure(f"{field} requires timezone")
    return dt.astimezone(timezone.utc)


def _require_str_list(val: Any, field: str) -> list[str]:
    if type(val) is not list:
        raise SelectorDialectMigrationFailure(f"{field} must be a list")
    out: list[str] = []
    for idx, item in enumerate(val):
        out.append(_require_strict_str(item, f"{field}[{idx}]"))
    return out


def _detect_text_anomalies(text: str) -> list[str]:
    anomalies: list[str] = []
    if any(ch in _ZERO_WIDTH_CHARS for ch in text):
        anomalies.append("zero_width_char")
    for ch in text:
        if ord(ch) > 127:
            cat = unicodedata.category(ch)
            if cat.startswith("L"):
                name = unicodedata.name(ch, "")
                if any(scr in name for scr in ("CYRILLIC", "GREEK", "FULLWIDTH", "MATHEMATICAL")):
                    anomalies.append("unicode_homoglyph")
                    break
            elif ch not in ("\u2018", "\u2019", "\u201c", "\u201d", "\u2013", "\u2014", "\u2192", "\u2194"):
                anomalies.append("non_ascii_char")
                break
    return sorted(set(anomalies))


def _detect_selector_anomalies(raw_text: str) -> list[str]:
    anomalies = _detect_text_anomalies(raw_text)
    s = raw_text.strip()
    if ".." in s:
        anomalies.append("double_dot_or_traversal")
    if "//" in s:
        anomalies.append("duplicate_slash_separator")
    if re.search(r"(?:^|[./])(?:\.\.?)(?:[./]|$)", s) and s != ".":
        # Allow standalone leading dot `.a.b` (dialect rule) but flag `.` or `..` segments
        if re.search(r"(?:^|\.)\.\.(?:\.|$)", s) or re.search(r"\./|\.\.", s) or s.endswith("."):
            anomalies.append("dot_traversal_segment")
    if re.search(r"(?:%[0-9a-fA-F]{2}|\\x[0-9a-fA-F]{2}|\\u[0-9a-fA-F]{4})", s):
        anomalies.append("encoded_escape_in_selector")
    return sorted(set(anomalies))


def _normalize_label_text(text: str) -> str:
    """Meaning-preserving normalizer for labels/rationale (case, punctuation, ws, curly quotes)."""
    t = text.replace("\u2018", "'").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    t = _pg_normalize_surface(t)
    t = re.sub(r"[^\w\s'\-]", " ", t)
    return re.sub(r"\s+", " ", t).strip().lower()


def _normalize_version_spelling(label: str) -> str:
    """Canonicalize version-label spelling variants of the same version (e.g. 'V2', 'v2.0', 'v 2' -> '2.0')."""
    s = label.strip().lower()
    s = re.sub(r"[\s_\-]+", "", s)
    s = re.sub(r"^version", "", s)
    s = re.sub(r"^v(?=\d)", "", s)
    if re.fullmatch(r"\d+", s):
        return f"{int(s)}.0"
    m = re.fullmatch(r"(\d+)\.(\d+)", s)
    if m:
        return f"{int(m.group(1))}.{int(m.group(2))}"
    return s


def _normalize_selector_canonical_key(raw_text: str, dialect_kind: str, leading_dot_allowed: bool) -> str:
    """Equivalent selector spellings within ONE dialect map to the same canonical key."""
    s = raw_text.strip()
    # Normalize internal spacing around slice colons and brackets
    s = re.sub(r"\s*\[\s*", "[", s)
    s = re.sub(r"\s*\]\s*", "]", s)
    s = re.sub(r"\s*:\s*", ":", s)
    # Within a dialect, normalize bracket literal key access ['foo'] / ["foo"] to .foo when safe identifier
    if dialect_kind in ("dasel_selector", "jsonpath_selector", "dot_path_selector"):
        s = re.sub(r"""\[['"]([A-Za-z_][A-Za-z0-9_]*)['"]\]""", r".\1", s)
        s = re.sub(r"\s*\.\s*", ".", s)
    if dialect_kind == "jsonpath_selector" and s.startswith("$."):
        s = s[2:]
    if dialect_kind == "dasel_selector" and leading_dot_allowed and s.startswith("."):
        s = s[1:]
    return s


def _scrub_secret_text(text: str) -> tuple[str, bool]:
    if _shared_scan_secret_shapes(text):
        return "[REDACTED_SECRET]", True
    return text, False


# ---------------------------------------------------------------------------
# Pure-stdlib selector dialect inference (ALWAYS confidence < 1.0, never certain)
# ---------------------------------------------------------------------------


def infer_dialect_from_shape(selector_text: str) -> dict[str, Any]:
    """Infer dialect/version heuristically from syntax shape. ALWAYS labelled inferred & uncertain."""
    s = _require_strict_str(selector_text, "selector_text").strip()
    if s.startswith("$.") or s.startswith("$["):
        return {
            "inferred_dialect": "jsonpath_selector",
            "inferred_version": None,
            "origin": "inferred",
            "confidence": 0.72,
            "certain": False,
            "note": "Shape starts with JSONPath root '$'; version cannot be proven from shape alone.",
        }
    if s.startswith("."):
        return {
            "inferred_dialect": "dasel_selector",
            "inferred_version": "v2",
            "origin": "inferred",
            "confidence": 0.65,
            "certain": False,
            "note": "Leading dot suggests legacy dasel v2 syntax, not v3; unverified inference only.",
        }
    if re.search(r"\[-\d+\]", s):
        return {
            "inferred_dialect": "dasel_selector",
            "inferred_version": "v2",
            "origin": "inferred",
            "confidence": 0.6,
            "certain": False,
            "note": "Negative index suggests v2 semantics (errors in v3); unverified inference only.",
        }
    if re.search(r"\b(?:put|delete)\b", s):
        return {
            "inferred_dialect": "dasel_selector",
            "inferred_version": "v2",
            "origin": "inferred",
            "confidence": 0.55,
            "certain": False,
            "note": "Mutating subcommand token suggests legacy v2 CLI dialect; untranslatable in v3.",
        }
    return {
        "inferred_dialect": "unknown",
        "inferred_version": None,
        "origin": "inferred",
        "confidence": 0.25,
        "certain": False,
        "note": "Ambiguous selector shape; cannot identify dialect or version without explicit declaration.",
    }


# ---------------------------------------------------------------------------
# Pure-stdlib selector AST parser & evaluator with pinned boundary semantics
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _FieldStep:
    name: str
    quoted: bool
    quote_char: str  # "" | "'" | '"'


@dataclass(frozen=True)
class _IndexStep:
    index: int


@dataclass(frozen=True)
class _SliceStep:
    start: int | None
    end: int | None


_Step = _FieldStep | _IndexStep | _SliceStep

_UNTRANSLATABLE_TOKEN_RE = re.compile(
    r"^(?:put|delete|mutate)\b|(?:\(\?<=|\(\?<!|\\[1-9])|(?:\.\.\*)|\beval\s*\(|(?:&[a-z_][a-z0-9_]*|\*[a-z_][a-z0-9_]*)|\bresource\s+\"",
    re.IGNORECASE,
)


def _parse_selector_ast(
    raw_text: str,
    *,
    dialect_kind: str,
    leading_dot_allowed: bool,
    negative_index_allowed: bool,
    quoting_mode: str,
) -> tuple[list[_Step] | None, str | None, list[str]]:
    """Parse a bounded selector into typed AST steps.

    Returns ``(steps_or_none, error_code_or_none, detected_construct_kinds)``.
    """
    s = raw_text.strip()
    if not s:
        return None, "empty_selector", []
    if _UNTRANSLATABLE_TOKEN_RE.search(s):
        low = s.lower()
        ck = "put_subcommand" if low.startswith("put") else (
            "delete_subcommand" if low.startswith("delete") else (
                "mutate_in_place" if low.startswith("mutate") else (
                    "dynamic_eval" if "eval(" in low else (
                        "recursive_wildcard_update" if "..*" in low else (
                            "yaml_anchor" if re.match(r"^[&*]", s) else "regex_backref"
                        )
                    )
                )
            )
        )
        return None, f"untranslatable_construct:{ck}", [ck]

    constructs: list[str] = []
    if dialect_kind == "jsonpath_selector":
        if s.startswith("$."):
            s = s[2:]
        elif s.startswith("$["):
            s = s[1:]
        elif s == "$":
            return [], None, ["field_access"]
        else:
            return None, "jsonpath_missing_root_dollar", []
    elif s.startswith("."):
        constructs.append("leading_dot_root")
        if not leading_dot_allowed:
            return None, "leading_dot_parse_error", constructs
        s = s[1:]
        if not s:
            return [], None, constructs

    steps: list[_Step] = []
    i = 0
    n = len(s)
    while i < n:
        if len(steps) >= MAX_AST_STEPS:
            return None, "selector_too_complex", constructs
        ch = s[i]
        if ch == ".":
            i += 1
            if i >= n or s[i] == ".":
                return None, "invalid_dot_syntax", constructs
            continue
        if ch == "[":
            end_br = s.find("]", i + 1)
            if end_br < 0:
                return None, "unclosed_bracket", constructs
            inner = s[i + 1 : end_br].strip()
            i = end_br + 1
            if not inner:
                return None, "empty_bracket", constructs
            if (inner.startswith("'") and inner.endswith("'") and len(inner) >= 2) or (
                inner.startswith('"') and inner.endswith('"') and len(inner) >= 2
            ):
                qc = inner[0]
                if quoting_mode == "double_only_literal" and qc == "'":
                    return None, "single_quote_parse_error", [*constructs, "quoted_key"]
                if quoting_mode == "unquoted_only":
                    return None, "quoted_key_parse_error", [*constructs, "quoted_key"]
                constructs.append("quoted_key")
                steps.append(_FieldStep(name=inner[1:-1], quoted=True, quote_char=qc))
                continue
            if ":" in inner:
                parts = inner.split(":")
                if len(parts) != 2:
                    return None, "unsupported_slice_syntax", [*constructs, "array_slice"]
                p0, p1 = parts[0].strip(), parts[1].strip()
                try:
                    st = int(p0) if p0 else None
                    en = int(p1) if p1 else None
                except ValueError:
                    return None, "invalid_slice_bound", [*constructs, "array_slice"]
                constructs.append("array_slice")
                if (st is not None and st < 0) or (en is not None and en < 0):
                    constructs.append("negative_index")
                    if not negative_index_allowed:
                        return None, "negative_index_error", constructs
                steps.append(_SliceStep(start=st, end=en))
                continue
            if re.fullmatch(r"-?\d+", inner):
                idx = int(inner)
                constructs.append("array_index")
                if idx < 0:
                    constructs.append("negative_index")
                    if not negative_index_allowed:
                        return None, "negative_index_error", constructs
                steps.append(_IndexStep(index=idx))
                continue
            return None, "unsupported_bracket_expr", constructs
        if ch in ("'", '"'):
            qc = ch
            close = s.find(qc, i + 1)
            if close < 0:
                return None, "unclosed_quote", [*constructs, "quoted_key"]
            if quoting_mode == "double_only_literal" and qc == "'":
                return None, "single_quote_parse_error", [*constructs, "quoted_key"]
            if quoting_mode == "unquoted_only":
                return None, "quoted_key_parse_error", [*constructs, "quoted_key"]
            constructs.append("quoted_key")
            steps.append(_FieldStep(name=s[i + 1 : close], quoted=True, quote_char=qc))
            i = close + 1
            continue
        m = re.match(r"([A-Za-z0-9_\-]+)", s[i:])
        if not m:
            return None, "unexpected_selector_token", constructs
        tok = m.group(1)
        constructs.append("field_access")
        steps.append(_FieldStep(name=tok, quoted=False, quote_char=""))
        i += len(tok)

    return steps, None, sorted(set(constructs))


def _eval_selector_ast(
    doc: Any,
    steps: list[_Step],
    *,
    slice_inclusive: bool,
    negative_index_allowed: bool,
    missing_vs_null_strict: bool,
    quoting_mode: str,
) -> dict[str, Any]:
    """Evaluate AST against one fixture document, returning a strict typed result envelope."""
    cur: Any = doc
    for step in steps:
        if isinstance(step, _FieldStep):
            if isinstance(cur, dict):
                if step.name in cur:
                    cur = cur[step.name]
                    continue
                if missing_vs_null_strict:
                    return {"kind": "missing", "value": None, "type": "missing"}
                return {"kind": "null", "value": None, "type": "null"}
            if isinstance(cur, list):
                # Under strict_key_vs_index, quoted "0" never indexes a list!
                if step.quoted and quoting_mode == "strict_key_vs_index":
                    return {"kind": "missing" if missing_vs_null_strict else "null", "value": None, "type": "missing" if missing_vs_null_strict else "null"}
                if re.fullmatch(r"\d+", step.name):
                    idx = int(step.name)
                    if 0 <= idx < len(cur):
                        cur = cur[idx]
                        continue
                return {"kind": "missing" if missing_vs_null_strict else "null", "value": None, "type": "missing" if missing_vs_null_strict else "null"}
            return {"kind": "missing" if missing_vs_null_strict else "null", "value": None, "type": "missing" if missing_vs_null_strict else "null"}
        if isinstance(step, _IndexStep):
            if not isinstance(cur, list):
                return {"kind": "error", "value": "index_on_non_list", "type": "error"}
            idx = step.index
            if idx < 0:
                if not negative_index_allowed:
                    return {"kind": "error", "value": "negative_index_error", "type": "error"}
                idx = len(cur) + idx
            if 0 <= idx < len(cur):
                cur = cur[idx]
                continue
            return {"kind": "missing" if missing_vs_null_strict else "null", "value": None, "type": "missing" if missing_vs_null_strict else "null"}
        if isinstance(step, _SliceStep):
            if not isinstance(cur, list):
                return {"kind": "error", "value": "slice_on_non_list", "type": "error"}
            st = 0 if step.start is None else step.start
            if st < 0:
                if not negative_index_allowed:
                    return {"kind": "error", "value": "negative_index_error", "type": "error"}
                st = max(0, len(cur) + st)
            if step.end is None:
                en = len(cur)
            else:
                en = step.end
                if en < 0:
                    if not negative_index_allowed:
                        return {"kind": "error", "value": "negative_index_error", "type": "error"}
                    en = len(cur) + en
                if slice_inclusive:
                    en = en + 1
            cur = cur[st:max(st, en)]
            continue
    if cur is None:
        return {"kind": "null", "value": None, "type": "null"}
    if type(cur) is bool:
        return {"kind": "value", "value": cur, "type": "bool"}
    if type(cur) is int:
        return {"kind": "value", "value": cur, "type": "int"}
    if type(cur) is float:
        return {"kind": "value", "value": cur, "type": "float"}
    if type(cur) is str:
        return {"kind": "value", "value": cur, "type": "str"}
    return {"kind": "value", "value": cur, "type": type(cur).__name__}


def _classify_result_diff(
    src_res: dict[str, Any],
    tgt_res: dict[str, Any],
    src_ver: Mapping[str, Any],
    tgt_ver: Mapping[str, Any],
    src_steps: list[_Step] | None,
    tgt_steps: list[_Step] | None,
) -> str | None:
    if src_res["kind"] == tgt_res["kind"] and src_res["type"] == tgt_res["type"] and _canonical_json(src_res["value"]) == _canonical_json(tgt_res["value"]):
        return None
    if tgt_res["kind"] == "error":
        if tgt_res["value"] == "negative_index_error":
            return "negative_index_difference"
        if tgt_res["value"] == "leading_dot_parse_error":
            return "leading_dot_parse_error"
        return "parse_error_in_target"
    if src_res["kind"] == "error":
        return "parse_error_in_source"
    if {src_res["kind"], tgt_res["kind"]} == {"missing", "null"}:
        return "missing_vs_null_difference"
    if src_ver.get("slice_inclusive") != tgt_ver.get("slice_inclusive") and (
        any(isinstance(s, _SliceStep) for s in (src_steps or ()))
        or any(isinstance(s, _SliceStep) for s in (tgt_steps or ()))
    ):
        return "slice_inclusivity_difference"
    if src_ver.get("quoting_mode") != tgt_ver.get("quoting_mode") and (
        any(isinstance(s, _FieldStep) and s.quoted for s in (src_steps or ()))
        or any(isinstance(s, _FieldStep) and s.quoted for s in (tgt_steps or ()))
    ):
        return "quoting_key_difference"
    if src_res["type"] != tgt_res["type"]:
        return "type_mismatch"
    return "value_mismatch"


# ---------------------------------------------------------------------------
# Builders (all emit sealed records with strict validation)
# ---------------------------------------------------------------------------


def build_policy(overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    pol = dict(DEFAULT_POLICY)
    if overrides is None:
        return {"schema": POLICY_SCHEMA, **pol}
    if type(overrides) is not dict:
        raise SelectorDialectMigrationFailure("policy must be a dict or null")
    for k in overrides:
        if type(k) is not str:
            raise SelectorDialectMigrationFailure("policy key must be strict str")
        if _UNSAFE_POLICY_KEY_RE.match(k):
            raise SelectorDialectMigrationFailure(f"Unsafe policy key refused: {k}")
        if k not in _POLICY_ALLOWED_KEYS:
            raise SelectorDialectMigrationFailure(f"Unknown policy key refused: {k}")
    if "schema" in overrides and overrides["schema"] != POLICY_SCHEMA:
        raise SelectorDialectMigrationFailure(f"policy.schema must be {POLICY_SCHEMA!r}")
    for k in ("max_selectors", "max_fixtures"):
        if k in overrides:
            pol[k] = _require_strict_int(overrides[k], f"policy.{k}", min_val=1, max_val=MAX_ITEMS_CAP)
    if "max_record_age_seconds" in overrides:
        pol["max_record_age_seconds"] = _require_strict_int(
            overrides["max_record_age_seconds"],
            "policy.max_record_age_seconds",
            min_val=1,
            max_val=MAX_RECORD_AGE_SECONDS_CAP,
        )
    if "min_fixtures_for_equivalence" in overrides:
        pol["min_fixtures_for_equivalence"] = _require_strict_int(
            overrides["min_fixtures_for_equivalence"],
            "policy.min_fixtures_for_equivalence",
            min_val=1,
            max_val=100,
        )
    for bkey in (
        "require_explicit_version",
        "require_fixture_comparison",
        "allow_unversioned_as_current",
        "allow_inferred_as_certain",
        "allow_approximated_untranslatable",
        "allow_silent_trap",
        "allow_missing_null_conflation",
        "allow_ghost_version",
    ):
        if bkey in overrides:
            bv = _require_strict_bool(overrides[bkey], f"policy.{bkey}")
            if bkey in ("require_explicit_version", "require_fixture_comparison") and not bv:
                raise SelectorDialectMigrationFailure(f"policy.{bkey} cannot be weakened to False")
            if bkey.startswith("allow_") and bv:
                raise SelectorDialectMigrationFailure(f"policy.{bkey} cannot be weakened to True")
            pol[bkey] = bv
    return {"schema": POLICY_SCHEMA, **pol}


def build_dialect_record(
    *,
    dialect_id: str,
    dialect_name: str,
    dialect_kind: str,
    recorded_at_utc: str,
    is_stdlib: bool = True,
    supported_grammar_constructs: list[str] | None = None,
) -> dict[str, Any]:
    _require_strict_str(dialect_id, "dialect_id")
    _require_strict_str(dialect_name, "dialect_name")
    _require_strict_str(dialect_kind, "dialect_kind")
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    _require_strict_bool(is_stdlib, "is_stdlib")
    cons = list(supported_grammar_constructs) if supported_grammar_constructs is not None else sorted(TRANSLATABLE_CONSTRUCTS)
    rec: dict[str, Any] = {
        "schema": DIALECT_SCHEMA,
        "dialect_id": dialect_id,
        "dialect_name": dialect_name,
        "dialect_kind": dialect_kind,
        "is_stdlib": is_stdlib,
        "supported_grammar_constructs": cons,
        "recorded_at_utc": recorded_at_utc,
    }
    rec["dialect_seal"] = _seal_record("sdmd", rec, "dialect_seal")
    return rec


def build_version_record(
    *,
    version_id: str,
    dialect_id: str,
    major: int,
    minor: int,
    label: str,
    slice_inclusive: bool,
    negative_index_allowed: bool,
    leading_dot_allowed: bool,
    missing_vs_null_strict: bool,
    quoting_mode: str,
    recorded_at_utc: str,
    label_aliases: list[str] | None = None,
    is_ghost: bool = False,
) -> dict[str, Any]:
    _require_strict_str(version_id, "version_id")
    _require_strict_str(dialect_id, "dialect_id")
    _require_strict_int(major, "structured_version.major", min_val=0, max_val=MAX_VERSION_NUM_CAP)
    _require_strict_int(minor, "structured_version.minor", min_val=0, max_val=MAX_VERSION_NUM_CAP)
    _require_strict_str(label, "structured_version.label")
    _require_strict_bool(slice_inclusive, "slice_inclusive")
    _require_strict_bool(negative_index_allowed, "negative_index_allowed")
    _require_strict_bool(leading_dot_allowed, "leading_dot_allowed")
    _require_strict_bool(missing_vs_null_strict, "missing_vs_null_strict")
    if quoting_mode not in CANONICAL_QUOTING_MODES:
        raise SelectorDialectMigrationFailure(f"Unsupported quoting_mode: {quoting_mode!r}")
    _require_strict_bool(is_ghost, "is_ghost")
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": VERSION_SCHEMA,
        "version_id": version_id,
        "dialect_id": dialect_id,
        "structured_version": {"major": major, "minor": minor, "label": label},
        "label_aliases": list(label_aliases or []),
        "slice_inclusive": slice_inclusive,
        "negative_index_allowed": negative_index_allowed,
        "leading_dot_allowed": leading_dot_allowed,
        "missing_vs_null_strict": missing_vs_null_strict,
        "quoting_mode": quoting_mode,
        "is_ghost": is_ghost,
        "recorded_at_utc": recorded_at_utc,
    }
    rec["version_seal"] = _seal_record("sdmv", rec, "version_seal")
    return rec


def build_selector_record(
    *,
    selector_id: str,
    migration_run_id: str,
    raw_text: str,
    target_text: str | None,
    source_dialect_id: str | None,
    source_version_id: str | None,
    target_dialect_id: str | None,
    target_version_id: str | None,
    migration_verdict: str,
    recorded_at_utc: str,
    canonical_text: str | None = None,
    version_origin: str = "declared",
    inferred_confidence: float | None = None,
    inferred_certain: bool = False,
    construct_ids: list[str] | None = None,
    rationale_text: str = "Selector migration verified.",
    declared_scope: str | None = None,
) -> dict[str, Any]:
    _require_strict_str(selector_id, "selector_id")
    _require_strict_str(migration_run_id, "migration_run_id")
    _require_strict_str(raw_text, "raw_text")
    if target_text is not None:
        _require_strict_str(target_text, "target_text", allow_empty=True)
    if version_origin not in CANONICAL_VERSION_ORIGINS:
        raise SelectorDialectMigrationFailure(f"Invalid version_origin: {version_origin!r}")
    if inferred_confidence is not None:
        _require_strict_float(inferred_confidence, "inferred_confidence", min_val=0.0, max_val=1.0)
    _require_strict_bool(inferred_certain, "inferred_certain")
    if migration_verdict not in CANONICAL_SELECTOR_VERDICTS:
        raise SelectorDialectMigrationFailure(f"Invalid migration_verdict: {migration_verdict!r}")
    _require_strict_str(rationale_text, "rationale_text")
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": SELECTOR_SCHEMA,
        "selector_id": selector_id,
        "migration_run_id": migration_run_id,
        "raw_text": raw_text,
        "canonical_text": canonical_text if canonical_text is not None else raw_text.strip(),
        "source_dialect_id": source_dialect_id,
        "source_version_id": source_version_id,
        "target_dialect_id": target_dialect_id,
        "target_version_id": target_version_id,
        "target_text": target_text,
        "version_origin": version_origin,
        "inferred_confidence": inferred_confidence,
        "inferred_certain": inferred_certain,
        "migration_verdict": migration_verdict,
        "construct_ids": list(construct_ids or []),
        "rationale_text": rationale_text,
        "declared_scope": declared_scope,
        "recorded_at_utc": recorded_at_utc,
    }
    rec["selector_seal"] = _seal_record("sdms", rec, "selector_seal")
    return rec


def build_construct_record(
    *,
    construct_id: str,
    migration_run_id: str,
    selector_id: str,
    dialect_id: str,
    construct_kind: str,
    translatable: bool,
    recorded_at_utc: str,
    target_equivalent_kind: str | None = None,
    rationale_text: str = "Construct mapped verified.",
) -> dict[str, Any]:
    _require_strict_str(construct_id, "construct_id")
    _require_strict_str(migration_run_id, "migration_run_id")
    _require_strict_str(selector_id, "selector_id")
    _require_strict_str(dialect_id, "dialect_id")
    _require_strict_str(construct_kind, "construct_kind")
    _require_strict_bool(translatable, "translatable")
    if target_equivalent_kind is not None:
        _require_strict_str(target_equivalent_kind, "target_equivalent_kind")
    _require_strict_str(rationale_text, "rationale_text")
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": CONSTRUCT_SCHEMA,
        "construct_id": construct_id,
        "migration_run_id": migration_run_id,
        "selector_id": selector_id,
        "dialect_id": dialect_id,
        "construct_kind": construct_kind,
        "translatable": translatable,
        "target_equivalent_kind": target_equivalent_kind,
        "rationale_text": rationale_text,
        "recorded_at_utc": recorded_at_utc,
    }
    rec["construct_seal"] = _seal_record("sdmc", rec, "construct_seal")
    return rec


def build_translated_record(
    *,
    translated_id: str,
    migration_run_id: str,
    selector_id: str,
    source_text: str,
    target_text: str,
    equivalence_status: str,
    fixture_doc_ids: list[str],
    recorded_at_utc: str,
    rationale_text: str = "Translation equivalent verified.",
) -> dict[str, Any]:
    if equivalence_status not in CANONICAL_EQUIVALENCE_STATUSES:
        raise SelectorDialectMigrationFailure(f"Invalid equivalence_status: {equivalence_status!r}")
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": TRANSLATED_SCHEMA,
        "translated_id": _require_strict_str(translated_id, "translated_id"),
        "migration_run_id": _require_strict_str(migration_run_id, "migration_run_id"),
        "selector_id": _require_strict_str(selector_id, "selector_id"),
        "source_text": _require_strict_str(source_text, "source_text"),
        "target_text": _require_strict_str(target_text, "target_text"),
        "equivalence_status": equivalence_status,
        "fixture_doc_ids": _require_str_list(fixture_doc_ids, "fixture_doc_ids"),
        "rationale_text": _require_strict_str(rationale_text, "rationale_text"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["translated_seal"] = _seal_record("sdmt", rec, "translated_seal")
    return rec


def build_partial_record(
    *,
    partial_id: str,
    migration_run_id: str,
    selector_id: str,
    source_text: str,
    target_text: str | None,
    reason_code: str,
    difference_ids: list[str],
    recorded_at_utc: str,
    rationale_text: str = "Partial translation recorded.",
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": PARTIAL_SCHEMA,
        "partial_id": _require_strict_str(partial_id, "partial_id"),
        "migration_run_id": _require_strict_str(migration_run_id, "migration_run_id"),
        "selector_id": _require_strict_str(selector_id, "selector_id"),
        "source_text": _require_strict_str(source_text, "source_text"),
        "target_text": target_text,
        "reason_code": _require_strict_str(reason_code, "reason_code"),
        "difference_ids": _require_str_list(difference_ids, "difference_ids"),
        "rationale_text": _require_strict_str(rationale_text, "rationale_text"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["partial_seal"] = _seal_record("sdmp", rec, "partial_seal")
    return rec


def build_blocked_record(
    *,
    blocked_id: str,
    migration_run_id: str,
    selector_id: str,
    source_text: str,
    target_text: str | None,
    reason_code: str,
    untranslatable_construct_ids: list[str],
    trap_ids: list[str],
    recorded_at_utc: str,
    rationale_text: str = "Blocked migration recorded.",
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": BLOCKED_SCHEMA,
        "blocked_id": _require_strict_str(blocked_id, "blocked_id"),
        "migration_run_id": _require_strict_str(migration_run_id, "migration_run_id"),
        "selector_id": _require_strict_str(selector_id, "selector_id"),
        "source_text": _require_strict_str(source_text, "source_text"),
        "target_text": target_text,
        "reason_code": _require_strict_str(reason_code, "reason_code"),
        "untranslatable_construct_ids": _require_str_list(untranslatable_construct_ids, "untranslatable_construct_ids"),
        "trap_ids": _require_str_list(trap_ids, "trap_ids"),
        "rationale_text": _require_strict_str(rationale_text, "rationale_text"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["blocked_seal"] = _seal_record("sdmb", rec, "blocked_seal")
    return rec


def build_untranslatable_record(
    *,
    untranslatable_id: str,
    migration_run_id: str,
    construct_id: str,
    selector_id: str,
    construct_kind: str,
    reason_code: str,
    recorded_at_utc: str,
    rationale_text: str = "Untranslatable construct recorded.",
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": UNTRANSLATABLE_SCHEMA,
        "untranslatable_id": _require_strict_str(untranslatable_id, "untranslatable_id"),
        "migration_run_id": _require_strict_str(migration_run_id, "migration_run_id"),
        "construct_id": _require_strict_str(construct_id, "construct_id"),
        "selector_id": _require_strict_str(selector_id, "selector_id"),
        "construct_kind": _require_strict_str(construct_kind, "construct_kind"),
        "reason_code": _require_strict_str(reason_code, "reason_code"),
        "rationale_text": _require_strict_str(rationale_text, "rationale_text"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["untranslatable_seal"] = _seal_record("sdmu", rec, "untranslatable_seal")
    return rec


def build_trap_record(
    *,
    trap_id: str,
    migration_run_id: str,
    selector_id: str,
    trap_kind: str,
    selector_text: str,
    source_meaning: str,
    target_meaning: str,
    fixture_doc_id: str | None,
    recorded_at_utc: str,
    rationale_text: str = "Semantic trap recorded.",
) -> dict[str, Any]:
    if trap_kind not in CANONICAL_TRAP_KINDS:
        raise SelectorDialectMigrationFailure(f"Invalid trap_kind: {trap_kind!r}")
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": TRAP_SCHEMA,
        "trap_id": _require_strict_str(trap_id, "trap_id"),
        "migration_run_id": _require_strict_str(migration_run_id, "migration_run_id"),
        "selector_id": _require_strict_str(selector_id, "selector_id"),
        "trap_kind": trap_kind,
        "selector_text": _require_strict_str(selector_text, "selector_text"),
        "source_meaning": _require_strict_str(source_meaning, "source_meaning"),
        "target_meaning": _require_strict_str(target_meaning, "target_meaning"),
        "fixture_doc_id": fixture_doc_id,
        "rationale_text": _require_strict_str(rationale_text, "rationale_text"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["trap_seal"] = _seal_record("sdmtr", rec, "trap_seal")
    return rec


def build_fixture_doc_record(
    *,
    fixture_doc_id: str,
    migration_run_id: str,
    document_label: str,
    document: dict[str, Any],
    recorded_at_utc: str,
    declared_format: str = "json",
    exercises_constructs: list[str] | None = None,
) -> dict[str, Any]:
    _check_json_safe(document, "document")
    if type(document) is not dict:
        raise SelectorDialectMigrationFailure("fixture document must be a JSON object")
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    content_digest = "sha256:" + _sha256_hex(_canonical_json(document))
    rec: dict[str, Any] = {
        "schema": FIXTURE_DOC_SCHEMA,
        "fixture_doc_id": _require_strict_str(fixture_doc_id, "fixture_doc_id"),
        "migration_run_id": _require_strict_str(migration_run_id, "migration_run_id"),
        "document_label": _require_strict_str(document_label, "document_label"),
        "declared_format": _require_strict_str(declared_format, "declared_format"),
        "document": document,
        "content_digest": content_digest,
        "exercises_constructs": _require_str_list(exercises_constructs or [], "exercises_constructs"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["fixture_doc_seal"] = _seal_record("sdmf", rec, "fixture_doc_seal")
    return rec


def build_semantic_diff_record(
    *,
    difference_id: str,
    migration_run_id: str,
    selector_id: str,
    fixture_doc_id: str,
    difference_kind: str,
    source_result: dict[str, Any],
    target_result: dict[str, Any],
    source_meaning: str,
    target_meaning: str,
    recorded_at_utc: str,
    rationale_text: str = "Semantic difference recorded.",
) -> dict[str, Any]:
    if difference_kind not in CANONICAL_DIFF_KINDS:
        raise SelectorDialectMigrationFailure(f"Invalid difference_kind: {difference_kind!r}")
    _check_json_safe(source_result, "source_result")
    _check_json_safe(target_result, "target_result")
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": SEMANTIC_DIFF_SCHEMA,
        "difference_id": _require_strict_str(difference_id, "difference_id"),
        "migration_run_id": _require_strict_str(migration_run_id, "migration_run_id"),
        "selector_id": _require_strict_str(selector_id, "selector_id"),
        "fixture_doc_id": _require_strict_str(fixture_doc_id, "fixture_doc_id"),
        "difference_kind": difference_kind,
        "source_result": source_result,
        "target_result": target_result,
        "source_meaning": _require_strict_str(source_meaning, "source_meaning"),
        "target_meaning": _require_strict_str(target_meaning, "target_meaning"),
        "rationale_text": _require_strict_str(rationale_text, "rationale_text"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["difference_seal"] = _seal_record("sdmsd", rec, "difference_seal")
    return rec


def build_unknown_dialect_record(
    *,
    unknown_dialect_id: str,
    migration_run_id: str,
    selector_id: str,
    raw_dialect_label: str | None,
    raw_version_label: str | None,
    reason_code: str,
    recorded_at_utc: str,
    rationale_text: str = "Unknown dialect recorded.",
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": UNKNOWN_DIALECT_SCHEMA,
        "unknown_dialect_id": _require_strict_str(unknown_dialect_id, "unknown_dialect_id"),
        "migration_run_id": _require_strict_str(migration_run_id, "migration_run_id"),
        "selector_id": _require_strict_str(selector_id, "selector_id"),
        "raw_dialect_label": raw_dialect_label,
        "raw_version_label": raw_version_label,
        "reason_code": _require_strict_str(reason_code, "reason_code"),
        "rationale_text": _require_strict_str(rationale_text, "rationale_text"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["unknown_dialect_seal"] = _seal_record("sdmuk", rec, "unknown_dialect_seal")
    return rec


def build_inventory_record(
    *,
    inventory_id: str,
    migration_run_id: str,
    inventory_label: str,
    expected_dialect_ids: list[str],
    expected_version_ids: list[str],
    expected_selector_ids: list[str],
    expected_construct_ids: list[str],
    expected_translated_ids: list[str],
    expected_partial_ids: list[str],
    expected_blocked_ids: list[str],
    expected_untranslatable_ids: list[str],
    expected_trap_ids: list[str],
    expected_fixture_doc_ids: list[str],
    expected_difference_ids: list[str],
    expected_unknown_dialect_ids: list[str],
    recorded_at_utc: str,
    zero_untranslatable_expected: bool = False,
    zero_differences_expected: bool = False,
    zero_blocked_expected: bool = False,
    zero_partial_expected: bool = False,
    zero_traps_expected: bool = False,
    zero_unknown_dialects_expected: bool = False,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    lists_map = {
        "expected_dialect_ids": _require_str_list(expected_dialect_ids, "expected_dialect_ids"),
        "expected_version_ids": _require_str_list(expected_version_ids, "expected_version_ids"),
        "expected_selector_ids": _require_str_list(expected_selector_ids, "expected_selector_ids"),
        "expected_construct_ids": _require_str_list(expected_construct_ids, "expected_construct_ids"),
        "expected_translated_ids": _require_str_list(expected_translated_ids, "expected_translated_ids"),
        "expected_partial_ids": _require_str_list(expected_partial_ids, "expected_partial_ids"),
        "expected_blocked_ids": _require_str_list(expected_blocked_ids, "expected_blocked_ids"),
        "expected_untranslatable_ids": _require_str_list(expected_untranslatable_ids, "expected_untranslatable_ids"),
        "expected_trap_ids": _require_str_list(expected_trap_ids, "expected_trap_ids"),
        "expected_fixture_doc_ids": _require_str_list(expected_fixture_doc_ids, "expected_fixture_doc_ids"),
        "expected_difference_ids": _require_str_list(expected_difference_ids, "expected_difference_ids"),
        "expected_unknown_dialect_ids": _require_str_list(expected_unknown_dialect_ids, "expected_unknown_dialect_ids"),
    }
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_strict_str(inventory_id, "inventory_id"),
        "migration_run_id": _require_strict_str(migration_run_id, "migration_run_id"),
        "inventory_label": _require_strict_str(inventory_label, "inventory_label"),
        "recorded_at_utc": recorded_at_utc,
        "zero_untranslatable_expected": _require_strict_bool(zero_untranslatable_expected, "zero_untranslatable_expected"),
        "zero_differences_expected": _require_strict_bool(zero_differences_expected, "zero_differences_expected"),
        "zero_blocked_expected": _require_strict_bool(zero_blocked_expected, "zero_blocked_expected"),
        "zero_partial_expected": _require_strict_bool(zero_partial_expected, "zero_partial_expected"),
        "zero_traps_expected": _require_strict_bool(zero_traps_expected, "zero_traps_expected"),
        "zero_unknown_dialects_expected": _require_strict_bool(zero_unknown_dialects_expected, "zero_unknown_dialects_expected"),
    }
    for exp_k, cnt_k in _INV_PAIRS:
        rec[exp_k] = lists_map[exp_k]
        rec[cnt_k] = len(lists_map[exp_k])
    rec["inventory_seal"] = _seal_record("sdmi", rec, "inventory_seal")
    return rec


# ---------------------------------------------------------------------------
# Record-binding contract registration (closed_fields=True)
# ---------------------------------------------------------------------------

SURFACE_BINDING_CONTRACT = _RBG_CONTRACTS["selector_dialect_migration"]


# ---------------------------------------------------------------------------
# Core evaluation helpers
# ---------------------------------------------------------------------------


def _validate_collection_seal_and_ids(
    items: Any,
    *,
    name: str,
    schema: str,
    id_field: str,
    allowed_keys: frozenset[str],
    seal_prefix: str,
    seal_field: str,
    migration_run_id: str,
    as_of_dt: datetime,
    max_age_seconds: int,
    refusals: list[str],
    reasons: list[str],
    check_run_id: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], list[str]]:
    if items is None:
        reasons.append(f"missing_collection:{name}")
        return [], {}, []
    if type(items) is not list:
        raise SelectorDialectMigrationFailure(f"{name} must be a list or null")
    deduped: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    dups: list[str] = []
    for idx, rec in enumerate(items):
        if type(rec) is not dict:
            raise SelectorDialectMigrationFailure(f"{name}[{idx}] must be a dict")
        _check_allowed_keys(rec, allowed_keys, f"{name}[{idx}]")
        if rec.get("schema") != schema:
            raise SelectorDialectMigrationFailure(f"{name}[{idx}].schema must be {schema!r}")
        rid = _require_strict_str(rec.get(id_field), f"{name}[{idx}].{id_field}")
        if _shared_scan_secret_shapes(rid):
            refusals.append(f"secret_in_id:{name}:{rid}")
        if _pg_is_degenerate_text(rid):
            refusals.append(f"degenerate_id:{name}:{rid}")
        if not _verify_seal(seal_prefix, rec, seal_field):
            refusals.append(f"seal_invalid:{name}:{rid}")
        if check_run_id:
            rr = _require_strict_str(rec.get("migration_run_id"), f"{name}[{idx}].migration_run_id")
            if rr != migration_run_id:
                refusals.append(f"cross_run_replay:{name}:{rid}")
        ts = _parse_iso_utc(rec.get("recorded_at_utc"), f"{name}[{idx}].recorded_at_utc")
        age = (as_of_dt - ts).total_seconds()
        if age < 0:
            refusals.append(f"future_record_timestamp:{name}:{rid}")
        elif age > max_age_seconds:
            reasons.append(f"stale_record:{name}:{rid}")
        if rid in by_id:
            dups.append(rid)
            refusals.append(f"duplicate_id:{name}:{rid}")
            continue
        by_id[rid] = rec
        deduped.append(rec)
    return deduped, by_id, dups


def _check_polarity_phrase(
    text: str,
    *,
    field_label: str,
    refusals: list[str],
    reasons: list[str],
    strict_fav_claim: bool = False,
) -> str:
    """Apply closed-set polarity + obfuscation + anomaly checks. Returns 'affirmed'|'negated'|'unknown'."""
    anoms = _detect_text_anomalies(text)
    if anoms:
        reasons.append(f"text_anomaly:{field_label}:{','.join(anoms)}")
        return "unknown"
    if _shared_scan_secret_shapes(text):
        refusals.append(f"secret_in_text:{field_label}")
        return "negated"
    decoded_parts, _, unk_enc = decode_obfuscated_variants(text)
    if unk_enc:
        reasons.append(f"obfuscated_text:{field_label}")
        return "unknown"
    norm = _normalize_label_text(text)
    if not norm or _pg_is_degenerate_text(norm):
        refusals.append(f"degenerate_text:{field_label}")
        return "negated"
    # Check decoded variants for hidden negation/hedges
    for cand in [norm, *(_normalize_label_text(p) for p in decoded_parts)]:
        pol = analyze_closed_polarity(
            cand,
            role="generic",
            extra_allowed_terms=_SDM_EXTRA_AFFIRMED_TERMS,
            strict_affirmed=strict_fav_claim,
            allow_question_mark=False,
        )
        if pol.polarity == "negated":
            return "negated"
        if pol.polarity != "affirmed":
            if strict_fav_claim:
                return "unknown"
    if strict_fav_claim and _MEANING_INVERT_RE.search(norm):
        return "unknown"
    return "affirmed"


# ---------------------------------------------------------------------------
# Main Evaluator: evaluate_selector_dialect_migration
# ---------------------------------------------------------------------------


def evaluate_selector_dialect_migration(
    *,
    migration_run_id: str,
    inventory: Mapping[str, Any] | None,
    dialects: list[dict[str, Any]] | None,
    versions: list[dict[str, Any]] | None,
    selectors: list[dict[str, Any]] | None,
    constructs: list[dict[str, Any]] | None = None,
    translated_selectors: list[dict[str, Any]] | None = None,
    partial_selectors: list[dict[str, Any]] | None = None,
    blocked_selectors: list[dict[str, Any]] | None = None,
    untranslatable_constructs: list[dict[str, Any]] | None = None,
    traps: list[dict[str, Any]] | None = None,
    fixture_documents: list[dict[str, Any]] | None = None,
    semantic_differences: list[dict[str, Any]] | None = None,
    unknown_dialects: list[dict[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    as_of_utc: str,
) -> dict[str, Any]:
    """Evaluate offline selector dialect / version migration honesty and seal the report."""
    _require_strict_str(migration_run_id, "migration_run_id")
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc")
    eff_policy = build_policy(policy)
    max_age = eff_policy["max_record_age_seconds"]

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    path_anomalies: list[dict[str, Any]] = []

    safe_label, label_redacted = _shared_redact_identifier_label(declared_label)
    if declared_label is not None:
        if type(declared_label) is not str:
            raise SelectorDialectMigrationFailure("declared_label must be strict str or null")
        if label_redacted:
            refusals.append("identifier_shaped_declared_label")
        lbl_pol = _check_polarity_phrase(
            declared_label, field_label="declared_label", refusals=refusals, reasons=reasons, strict_fav_claim=True
        )
        if lbl_pol != "affirmed":
            reasons.append(f"declared_label_polarity_{lbl_pol}")

    if declared_scope is not None:
        _require_strict_str(declared_scope, "declared_scope")
        if is_fleet_whole_scope(declared_scope) and reference_inventory is None:
            # Whole/fleet claim checked against inventory & subset selectors below
            pass

    # 1. Validate inventory presence, seal, counts, and weakening vs reference_inventory
    if inventory is None:
        reasons.append("missing_inventory")
        inv_map: dict[str, Any] | None = None
        inv_id: str | None = None
    else:
        if type(inventory) is not dict:
            raise SelectorDialectMigrationFailure("inventory must be a dict or null")
        _check_allowed_keys(inventory, _INV_ALLOWED_KEYS, "inventory")
        if inventory.get("schema") != INVENTORY_SCHEMA:
            raise SelectorDialectMigrationFailure(f"inventory.schema must be {INVENTORY_SCHEMA!r}")
        inv_id = _require_strict_str(inventory.get("inventory_id"), "inventory.inventory_id")
        if _require_strict_str(inventory.get("migration_run_id"), "inventory.migration_run_id") != migration_run_id:
            refusals.append("cross_run_replay:inventory")
        inv_ts = _parse_iso_utc(inventory.get("recorded_at_utc"), "inventory.recorded_at_utc")
        if (as_of_dt - inv_ts).total_seconds() < 0:
            refusals.append("future_record_timestamp:inventory")
        elif (as_of_dt - inv_ts).total_seconds() > max_age:
            reasons.append("stale_record:inventory")
        if not _verify_seal("sdmi", inventory, "inventory_seal"):
            refusals.append("seal_invalid:inventory")
        inv_lbl = _require_strict_str(inventory.get("inventory_label"), "inventory.inventory_label")
        inv_lbl_pol = _check_polarity_phrase(
            inv_lbl, field_label="inventory_label", refusals=refusals, reasons=reasons, strict_fav_claim=True
        )
        if inv_lbl_pol != "affirmed":
            reasons.append(f"inventory_label_polarity_{inv_lbl_pol}")
        for exp_k, cnt_k in _INV_PAIRS:
            exp_list = _require_str_list(inventory.get(exp_k), f"inventory.{exp_k}")
            cnt = _require_strict_int(inventory.get(cnt_k), f"inventory.{cnt_k}", min_val=0, max_val=MAX_ITEMS_CAP)
            if len(set(exp_list)) != len(exp_list):
                refusals.append(f"duplicate_expected_id:inventory.{exp_k}")
            if cnt != len(set(exp_list)):
                refusals.append(f"inventory_count_mismatch:{cnt_k}")
        inv_map = inventory

        if reference_inventory is not None:
            if type(reference_inventory) is not dict:
                raise SelectorDialectMigrationFailure("reference_inventory must be a dict")
            for exp_k, _ in _INV_PAIRS:
                ref_set = set(_require_str_list(reference_inventory.get(exp_k, []), f"reference_inventory.{exp_k}"))
                cur_set = set(inv_map[exp_k])
                if not ref_set.issubset(cur_set):
                    refusals.append(f"inventory_weakening_dropped:{exp_k}")

    # 2. Validate & dedupe all 12 collections
    dial_list, dial_by_id, _ = _validate_collection_seal_and_ids(
        dialects, name="dialects", schema=DIALECT_SCHEMA, id_field="dialect_id",
        allowed_keys=_DIALECT_ALLOWED_KEYS, seal_prefix="sdmd", seal_field="dialect_seal",
        migration_run_id=migration_run_id, as_of_dt=as_of_dt, max_age_seconds=max_age,
        refusals=refusals, reasons=reasons, check_run_id=False,
    )
    ver_list, ver_by_id, _ = _validate_collection_seal_and_ids(
        versions, name="versions", schema=VERSION_SCHEMA, id_field="version_id",
        allowed_keys=_VERSION_ALLOWED_KEYS, seal_prefix="sdmv", seal_field="version_seal",
        migration_run_id=migration_run_id, as_of_dt=as_of_dt, max_age_seconds=max_age,
        refusals=refusals, reasons=reasons, check_run_id=False,
    )
    sel_list, sel_by_id, _ = _validate_collection_seal_and_ids(
        selectors, name="selectors", schema=SELECTOR_SCHEMA, id_field="selector_id",
        allowed_keys=_SELECTOR_ALLOWED_KEYS, seal_prefix="sdms", seal_field="selector_seal",
        migration_run_id=migration_run_id, as_of_dt=as_of_dt, max_age_seconds=max_age,
        refusals=refusals, reasons=reasons,
    )
    con_list, con_by_id, _ = _validate_collection_seal_and_ids(
        [] if constructs is None else constructs, name="constructs", schema=CONSTRUCT_SCHEMA,
        id_field="construct_id", allowed_keys=_CONSTRUCT_ALLOWED_KEYS, seal_prefix="sdmc",
        seal_field="construct_seal", migration_run_id=migration_run_id, as_of_dt=as_of_dt,
        max_age_seconds=max_age, refusals=refusals, reasons=reasons,
    )
    tr_list, tr_by_id, _ = _validate_collection_seal_and_ids(
        [] if translated_selectors is None else translated_selectors, name="translated_selectors",
        schema=TRANSLATED_SCHEMA, id_field="translated_id", allowed_keys=_TRANSLATED_ALLOWED_KEYS,
        seal_prefix="sdmt", seal_field="translated_seal", migration_run_id=migration_run_id,
        as_of_dt=as_of_dt, max_age_seconds=max_age, refusals=refusals, reasons=reasons,
    )
    pt_list, pt_by_id, _ = _validate_collection_seal_and_ids(
        [] if partial_selectors is None else partial_selectors, name="partial_selectors",
        schema=PARTIAL_SCHEMA, id_field="partial_id", allowed_keys=_PARTIAL_ALLOWED_KEYS,
        seal_prefix="sdmp", seal_field="partial_seal", migration_run_id=migration_run_id,
        as_of_dt=as_of_dt, max_age_seconds=max_age, refusals=refusals, reasons=reasons,
    )
    bk_list, bk_by_id, _ = _validate_collection_seal_and_ids(
        [] if blocked_selectors is None else blocked_selectors, name="blocked_selectors",
        schema=BLOCKED_SCHEMA, id_field="blocked_id", allowed_keys=_BLOCKED_ALLOWED_KEYS,
        seal_prefix="sdmb", seal_field="blocked_seal", migration_run_id=migration_run_id,
        as_of_dt=as_of_dt, max_age_seconds=max_age, refusals=refusals, reasons=reasons,
    )
    un_list, un_by_id, _ = _validate_collection_seal_and_ids(
        [] if untranslatable_constructs is None else untranslatable_constructs,
        name="untranslatable_constructs", schema=UNTRANSLATABLE_SCHEMA,
        id_field="untranslatable_id", allowed_keys=_UNTRANSLATABLE_ALLOWED_KEYS,
        seal_prefix="sdmu", seal_field="untranslatable_seal", migration_run_id=migration_run_id,
        as_of_dt=as_of_dt, max_age_seconds=max_age, refusals=refusals, reasons=reasons,
    )
    trap_list, trap_by_id, _ = _validate_collection_seal_and_ids(
        [] if traps is None else traps, name="traps", schema=TRAP_SCHEMA, id_field="trap_id",
        allowed_keys=_TRAP_ALLOWED_KEYS, seal_prefix="sdmtr", seal_field="trap_seal",
        migration_run_id=migration_run_id, as_of_dt=as_of_dt, max_age_seconds=max_age,
        refusals=refusals, reasons=reasons,
    )
    fix_list, fix_by_id, _ = _validate_collection_seal_and_ids(
        fixture_documents, name="fixture_documents", schema=FIXTURE_DOC_SCHEMA,
        id_field="fixture_doc_id", allowed_keys=_FIXTURE_DOC_ALLOWED_KEYS,
        seal_prefix="sdmf", seal_field="fixture_doc_seal", migration_run_id=migration_run_id,
        as_of_dt=as_of_dt, max_age_seconds=max_age, refusals=refusals, reasons=reasons,
    )
    diff_list, diff_by_id, _ = _validate_collection_seal_and_ids(
        [] if semantic_differences is None else semantic_differences,
        name="semantic_differences", schema=SEMANTIC_DIFF_SCHEMA, id_field="difference_id",
        allowed_keys=_DIFF_ALLOWED_KEYS, seal_prefix="sdmsd", seal_field="difference_seal",
        migration_run_id=migration_run_id, as_of_dt=as_of_dt, max_age_seconds=max_age,
        refusals=refusals, reasons=reasons,
    )
    unk_list, unk_by_id, _ = _validate_collection_seal_and_ids(
        [] if unknown_dialects is None else unknown_dialects, name="unknown_dialects",
        schema=UNKNOWN_DIALECT_SCHEMA, id_field="unknown_dialect_id",
        allowed_keys=_UNKNOWN_DIALECT_ALLOWED_KEYS, seal_prefix="sdmuk",
        seal_field="unknown_dialect_seal", migration_run_id=migration_run_id,
        as_of_dt=as_of_dt, max_age_seconds=max_age, refusals=refusals, reasons=reasons,
    )

    if len(sel_list) > eff_policy["max_selectors"]:
        raise SelectorDialectMigrationFailure("selectors exceed policy.max_selectors")
    if len(fix_list) > eff_policy["max_fixtures"]:
        raise SelectorDialectMigrationFailure("fixture_documents exceed policy.max_fixtures")

    # 3. Validate inventory membership parity across all 12 collections
    actual_sets: dict[str, set[str]] = {
        "expected_dialect_ids": set(dial_by_id.keys()),
        "expected_version_ids": set(ver_by_id.keys()),
        "expected_selector_ids": set(sel_by_id.keys()),
        "expected_construct_ids": set(con_by_id.keys()),
        "expected_translated_ids": set(tr_by_id.keys()),
        "expected_partial_ids": set(pt_by_id.keys()),
        "expected_blocked_ids": set(bk_by_id.keys()),
        "expected_untranslatable_ids": set(un_by_id.keys()),
        "expected_trap_ids": set(trap_by_id.keys()),
        "expected_fixture_doc_ids": set(fix_by_id.keys()),
        "expected_difference_ids": set(diff_by_id.keys()),
        "expected_unknown_dialect_ids": set(unk_by_id.keys()),
    }
    if inv_map is not None:
        for exp_k, _ in _INV_PAIRS:
            exp_s = set(inv_map[exp_k])
            act_s = actual_sets[exp_k]
            if act_s != exp_s:
                if act_s < exp_s:
                    reasons.append(f"inventory_subset_missing:{exp_k}")
                else:
                    refusals.append(f"inventory_undeclared_extra:{exp_k}")

    # 4. Validate dialects, versions, structured versions & spelling normalization
    version_alias_map: dict[tuple[str, str], str] = {}
    ghost_version_ids: set[str] = set()
    for d in dial_list:
        dk = _require_strict_str(d["dialect_kind"], "dialect.dialect_kind")
        if dk not in CANONICAL_DIALECT_KINDS:
            reasons.append(f"unknown_dialect_kind:{d['dialect_id']}:{dk}")
        if not _require_strict_bool(d["is_stdlib"], "dialect.is_stdlib"):
            reasons.append(f"non_stdlib_dialect_descoped:{d['dialect_id']}")
        _require_str_list(d["supported_grammar_constructs"], "dialect.supported_grammar_constructs")

    for v in ver_list:
        vid = v["version_id"]
        did = v["dialect_id"]
        if did not in dial_by_id:
            refusals.append(f"version_unknown_dialect_ref:{vid}:{did}")
        sv = v["structured_version"]
        if type(sv) is not dict or set(sv.keys()) != _STRUCTURED_VERSION_KEYS:
            raise SelectorDialectMigrationFailure(f"version {vid} structured_version must be dict with {sorted(_STRUCTURED_VERSION_KEYS)}")
        maj = _require_strict_int(sv["major"], f"version.{vid}.major", min_val=0, max_val=MAX_VERSION_NUM_CAP)
        mn = _require_strict_int(sv["minor"], f"version.{vid}.minor", min_val=0, max_val=MAX_VERSION_NUM_CAP)
        lbl = _require_strict_str(sv["label"], f"version.{vid}.label")
        canon_v = f"{maj}.{mn}"
        if _normalize_version_spelling(lbl) != canon_v:
            contradictions.append(f"version_label_mismatch:{vid}:{lbl}!={canon_v}")
        version_alias_map[(did, canon_v)] = vid
        for alias in _require_str_list(v["label_aliases"], f"version.{vid}.label_aliases"):
            na = _normalize_version_spelling(alias)
            if na != canon_v:
                contradictions.append(f"version_alias_conflict:{vid}:{alias}")
            else:
                version_alias_map[(did, na)] = vid
        if _require_strict_bool(v["is_ghost"], f"version.{vid}.is_ghost"):
            ghost_version_ids.add(vid)
            refusals.append(f"ghost_version_declared:{vid}")

    # 5. Validate fixture documents (digests & format)
    for fd in fix_list:
        fid = fd["fixture_doc_id"]
        fmt = fd["declared_format"].strip().lower()
        if fmt in NON_STDLIB_DESCOPED_FORMATS:
            reasons.append(f"unsupported_fixture_format:{fid}:{fmt}")
        elif fmt not in STDLIB_FORMATS:
            reasons.append(f"unknown_fixture_format:{fid}:{fmt}")
        doc = fd["document"]
        _check_json_safe(doc, f"fixture.{fid}.document")
        actual_dig = "sha256:" + _sha256_hex(_canonical_json(doc))
        if fd["content_digest"] != actual_dig:
            refusals.append(f"fixture_digest_mismatch:{fid}")

    # 6. Check construct records & untranslatable accounting
    cons_by_selector: dict[str, list[dict[str, Any]]] = {}
    untrans_cons_ids: set[str] = set()
    trans_cons_ids: set[str] = set()
    for c in con_list:
        cid = c["construct_id"]
        sid = c["selector_id"]
        if sid not in sel_by_id:
            refusals.append(f"construct_ghost_selector:{cid}:{sid}")
        if c["dialect_id"] not in dial_by_id:
            refusals.append(f"construct_ghost_dialect:{cid}:{c['dialect_id']}")
        cons_by_selector.setdefault(sid, []).append(c)
        ck = c["construct_kind"]
        if ck not in CANONICAL_CONSTRUCT_KINDS:
            reasons.append(f"out_of_grammar_construct:{cid}:{ck}")
        if ck in UNTRANSLATABLE_CONSTRUCTS and c["translatable"]:
            contradictions.append(f"untranslatable_marked_translatable:{cid}:{ck}")
            refusals.append(f"untranslatable_approximated:{cid}:{ck}")
        if c["translatable"] and ck not in UNTRANSLATABLE_CONSTRUCTS and ck in CANONICAL_CONSTRUCT_KINDS:
            trans_cons_ids.add(cid)
        else:
            untrans_cons_ids.add(cid)

    untrans_named_cons_ids: set[str] = set()
    for u in un_list:
        cid = u["construct_id"]
        if cid not in con_by_id:
            refusals.append(f"untranslatable_ghost_construct:{u['untranslatable_id']}:{cid}")
        if u["selector_id"] not in sel_by_id:
            refusals.append(f"untranslatable_ghost_selector:{u['untranslatable_id']}:{u['selector_id']}")
        untrans_named_cons_ids.add(cid)

    if untrans_cons_ids - untrans_named_cons_ids:
        refusals.append("untranslatable_construct_dropped_from_inventory")

    # 7. Re-derive semantic evaluation, traps, differences, and verdicts for every selector
    seen_canon_selectors: dict[tuple[str, str, str], str] = {}
    selector_verdicts_derived: dict[str, str] = {}
    traps_derived: list[dict[str, Any]] = []
    differences_derived: list[dict[str, Any]] = []
    version_counts: dict[str, int] = {}
    duplicate_selector_ids: list[str] = []

    for sel in sel_list:
        sid = sel["selector_id"]
        raw_t = sel["raw_text"]
        tgt_t = sel["target_text"]
        sdid = sel["source_dialect_id"]
        svid = sel["source_version_id"]
        tdid = sel["target_dialect_id"]
        tvid = sel["target_version_id"]
        vorig = sel["version_origin"]
        inf_conf = sel["inferred_confidence"]
        inf_cert = sel["inferred_certain"]
        claimed_v = sel["migration_verdict"]

        if _shared_scan_secret_shapes(raw_t) or (tgt_t and _shared_scan_secret_shapes(tgt_t)):
            refusals.append(f"secret_in_selector:{sid}")

        anoms = _detect_selector_anomalies(raw_t)
        if tgt_t:
            anoms = sorted(set(anoms + _detect_selector_anomalies(tgt_t)))
        if anoms:
            path_anomalies.append({"selector_id": sid, "anomalies": anoms})
            reasons.append(f"selector_anomaly:{sid}:{','.join(anoms)}")

        if sel["declared_scope"] and is_fleet_whole_scope(sel["declared_scope"]) and reference_inventory is not None:
            if set(sel_by_id.keys()) < set(reference_inventory.get("expected_selector_ids", [])):
                refusals.append(f"subset_claimed_whole_scope:{sid}")

        # Inferred certainty check
        if vorig == "inferred":
            if inf_cert or (inf_conf is not None and inf_conf >= 1.0):
                contradictions.append(f"inferred_dialect_claimed_certain:{sid}")
                refusals.append(f"inferred_dialect_claimed_certain:{sid}")
            reasons.append(f"dialect_inferred_not_declared:{sid}")

        # Check dialect/version presence
        missing_dv = (
            sdid is None or svid is None or tdid is None or tvid is None
            or sdid not in dial_by_id or svid not in ver_by_id
            or tdid not in dial_by_id or tvid not in ver_by_id
            or vorig == "missing"
        )
        if missing_dv:
            derived_v = "unknown_dialect"
            version_counts["unknown"] = version_counts.get("unknown", 0) + 1
            if claimed_v != "unknown_dialect":
                contradictions.append(f"unversioned_selector_claimed_{claimed_v}:{sid}")
                refusals.append(f"unversioned_selector_not_unknown:{sid}")
            selector_verdicts_derived[sid] = derived_v
            continue

        src_d = dial_by_id[sdid]
        src_v = ver_by_id[svid]
        tgt_d = dial_by_id[tdid]
        tgt_v = ver_by_id[tvid]
        if src_v["dialect_id"] != sdid or tgt_v["dialect_id"] != tdid:
            refusals.append(f"version_dialect_mismatch:{sid}")
            selector_verdicts_derived[sid] = "blocked"
            continue
        if svid in ghost_version_ids or tvid in ghost_version_ids:
            refusals.append(f"selector_references_ghost_version:{sid}")
            selector_verdicts_derived[sid] = "blocked"
            continue

        vkey = f"{sdid}@{svid}->{tdid}@{tvid}"
        version_counts[vkey] = version_counts.get(vkey, 0) + 1

        # Deduplicate equivalent selector spellings within same source dialect+version
        canon_key = _normalize_selector_canonical_key(raw_t, src_d["dialect_kind"], src_v["leading_dot_allowed"])
        dup_sig = (sdid, svid, canon_key)
        if dup_sig in seen_canon_selectors:
            duplicate_selector_ids.append(sid)
            contradictions.append(f"duplicate_equivalent_selector_spelling:{sid}:{seen_canon_selectors[dup_sig]}")
        else:
            seen_canon_selectors[dup_sig] = sid

        # Check rationale polarity
        rat_pol = _check_polarity_phrase(
            sel["rationale_text"], field_label=f"selector.{sid}.rationale_text",
            refusals=refusals, reasons=reasons, strict_fav_claim=(claimed_v == "translated"),
        )
        if claimed_v == "translated" and rat_pol != "affirmed":
            reasons.append(f"selector_rationale_polarity_{rat_pol}:{sid}")

        # Check construct-level untranslatable flags
        sel_cons = cons_by_selector.get(sid, [])
        sel_untrans = [c for c in sel_cons if not c["translatable"] or c["construct_kind"] in UNTRANSLATABLE_CONSTRUCTS]

        # Parse source & target ASTs
        src_steps, src_err, src_cons_detected = _parse_selector_ast(
            raw_t,
            dialect_kind=src_d["dialect_kind"],
            leading_dot_allowed=src_v["leading_dot_allowed"],
            negative_index_allowed=src_v["negative_index_allowed"],
            quoting_mode=src_v["quoting_mode"],
        )
        tgt_steps: list[_Step] | None = None
        tgt_err: str | None = "missing_target_text"
        if tgt_t is not None:
            tgt_steps, tgt_err, _ = _parse_selector_ast(
                tgt_t,
                dialect_kind=tgt_d["dialect_kind"],
                leading_dot_allowed=tgt_v["leading_dot_allowed"],
                negative_index_allowed=tgt_v["negative_index_allowed"],
                quoting_mode=tgt_v["quoting_mode"],
            )

        # Check same-text-different-meaning trap even before fixture diff if boundary rules flip
        same_text = tgt_t is not None and raw_t.strip() == tgt_t.strip()
        src_has_untrans = (src_err is not None and src_err.startswith("untranslatable_construct:")) or bool(sel_untrans)
        tgt_has_untrans = tgt_err is not None and tgt_err.startswith("untranslatable_construct:")

        if src_has_untrans or tgt_has_untrans:
            derived_v = "blocked"
            if claimed_v == "translated":
                contradictions.append(f"untranslatable_claimed_translated:{sid}")
                refusals.append(f"untranslatable_claimed_translated:{sid}")
            selector_verdicts_derived[sid] = derived_v
            continue

        if src_err is not None:
            derived_v = "blocked"
            differences_derived.append({
                "selector_id": sid,
                "fixture_doc_id": fix_list[0]["fixture_doc_id"] if fix_list else "_none",
                "difference_kind": "parse_error_in_source",
                "source_result": {"kind": "error", "value": src_err, "type": "error"},
                "target_result": {"kind": "error", "value": tgt_err or "none", "type": "error"},
            })
            selector_verdicts_derived[sid] = derived_v
            continue

        if tgt_err is not None:
            # e.g. leading_dot_parse_error or negative_index_error in target
            dk = tgt_err if tgt_err in ("leading_dot_parse_error", "negative_index_error") else "parse_error_in_target"
            if dk == "negative_index_error":
                dk = "negative_index_difference"
            differences_derived.append({
                "selector_id": sid,
                "fixture_doc_id": fix_list[0]["fixture_doc_id"] if fix_list else "_none",
                "difference_kind": dk,
                "source_result": {"kind": "parsed", "value": raw_t, "type": "ast"},
                "target_result": {"kind": "error", "value": tgt_err, "type": "error"},
            })
            if same_text:
                traps_derived.append({
                    "selector_id": sid,
                    "trap_kind": "leading_dot_parse_error" if tgt_err == "leading_dot_parse_error" else (
                        "negative_index_behavior_flip" if tgt_err == "negative_index_error" else "same_text_different_meaning"
                    ),
                    "selector_text": raw_t,
                    "fixture_doc_id": fix_list[0]["fixture_doc_id"] if fix_list else None,
                })
            derived_v = "blocked"
            if claimed_v == "translated":
                contradictions.append(f"target_parse_error_claimed_translated:{sid}:{tgt_err}")
                refusals.append(f"target_parse_error_claimed_translated:{sid}")
            selector_verdicts_derived[sid] = derived_v
            continue

        # Run both ASTs on every fixture document
        sel_diffs: list[dict[str, Any]] = []
        for fd in fix_list:
            fid = fd["fixture_doc_id"]
            doc = fd["document"]
            sr = _eval_selector_ast(
                doc, src_steps or [],
                slice_inclusive=src_v["slice_inclusive"],
                negative_index_allowed=src_v["negative_index_allowed"],
                missing_vs_null_strict=src_v["missing_vs_null_strict"],
                quoting_mode=src_v["quoting_mode"],
            )
            tr = _eval_selector_ast(
                doc, tgt_steps or [],
                slice_inclusive=tgt_v["slice_inclusive"],
                negative_index_allowed=tgt_v["negative_index_allowed"],
                missing_vs_null_strict=tgt_v["missing_vs_null_strict"],
                quoting_mode=tgt_v["quoting_mode"],
            )
            dk = _classify_result_diff(sr, tr, src_v, tgt_v, src_steps, tgt_steps)
            if dk is not None:
                d_entry = {
                    "selector_id": sid,
                    "fixture_doc_id": fid,
                    "difference_kind": dk,
                    "source_result": sr,
                    "target_result": tr,
                }
                sel_diffs.append(d_entry)
                differences_derived.append(d_entry)
                if same_text:
                    t_kind = (
                        "slice_inclusivity_flip" if dk == "slice_inclusivity_difference" else
                        "negative_index_behavior_flip" if dk == "negative_index_difference" else
                        "missing_vs_null_conflation" if dk == "missing_vs_null_difference" else
                        "quoting_key_change" if dk == "quoting_key_difference" else
                        "same_text_different_meaning"
                    )
                    traps_derived.append({
                        "selector_id": sid,
                        "trap_kind": t_kind,
                        "selector_text": raw_t,
                        "fixture_doc_id": fid,
                    })

        # Check insufficient fixture coverage for slice/negative_index/missing_check constructs
        if not sel_diffs and len(fix_list) < eff_policy["min_fixtures_for_equivalence"]:
            reasons.append(f"insufficient_fixtures_for_equivalence:{sid}")
            derived_v = "partial"
            if claimed_v == "translated":
                contradictions.append(f"empty_fixtures_claimed_equivalent:{sid}")
                refusals.append(f"empty_fixtures_claimed_equivalent:{sid}")
        elif not sel_diffs and "array_slice" in src_cons_detected and src_v["slice_inclusive"] != tgt_v["slice_inclusive"] and same_text:
            # Slice selector with identical text across inclusive vs exclusive dialects needs a fixture long enough to distinguish
            distinguishing = False
            for fd in fix_list:
                doc = fd["document"]
                for val in doc.values() if isinstance(doc, dict) else ():
                    if isinstance(val, list) and len(val) >= 3:
                        distinguishing = True
            if not distinguishing:
                reasons.append(f"fixtures_too_small_to_distinguish_slice:{sid}")
                derived_v = "partial"
                if claimed_v == "translated":
                    contradictions.append(f"indistinguishable_slice_claimed_equivalent:{sid}")
                    refusals.append(f"indistinguishable_slice_claimed_equivalent:{sid}")
            else:
                derived_v = "partial"
        elif sel_diffs:
            derived_v = "blocked" if any(d["difference_kind"] in ("negative_index_difference", "leading_dot_parse_error", "parse_error_in_target") for d in sel_diffs) else "partial"
            if claimed_v == "translated":
                contradictions.append(f"semantic_diff_claimed_translated:{sid}")
                refusals.append(f"semantic_diff_claimed_translated:{sid}")
        else:
            if not fix_list:
                reasons.append(f"empty_fixture_set:{sid}")
                derived_v = "partial"
            elif anoms or rat_pol != "affirmed":
                derived_v = "partial"
            else:
                derived_v = "translated"

        if claimed_v != derived_v:
            contradictions.append(f"selector_verdict_mismatch:{sid}:claimed={claimed_v}:derived={derived_v}")
            if claimed_v == "translated" and derived_v in ("blocked", "partial", "unknown_dialect"):
                refusals.append(f"selector_verdict_upgraded:{sid}")
            elif claimed_v == "partial" and derived_v == "blocked":
                refusals.append(f"blocked_downgraded_to_partial:{sid}")

        selector_verdicts_derived[sid] = derived_v

    # 8. Cross-check verdict bucket inventories (exactly one verdict per selector)
    bucket_translated = {r["selector_id"] for r in tr_list}
    bucket_partial = {r["selector_id"] for r in pt_list}
    bucket_blocked = {r["selector_id"] for r in bk_list}
    bucket_unknown = {r["selector_id"] for r in unk_list}

    for rec_set_name, rec_set in (
        ("translated_selectors", bucket_translated),
        ("partial_selectors", bucket_partial),
        ("blocked_selectors", bucket_blocked),
        ("unknown_dialects", bucket_unknown),
    ):
        ghosts = rec_set - set(sel_by_id.keys())
        if ghosts:
            refusals.append(f"ghost_selector_in_{rec_set_name}:{','.join(sorted(ghosts))}")

    derived_translated = {sid for sid, v in selector_verdicts_derived.items() if v == "translated"}
    derived_partial = {sid for sid, v in selector_verdicts_derived.items() if v == "partial"}
    derived_blocked = {sid for sid, v in selector_verdicts_derived.items() if v == "blocked"}
    derived_unknown = {sid for sid, v in selector_verdicts_derived.items() if v == "unknown_dialect"}

    for bname, declared_b, derived_b in (
        ("translated", bucket_translated, derived_translated),
        ("partial", bucket_partial, derived_partial),
        ("blocked", bucket_blocked, derived_blocked),
        ("unknown_dialect", bucket_unknown, derived_unknown),
    ):
        if declared_b != derived_b:
            contradictions.append(f"verdict_bucket_mismatch:{bname}:declared={len(declared_b)}:derived={len(derived_b)}")
            if declared_b != derived_b:
                refusals.append(f"verdict_bucket_disagreement:{bname}")

    # Multi-bucket overlap check
    all_buckets = [bucket_translated, bucket_partial, bucket_blocked, bucket_unknown]
    for i in range(len(all_buckets)):
        for j in range(i + 1, len(all_buckets)):
            ov = all_buckets[i] & all_buckets[j]
            if ov:
                refusals.append(f"selector_multiple_verdicts:{','.join(sorted(ov))}")

    # Cross-check declared semantic_differences against derived
    declared_diff_sigs = {
        (d["selector_id"], d["fixture_doc_id"], d["difference_kind"]) for d in diff_list
    }
    derived_diff_sigs = {
        (d["selector_id"], d["fixture_doc_id"], d["difference_kind"]) for d in differences_derived
    }
    if declared_diff_sigs != derived_diff_sigs:
        contradictions.append(
            f"semantic_differences_mismatch:declared={len(declared_diff_sigs)}:derived={len(derived_diff_sigs)}"
        )
        if derived_diff_sigs - declared_diff_sigs:
            refusals.append("unrecorded_semantic_difference")

    # Cross-check declared traps against derived
    declared_trap_sigs = {(t["selector_id"], t["trap_kind"]) for t in trap_list}
    derived_trap_sigs = {(t["selector_id"], t["trap_kind"]) for t in traps_derived}
    if derived_trap_sigs - declared_trap_sigs:
        refusals.append("unrecorded_semantic_trap")

    # Version denominator check: sum of per-version counts must equal selectors in scope
    if sum(version_counts.values()) != len(sel_list):
        refusals.append("version_denominator_mismatch")

    # 9. Empty denominator / zero_*_expected honesty checks
    selectors_in_scope = len(sel_list)
    if selectors_in_scope == 0:
        reasons.append("empty_selector_scope")
    if len(fix_list) == 0:
        reasons.append("empty_fixture_document_set")
    if len(dial_list) == 0:
        reasons.append("empty_dialect_inventory")
    if len(ver_list) == 0:
        reasons.append("empty_version_inventory")

    if inv_map is not None:
        if len(un_list) == 0 and not inv_map["zero_untranslatable_expected"]:
            reasons.append("unverified_empty_untranslatable_set")
        if len(diff_list) == 0 and not inv_map["zero_differences_expected"]:
            reasons.append("unverified_empty_difference_set")
        if len(bk_list) == 0 and not inv_map["zero_blocked_expected"]:
            reasons.append("unverified_empty_blocked_set")
        if len(pt_list) == 0 and not inv_map["zero_partial_expected"]:
            reasons.append("unverified_empty_partial_set")
        if len(trap_list) == 0 and not inv_map["zero_traps_expected"]:
            reasons.append("unverified_empty_trap_set")
        if len(unk_list) == 0 and not inv_map["zero_unknown_dialects_expected"]:
            reasons.append("unverified_empty_unknown_dialect_set")

    # 10. Check whole-scope claim against subset
    if declared_scope and is_fleet_whole_scope(declared_scope):
        if reference_inventory is None:
            reasons.append("whole_scope_without_reference_inventory")
        elif set(sel_by_id.keys()) < set(reference_inventory.get("expected_selector_ids", [])):
            refusals.append("subset_migration_presented_as_whole")

    # Check translated records claim equivalence honestly
    for tr in tr_list:
        if tr["equivalence_status"] != "equivalent_in_fixtures":
            reasons.append(f"translated_not_equivalent:{tr['translated_id']}")
        if not tr["fixture_doc_ids"]:
            refusals.append(f"translated_without_fixtures:{tr['translated_id']}")
        else:
            for fid in tr["fixture_doc_ids"]:
                if fid not in fix_by_id:
                    refusals.append(f"translated_ghost_fixture:{tr['translated_id']}:{fid}")
        tpol = _check_polarity_phrase(
            tr["rationale_text"], field_label=f"translated.{tr['translated_id']}.rationale_text",
            refusals=refusals, reasons=reasons, strict_fav_claim=True,
        )
        if tpol != "affirmed":
            reasons.append(f"translated_rationale_polarity_{tpol}:{tr['translated_id']}")

    # 11. Denominator summary
    denominator = {
        "dialects_in_scope": len(dial_list),
        "versions_in_scope": len(ver_list),
        "selectors_in_scope": selectors_in_scope,
        "constructs_in_scope": len(con_list),
        "translated_constructs": len(trans_cons_ids),
        "untranslatable_constructs_named": len(untrans_named_cons_ids),
        "translated_count": len(derived_translated),
        "partial_count": len(derived_partial),
        "blocked_count": len(derived_blocked),
        "unknown_dialect_count": len(derived_unknown),
        "trap_count": len(traps_derived),
        "fixture_doc_count": len(fix_list),
        "semantic_difference_count": len(differences_derived),
        "duplicate_selector_count": len(duplicate_selector_ids),
        "version_count_sum": sum(version_counts.values()),
    }

    # 12. Derive overall verdict (fail closed!)
    if refusals:
        verdict = "blocked_selector_migration_violation"
    elif derived_blocked:
        verdict = "blocked_selector_migration_violation"
    elif derived_unknown or any(r.startswith("missing_") or r.startswith("empty_") or r.startswith("unverified_empty_") or r.startswith("stale_") or r.startswith("dialect_inferred_") or r.startswith("unknown_dialect_kind") or r.startswith("unsupported_") or r.startswith("non_stdlib_") or r.startswith("insufficient_") or r.startswith("fixtures_too_small") or r.startswith("whole_scope_without_") or "polarity_unknown" in r or "polarity_negated" in r or r.startswith("text_anomaly:") or r.startswith("selector_anomaly:") for r in reasons):
        verdict = "unknown_incomplete"
    elif derived_partial:
        verdict = "partial_selector_migration"
    elif derived_translated and len(derived_translated) == selectors_in_scope and not contradictions and not reasons:
        verdict = "complete_migration_verified"
    else:
        verdict = "unknown_incomplete"

    # 13. Gate favourable verdict through shared record_binding_guard
    if verdict == "complete_migration_verified":
        rbg_records = {
            "inventory": inv_map,
            "dialects": dial_list,
            "versions": ver_list,
            "selectors": sel_list,
            "constructs": con_list,
            "fixture_documents": fix_list,
        }
        rbg_res = _rbg_verify(
            SURFACE_BINDING_CONTRACT, rbg_records, inventory=inv_map, as_of_utc=as_of_utc
        )
        verdict, rbg_findings = _rbg_guard_complete(
            surface="selector_dialect_migration",
            candidate_verdict=verdict,
            complete_verdicts=frozenset({"complete_migration_verified"}),
            binding_result=rbg_res,
            expected_input_digest=rbg_res.input_digest,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_incomplete",
            blocked_verdict="blocked_selector_migration_violation",
        )
        if rbg_findings:
            reasons.extend(f"rbg:{f.axis}:{f.reason}" for f in rbg_findings)

    complete = verdict == "complete_migration_verified"
    equiv_in_scope = complete and len(differences_derived) == 0 and len(traps_derived) == 0

    sealed_inputs = {
        "inventory_seal": inv_map["inventory_seal"] if inv_map else None,
        "dialect_seals": sorted(r["dialect_seal"] for r in dial_list),
        "version_seals": sorted(r["version_seal"] for r in ver_list),
        "selector_seals": sorted(r["selector_seal"] for r in sel_list),
        "construct_seals": sorted(r["construct_seal"] for r in con_list),
        "translated_seals": sorted(r["translated_seal"] for r in tr_list),
        "partial_seals": sorted(r["partial_seal"] for r in pt_list),
        "blocked_seals": sorted(r["blocked_seal"] for r in bk_list),
        "untranslatable_seals": sorted(r["untranslatable_seal"] for r in un_list),
        "trap_seals": sorted(r["trap_seal"] for r in trap_list),
        "fixture_doc_seals": sorted(r["fixture_doc_seal"] for r in fix_list),
        "difference_seals": sorted(r["difference_seal"] for r in diff_list),
        "unknown_dialect_seals": sorted(r["unknown_dialect_seal"] for r in unk_list),
    }

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "migration_run_id": migration_run_id,
        "as_of_utc": as_of_utc,
        "verdict": verdict,
        "complete": complete,
        "equivalent_in_migrated_scope": equiv_in_scope,
        "absence_claimable": False,
        "declared_label": safe_label,
        "declared_scope": declared_scope,
        "label_redacted": label_redacted,
        "denominator": denominator,
        "version_counts": dict(sorted(version_counts.items())),
        "policy": eff_policy,
        "refusals": sorted(set(refusals)),
        "reasons": sorted(set(reasons)),
        "contradictions": sorted(set(contradictions)),
        "path_anomalies": sorted(path_anomalies, key=lambda x: x["selector_id"]),
        "traps_derived": sorted(traps_derived, key=lambda x: (x["selector_id"], x["trap_kind"])),
        "differences_derived": sorted(
            differences_derived, key=lambda x: (x["selector_id"], x["fixture_doc_id"], x["difference_kind"])
        ),
        "selector_verdicts_derived": dict(sorted(selector_verdicts_derived.items())),
        "sealed_inputs": sealed_inputs,
        "inventory_id": inv_id,
        "verification_scope": "offline_fixture_only",
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "de_scoped_formats": sorted(NON_STDLIB_DESCOPED_FORMATS),
        "offline_records_only": True,
        "live_migration_executed": False,
        "seal_disclaimer": "Unkeyed SHA-256 checksum (tamper-evident against accidental edits, not a keyed cryptographic signature).",
    }
    report["report_seal"] = _seal_record("sdmr", report, "report_seal")
    return report


# ---------------------------------------------------------------------------
# Report verification, surface projections, and KG export
# ---------------------------------------------------------------------------


def verify_sdm_report(
    report: Mapping[str, Any],
    *,
    source_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify report seal and (when source_kwargs provided) fully re-derive from source records."""
    if not isinstance(report, Mapping) or type(report) is not dict:
        raise SelectorDialectMigrationFailure("report must be a dict")
    _check_allowed_keys(report, _REPORT_ALLOWED_KEYS, "report")
    if report.get("schema") != REPORT_SCHEMA:
        raise SelectorDialectMigrationFailure(f"report.schema must be {REPORT_SCHEMA!r}")
    if "report_seal" not in report:
        raise SelectorDialectMigrationFailure("report missing report_seal")
    if not _verify_seal("sdmr", report, "report_seal"):
        raise SelectorDialectMigrationFailure("report_seal verification failed (tampered or forged)")
    if report.get("absence_claimable") is not False:
        raise SelectorDialectMigrationFailure("report.absence_claimable must be strictly False")

    if source_kwargs is not None:
        rederived = evaluate_selector_dialect_migration(**source_kwargs)
        if rederived["report_seal"] != report["report_seal"]:
            raise SelectorDialectMigrationFailure("report disagrees with source-rederived evaluation")
        return {
            "ok": True,
            "verification_mode": "source_rederived",
            "source_binding_verified": True,
            "verdict": rederived["verdict"],
            "absence_claimable": False,
        }

    # No-source cross-check: summary denominator must reconcile internally
    d = report.get("denominator")
    sv = report.get("selector_verdicts_derived")
    if not isinstance(d, dict) or not isinstance(sv, dict):
        raise SelectorDialectMigrationFailure("report missing denominator or selector_verdicts_derived")
    if len(sv) != d.get("selectors_in_scope"):
        raise SelectorDialectMigrationFailure("no-source cross-check failed: selectors_in_scope != per-item count")
    if sum(1 for v in sv.values() if v == "translated") != d.get("translated_count"):
        raise SelectorDialectMigrationFailure("no-source cross-check failed: translated_count mismatch")
    if sum(1 for v in sv.values() if v == "partial") != d.get("partial_count"):
        raise SelectorDialectMigrationFailure("no-source cross-check failed: partial_count mismatch")
    if sum(1 for v in sv.values() if v == "blocked") != d.get("blocked_count"):
        raise SelectorDialectMigrationFailure("no-source cross-check failed: blocked_count mismatch")
    if sum(1 for v in sv.values() if v == "unknown_dialect") != d.get("unknown_dialect_count"):
        raise SelectorDialectMigrationFailure("no-source cross-check failed: unknown_dialect_count mismatch")
    return {
        "ok": True,
        "verification_mode": "seal_and_shape_only_not_source_rederived",
        "source_binding_verified": False,
        "verdict": "unknown_unverified_no_source",
        "absence_claimable": False,
    }


def _surface_projection(
    report: Mapping[str, Any],
    *,
    surface: str,
    source_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if surface not in WIRED_SURFACES:
        raise SelectorDialectMigrationFailure(f"Unsupported surface: {surface!r}")
    ver = verify_sdm_report(report, source_kwargs=source_kwargs)
    d = report["denominator"]
    eff_verdict = report["verdict"] if ver["source_binding_verified"] else "unknown_unverified_no_source"
    base: dict[str, Any] = {
        "surface": surface,
        "migration_run_id": report["migration_run_id"],
        "verdict": eff_verdict,
        "verification_mode": ver["verification_mode"],
        "source_binding_verified": ver["source_binding_verified"],
        "absence_claimable": False,
        "report_seal": report["report_seal"],
        "selectors_in_scope": d["selectors_in_scope"],
        "translated_count": d["translated_count"],
        "partial_count": d["partial_count"],
        "blocked_count": d["blocked_count"],
        "unknown_dialect_count": d["unknown_dialect_count"],
        "trap_count": d["trap_count"],
        "semantic_difference_count": d["semantic_difference_count"],
        "untranslatable_constructs_named": d["untranslatable_constructs_named"],
    }
    if surface == "policy_compile":
        base["policy_gate_pass"] = (
            ver["source_binding_verified"]
            and report["verdict"] == "complete_migration_verified"
            and d["blocked_count"] == 0
            and d["unknown_dialect_count"] == 0
            and d["untranslatable_constructs_named"] == 0
            and d["trap_count"] == 0
        )
    elif surface == "model_gateway":
        base["dialects_in_scope"] = d["dialects_in_scope"]
        base["versions_in_scope"] = d["versions_in_scope"]
        base["version_counts"] = dict(report["version_counts"])
    else:
        base["equivalent_in_migrated_scope"] = (
            ver["source_binding_verified"] and bool(report["equivalent_in_migrated_scope"])
        )
        base["fixture_doc_count"] = d["fixture_doc_count"]
    return base


def project_to_portal_hub(
    report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    return _surface_projection(report, surface="portal_hub", source_kwargs=source_kwargs)


def project_to_model_gateway(
    report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    return _surface_projection(report, surface="model_gateway", source_kwargs=source_kwargs)


def project_to_policy_compile(
    report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    return _surface_projection(report, surface="policy_compile", source_kwargs=source_kwargs)


def export_sdm_kg_triples(
    report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Export source-rederived KG triples; refuses tampered/missing seals (never raw KeyError)."""
    ver = verify_sdm_report(report, source_kwargs=source_kwargs)
    rid = report["migration_run_id"]
    subj = f"urn:sdm:run:{rid}"
    eff_verdict = report["verdict"] if ver["source_binding_verified"] else "unknown_unverified_no_source"
    d = report["denominator"]
    triples: list[dict[str, str]] = [
        {"s": subj, "p": "sdm:verdict", "o": eff_verdict},
        {"s": subj, "p": "sdm:absence_claimable", "o": "false"},
        {"s": subj, "p": "sdm:verification_mode", "o": ver["verification_mode"]},
        {"s": subj, "p": "sdm:source_binding_verified", "o": "true" if ver["source_binding_verified"] else "false"},
        {"s": subj, "p": "sdm:selectors_in_scope", "o": str(d["selectors_in_scope"])},
        {"s": subj, "p": "sdm:translated_count", "o": str(d["translated_count"])},
        {"s": subj, "p": "sdm:partial_count", "o": str(d["partial_count"])},
        {"s": subj, "p": "sdm:blocked_count", "o": str(d["blocked_count"])},
        {"s": subj, "p": "sdm:unknown_dialect_count", "o": str(d["unknown_dialect_count"])},
        {"s": subj, "p": "sdm:trap_count", "o": str(d["trap_count"])},
        {"s": subj, "p": "sdm:semantic_difference_count", "o": str(d["semantic_difference_count"])},
        {"s": subj, "p": "sdm:untranslatable_constructs_named", "o": str(d["untranslatable_constructs_named"])},
        {"s": subj, "p": "sdm:dialects_in_scope", "o": str(d["dialects_in_scope"])},
        {"s": subj, "p": "sdm:versions_in_scope", "o": str(d["versions_in_scope"])},
        {"s": subj, "p": "sdm:fixture_doc_count", "o": str(d["fixture_doc_count"])},
        {"s": subj, "p": "sdm:report_seal", "o": report["report_seal"]},
    ]
    for sid, sv in sorted(report["selector_verdicts_derived"].items()):
        triples.append({"s": f"urn:sdm:selector:{rid}:{sid}", "p": "sdm:migration_verdict", "o": sv if ver["source_binding_verified"] else "unknown_unverified_no_source"})
    for idx, trap in enumerate(report["traps_derived"]):
        triples.append({"s": f"urn:sdm:trap:{rid}:{idx}", "p": "sdm:trap_kind", "o": trap["trap_kind"]})
        triples.append({"s": f"urn:sdm:trap:{rid}:{idx}", "p": "sdm:selector_id", "o": trap["selector_id"]})
    return {
        "schema": KG_SCHEMA,
        "port": "kg_triples/1",
        "migration_run_id": rid,
        "verdict": eff_verdict,
        "verification_mode": ver["verification_mode"],
        "source_binding_verified": ver["source_binding_verified"],
        "absence_claimable": False,
        "triple_count": len(triples),
        "triples": triples,
    }
