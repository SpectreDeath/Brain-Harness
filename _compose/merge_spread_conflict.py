"""Dasel #7: Merge / spread conflict provenance (no silent overwrite).

Pure-stdlib offline evaluator that enforces explicit source digests, formats,
declared precedence, spread order, exact conflict/duplicate accounting, full
key-level provenance (winning source+path and every losing source), weakening
detection (allowlist widened, floor lowered, ceiling raised, deny dropped, bound
nulled/unbounded, nested or variable-bound weakening), secret-redacted variable
bindings, and 12 reconciled inventories.

Zero Go binaries, zero third-party parsers, zero ``eval``/``exec``. YAML, HCL,
and KDL have no stdlib parser and stay de-scoped as ``unknown_unsupported_format``
(never regex-parsed). Live merge/config surfaces stay offline/fixture-only.
``absence_claimable: False`` on every record, verdict, projection, and KG triple.
"""

from __future__ import annotations

from collections.abc import Mapping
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

POLICY_SCHEMA = "compose_core.msc_policy/1"
INVENTORY_SCHEMA = "compose_core.msc_inventory/1"
SOURCE_SCHEMA = "compose_core.msc_source/1"
BOUND_VAR_SCHEMA = "compose_core.msc_bound_var/1"
INPUT_KEY_SCHEMA = "compose_core.msc_input_key/1"
OUTPUT_KEY_SCHEMA = "compose_core.msc_output_key/1"
CONFLICT_SCHEMA = "compose_core.msc_conflict/1"
IDENTICAL_DUP_SCHEMA = "compose_core.msc_identical_dup/1"
OVERWRITTEN_KEY_SCHEMA = "compose_core.msc_overwritten_key/1"
DROPPED_KEY_SCHEMA = "compose_core.msc_dropped_key/1"
WEAKENING_SCHEMA = "compose_core.msc_weakening/1"
PROVENANCE_SCHEMA = "compose_core.msc_provenance/1"
PRECEDENCE_LEVEL_SCHEMA = "compose_core.msc_precedence_level/1"
UNKNOWN_SOURCE_SCHEMA = "compose_core.msc_unknown_source/1"
REPORT_SCHEMA = "compose_core.msc_report/1"
KG_SCHEMA = "compose_core.msc_kg_triples/1"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "dasel_go_binary",
    "yaml_hcl_kdl_parsers",
    "live_config_merge_runtime",
)

CANONICAL_SOURCE_KINDS: frozenset[str] = frozenset(
    {"defaults", "policy", "regime", "recipe_fragment", "hub_source", "var_file", "inline_override"}
)
CANONICAL_BINDING_FORMS: frozenset[str] = frozenset(
    {"var_file", "var_inline", "env_declared", "config_fragment"}
)
CANONICAL_RESOLUTION_RULES: frozenset[str] = frozenset(
    {"highest_precedence_wins", "block_on_conflict", "declared_policy_floor"}
)
CANONICAL_BOUND_KINDS: frozenset[str] = frozenset(
    {"none", "allowlist", "denylist", "floor_min", "ceiling_max", "strict_bool_true", "strict_bool_false"}
)
CANONICAL_WEAKENING_KINDS: frozenset[str] = frozenset(
    {
        "allowlist_widened",
        "deny_entry_dropped",
        "floor_lowered",
        "ceiling_raised",
        "bound_replaced_with_null_or_unbounded",
        "strict_bool_weakened",
        "nested_weakening",
        "variable_bound_weakening",
    }
)
UNBOUNDED_SENTINELS: frozenset[str] = frozenset({"*", "any", "all", "unlimited", "unbounded", "none"})
REDACTED_SECRET_PLACEHOLDER = "[REDACTED_SECRET]"

_SECRET_KEY_NAME_RE = re.compile(
    r"(?:password|passwd|secret|token|api[_\-]?key|access[_\-]?key|private[_\-]?key|credential|auth[_\-]?header|bearer)",
    re.IGNORECASE,
)

MAX_SOURCES_CAP = 1_000
MAX_KEYS_CAP = 100_000
MAX_PRECEDENCE_CAP = 1_000_000
MAX_RECORD_AGE_SECONDS_CAP = 86400 * 365 * 5

DEFAULT_POLICY: dict[str, Any] = {
    "max_sources": 64,
    "max_keys": 5_000,
    "resolution_rule": "highest_precedence_wins",
    "require_explicit_precedence": True,
    "require_explicit_spread_order": True,
    "allow_silent_overwrite": False,
    "allow_unresolved_tie": False,
    "allow_weakening": False,
    "allow_secret_projection": False,
    "allow_duplicate_in_source": False,
    "allow_ghost_provenance": False,
    "max_record_age_seconds": 86400 * 30,
}

_POLICY_ALLOWED_KEYS: frozenset[str] = frozenset({"schema", *DEFAULT_POLICY.keys()})
_UNSAFE_POLICY_KEY_RE = re.compile(
    r"^(?:skip|trust|ignore|disable|bypass|allow_unsafe|force|override)", re.IGNORECASE
)
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})$")
_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_ZERO_WIDTH_CHARS: frozenset[str] = frozenset({"\u200b", "\u200c", "\u200d", "\ufeff", "\u00a0", "\u202f", "\u2060"})

_FAV_CLAIM_RE = re.compile(
    r"\b(?:complete|clean|conflict[_\s\-]*free|no[_\s\-]*conflict|no[_\s\-]*overwrite|zero[_\s\-]*conflict|zero[_\s\-]*overwrite|verified|all[_\s\-]*merged|affirmed|safe|unrestricted)\b",
    re.IGNORECASE,
)

_MSC_EXTRA_AFFIRMED_TERMS: tuple[str, ...] = (
    "merge", "merged", "spread", "source", "sources", "bound", "variable", "variables",
    "binding", "bindings", "input", "output", "key", "keys", "conflict", "conflicts",
    "conflicting", "contested", "identical", "duplicate", "duplicates", "overwritten",
    "overwrite", "dropped", "weakening", "weakened", "provenance", "entry", "entries",
    "precedence", "level", "levels", "resolution", "rule", "resolved", "complete",
    "verified", "clean", "checked", "exact", "scope", "declared", "recorded", "winner",
    "loser", "losing", "winning", "order", "explicit", "explicitly", "policy", "floor",
    "allowlist", "denylist", "reconciled", "zero", "unknown", "partial", "audit",
    "audited", "digest", "format", "uncontested", "value", "values", "path", "paths",
    "no", "none", "free", "without", "silent", "redacted", "held", "secret",
)

_INV_PAIRS: tuple[tuple[str, str], ...] = (
    ("expected_source_ids", "declared_source_count"),
    ("expected_bound_variable_ids", "declared_bound_variable_count"),
    ("expected_input_key_ids", "declared_input_key_count"),
    ("expected_output_key_ids", "declared_output_key_count"),
    ("expected_conflict_ids", "declared_conflict_count"),
    ("expected_identical_duplicate_ids", "declared_identical_duplicate_count"),
    ("expected_overwritten_key_ids", "declared_overwritten_key_count"),
    ("expected_dropped_key_ids", "declared_dropped_key_count"),
    ("expected_weakening_ids", "declared_weakening_count"),
    ("expected_provenance_entry_ids", "declared_provenance_entry_count"),
    ("expected_precedence_level_ids", "declared_precedence_level_count"),
    ("expected_unknown_source_ids", "declared_unknown_source_count"),
)

_INV_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "inventory_id", "merge_run_id", "inventory_label", "recorded_at_utc",
        "declared_resolution_rule", "declared_precedence_digest",
        "zero_conflicts_expected", "zero_overwrites_expected", "zero_weakenings_expected",
        "zero_dropped_expected", "zero_unknown_sources_expected",
        "inventory_seal",
        *(k for pair in _INV_PAIRS for k in pair),
    }
)
_SOURCE_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "source_id", "merge_run_id", "label", "source_kind",
        "declared_format", "content_digest", "precedence", "spread_order",
        "is_subset_scope", "duplicate_keys_detected", "bound_key_specs",
        "raw_json_text", "entries", "rationale_text", "claimed_label",
        "recorded_at_utc", "source_seal",
    }
)
_BOUND_VAR_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "var_id", "merge_run_id", "var_name", "target_key_path",
        "source_id", "source_digest", "declared_format", "binding_form",
        "value", "bound_kind", "is_stale", "is_missing", "is_secret",
        "claimed_label", "recorded_at_utc", "var_seal",
    }
)
_INPUT_KEY_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "input_key_id", "merge_run_id", "source_id", "raw_path",
        "canonical_path", "value", "value_digest", "bound_kind",
        "occurrence_index", "is_nested_spread", "recorded_at_utc", "input_key_seal",
    }
)
_OUTPUT_KEY_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "output_key_id", "merge_run_id", "canonical_path",
        "winning_source_id", "winning_path", "value", "value_digest",
        "bound_kind", "claimed_label", "recorded_at_utc", "output_key_seal",
    }
)
_CONFLICT_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "conflict_id", "merge_run_id", "canonical_path",
        "winning_source_id", "winning_value_digest", "losing_sources",
        "resolution_rule", "is_tie", "relabelled_identical",
        "recorded_at_utc", "conflict_seal",
    }
)
_IDENT_DUP_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "identical_dup_id", "merge_run_id", "canonical_path",
        "source_ids", "value_digest", "recorded_at_utc", "identical_dup_seal",
    }
)
_OVERWRITTEN_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "overwritten_id", "merge_run_id", "canonical_path",
        "losing_source_id", "losing_path", "winning_source_id",
        "reason_code", "recorded_at_utc", "overwritten_seal",
    }
)
_DROPPED_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "dropped_id", "merge_run_id", "canonical_path",
        "source_id", "reason_code", "relabelled_merged",
        "recorded_at_utc", "dropped_seal",
    }
)
_WEAKENING_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "weakening_id", "merge_run_id", "canonical_path",
        "weakening_kind", "baseline_source_id", "override_source_id",
        "detail", "recorded_at_utc", "weakening_seal",
    }
)
_PROVENANCE_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "provenance_id", "merge_run_id", "canonical_path",
        "winning_source_id", "winning_path", "losing_source_ids",
        "is_ghost", "recorded_at_utc", "provenance_seal",
    }
)
_PREC_LEVEL_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "precedence_level_id", "merge_run_id", "source_id",
        "precedence", "spread_order", "resolution_rule",
        "recorded_at_utc", "precedence_level_seal",
    }
)
_UNK_SOURCE_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "unknown_source_id", "merge_run_id", "source_id",
        "reason_code", "recorded_at_utc", "unknown_source_seal",
    }
)

_COMPLETE_VERDICTS: frozenset[str] = frozenset(
    {"merge_complete_verified", "merge_complete_with_conflicts_resolved"}
)


class MergeSpreadConflictFailure(ValueError):
    """Raised on malformed input, policy floor breach, seal forgery, or invalid KG export."""


# ---------------------------------------------------------------------------
# Canonical JSON, digests, seals, strict validators
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_prefixed(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _value_digest(val: Any) -> str:
    return _sha256_prefixed(_canonical_json(val))


def _seal(prefix: str, body: Mapping[str, Any], exclude_key: str) -> str:
    clean = {k: v for k, v in body.items() if k != exclude_key}
    return f"{prefix}:{hashlib.sha256(_canonical_json(clean).encode('utf-8')).hexdigest()}"


def compute_inventory_seal(rec: Mapping[str, Any]) -> str:
    return _seal("msci", rec, "inventory_seal")


def compute_source_seal(rec: Mapping[str, Any]) -> str:
    return _seal("mscs", rec, "source_seal")


def compute_bound_var_seal(rec: Mapping[str, Any]) -> str:
    return _seal("mscv", rec, "var_seal")


def compute_input_key_seal(rec: Mapping[str, Any]) -> str:
    return _seal("msik", rec, "input_key_seal")


def compute_output_key_seal(rec: Mapping[str, Any]) -> str:
    return _seal("msok", rec, "output_key_seal")


def compute_conflict_seal(rec: Mapping[str, Any]) -> str:
    return _seal("mscc", rec, "conflict_seal")


def compute_identical_dup_seal(rec: Mapping[str, Any]) -> str:
    return _seal("msid", rec, "identical_dup_seal")


def compute_overwritten_key_seal(rec: Mapping[str, Any]) -> str:
    return _seal("msow", rec, "overwritten_seal")


def compute_dropped_key_seal(rec: Mapping[str, Any]) -> str:
    return _seal("msdr", rec, "dropped_seal")


def compute_weakening_seal(rec: Mapping[str, Any]) -> str:
    return _seal("mswk", rec, "weakening_seal")


def compute_provenance_seal(rec: Mapping[str, Any]) -> str:
    return _seal("mspr", rec, "provenance_seal")


def compute_precedence_level_seal(rec: Mapping[str, Any]) -> str:
    return _seal("mspl", rec, "precedence_level_seal")


def compute_unknown_source_seal(rec: Mapping[str, Any]) -> str:
    return _seal("msus", rec, "unknown_source_seal")


def compute_report_seal(report: Mapping[str, Any]) -> str:
    return _seal("mscr", report, "report_seal")


def compute_precedence_digest(prec_map: Mapping[str, int]) -> str:
    return _sha256_prefixed(_canonical_json({k: prec_map[k] for k in sorted(prec_map)}))


def _require_mapping(val: Any, ctx: str) -> Mapping[str, Any]:
    if not isinstance(val, Mapping):
        raise MergeSpreadConflictFailure(f"{ctx} must be a mapping")
    return val


def _require_str(val: Any, ctx: str, *, max_len: int = 512, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise MergeSpreadConflictFailure(f"{ctx} must be a strict str (got {type(val).__name__})")
    if not allow_empty and not val.strip():
        raise MergeSpreadConflictFailure(f"{ctx} must be non-empty")
    if len(val) > max_len:
        raise MergeSpreadConflictFailure(f"{ctx} exceeds max_len={max_len}")
    return val


def _require_opt_str(val: Any, ctx: str, *, max_len: int = 512, allow_empty: bool = True) -> str | None:
    if val is None:
        return None
    return _require_str(val, ctx, max_len=max_len, allow_empty=allow_empty)


def _require_bool(val: Any, ctx: str) -> bool:
    if type(val) is not bool:
        raise MergeSpreadConflictFailure(f"{ctx} must be strictly bool (got {type(val).__name__})")
    return val


def _require_int_strict(val: Any, ctx: str, *, min_val: int = 0, max_val: int = MAX_KEYS_CAP) -> int:
    if type(val) is not int:
        raise MergeSpreadConflictFailure(f"{ctx} must be strictly int (got {type(val).__name__})")
    if val < min_val or val > max_val:
        raise MergeSpreadConflictFailure(f"{ctx} out of bounds [{min_val}, {max_val}]: {val}")
    return val


def _validate_json_value(val: Any, ctx: str, _depth: int = 0) -> None:
    """Reject NaN/Infinity/huge ints (>10**30)/non-str dict keys/unsafe types."""
    if _depth > 32:
        raise MergeSpreadConflictFailure(f"{ctx} exceeds max nesting depth")
    if val is None or type(val) in (bool, str):
        return
    if type(val) is int:
        if abs(val) > 10**30:
            raise MergeSpreadConflictFailure(f"{ctx} integer magnitude out of bounds")
        return
    if type(val) is float:
        if not math.isfinite(val):
            raise MergeSpreadConflictFailure(f"{ctx} non-finite float refused")
        return
    if isinstance(val, list):
        for i, item in enumerate(val):
            _validate_json_value(item, f"{ctx}[{i}]", _depth + 1)
        return
    if isinstance(val, dict):
        for k, v in val.items():
            if type(k) is not str:
                raise MergeSpreadConflictFailure(f"{ctx} dict key must be str")
            _validate_json_value(v, f"{ctx}.{k}", _depth + 1)
        return
    raise MergeSpreadConflictFailure(f"{ctx} unsupported value type: {type(val).__name__}")


def _parse_iso_utc(raw: str, ctx: str) -> datetime:
    s = raw.strip()
    if not _ISO_UTC_RE.match(s):
        raise MergeSpreadConflictFailure(f"{ctx} must be strict ISO-8601 UTC: {raw!r}")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise MergeSpreadConflictFailure(f"{ctx} invalid calendar timestamp: {raw!r}") from exc
    if dt.tzinfo is None:
        raise MergeSpreadConflictFailure(f"{ctx} missing timezone")
    return dt.astimezone(timezone.utc)


def _check_allowed_keys(rec: Mapping[str, Any], allowed: frozenset[str], ctx: str) -> None:
    for k in rec:
        if type(k) is not str:
            raise MergeSpreadConflictFailure(f"{ctx} contains non-string key")
        if k not in allowed:
            raise MergeSpreadConflictFailure(f"{ctx} contains unknown/disallowed key: {k!r}")


def _require_sha256_digest(val: Any, ctx: str) -> str:
    s = _require_str(val, ctx, max_len=80)
    if not _SHA256_RE.match(s):
        raise MergeSpreadConflictFailure(f"{ctx} must match sha256:<64 hex>: {s!r}")
    return s


def _require_id_list(val: Any, ctx: str) -> list[str]:
    if not isinstance(val, list):
        raise MergeSpreadConflictFailure(f"{ctx} must be a list")
    out: list[str] = []
    for i, item in enumerate(val):
        out.append(_require_str(item, f"{ctx}[{i}]", max_len=256))
    return out


# ---------------------------------------------------------------------------
# Key-path normalization, anomaly detection, JSON duplicate-key scanner
# ---------------------------------------------------------------------------


def _has_key_anomaly(raw: str) -> list[str]:
    """Detect zero-width chars, non-ASCII homoglyphs, and path traversal tokens."""
    anomalies: list[str] = []
    if any(ch in _ZERO_WIDTH_CHARS for ch in raw):
        anomalies.append("zero_width_char_in_key")
    if any(ord(ch) > 127 for ch in raw):
        anomalies.append("non_ascii_or_homoglyph_in_key")
    if unicodedata.normalize("NFKC", raw) != raw:
        anomalies.append("nfkc_confusable_in_key")
    return sorted(set(anomalies))


def normalize_key_path(raw_path: str) -> tuple[str, list[str]]:
    """Canonicalize equivalent key-path spellings (`.`, `..`, `//`, leading/trailing `/`).

    Returns ``(canonical_path, anomalies)``. Traversal escaping root flags
    ``path_traversal_anomaly``. Zero-width / homoglyph characters are flagged
    (never silently stripped into a distinct key).
    """
    anomalies = _has_key_anomaly(raw_path)
    cleaned = raw_path.strip()
    if cleaned.startswith("$."):
        cleaned = cleaned[2:]
    elif cleaned == "$":
        cleaned = ""
    cleaned = cleaned.replace("\\", "/")
    # Convert dot-path only when no slashes are present and it's not relative `./` or `../`
    if "/" not in cleaned and not cleaned.startswith(".") and ".." not in cleaned:
        parts = [p for p in cleaned.split(".") if p != ""]
    else:
        raw_parts = cleaned.split("/")
        parts = []
        for seg in raw_parts:
            if seg == "" or seg == ".":
                continue
            if seg == "..":
                if parts:
                    parts.pop()
                else:
                    anomalies.append("path_traversal_anomaly")
                continue
            parts.append(seg)
    canon = "/".join(parts)
    if not canon:
        anomalies.append("empty_canonical_key_path")
    return canon, sorted(set(anomalies))


def detect_duplicate_json_keys(raw_json_text: str) -> tuple[dict[str, Any] | None, list[str]]:
    """Parse JSON strictly rejecting NaN/Infinity and recording every duplicate key path."""
    dups: list[str] = []

    def _pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        seen: set[str] = set()
        for k, v in pairs:
            if k in seen:
                dups.append(k)
            seen.add(k)
            out[k] = v
        return out

    def _bad_const(tok: str) -> Any:
        raise MergeSpreadConflictFailure(f"Non-standard JSON constant refused: {tok}")

    try:
        parsed = json.loads(raw_json_text, object_pairs_hook=_pairs_hook, parse_constant=_bad_const)
    except (json.JSONDecodeError, ValueError):
        return None, ["invalid_json_syntax"]
    if not isinstance(parsed, dict):
        return None, ["json_root_not_object"]
    return parsed, sorted(set(dups))


def _is_secret_value_or_key(key_path: str, val: Any) -> bool:
    if _SECRET_KEY_NAME_RE.search(key_path):
        return True
    if type(val) is str and _shared_scan_secret_shapes(val):
        return True
    return False


def _redact_if_secret(key_path: str, val: Any, *, is_secret_flag: bool = False) -> tuple[Any, bool]:
    if is_secret_flag or _is_secret_value_or_key(key_path, val):
        return REDACTED_SECRET_PLACEHOLDER, True
    if isinstance(val, dict):
        red_any = False
        out: dict[str, Any] = {}
        for k, v in val.items():
            rv, r = _redact_if_secret(f"{key_path}/{k}", v)
            out[k] = rv
            red_any = red_any or r
        return out, red_any
    if isinstance(val, list):
        red_any = False
        out_l: list[Any] = []
        for item in val:
            rv, r = _redact_if_secret(key_path, item)
            out_l.append(rv)
            red_any = red_any or r
        return out_l, red_any
    return val, False


def _flatten_entries(obj: Mapping[str, Any], prefix: str = "") -> list[tuple[str, Any, bool]]:
    """Flatten nested dict entries to ``(raw_path, value, is_nested)`` tuples."""
    items: list[tuple[str, Any, bool]] = []
    for k in sorted(obj.keys()):
        v = obj[k]
        p = f"{prefix}/{k}" if prefix else str(k)
        if isinstance(v, Mapping):
            if not v:
                items.append((p, {}, bool(prefix)))
            else:
                items.extend(_flatten_entries(v, p))
        else:
            items.append((p, v, bool(prefix)))
    return items


def _check_weakening(bound_kind: str, base_val: Any, over_val: Any, *, is_nested: bool = False, via_var: bool = False) -> str | None:
    """Return weakening_kind string if ``over_val`` weakens ``base_val`` under ``bound_kind``."""
    if bound_kind == "none":
        return None
    if over_val is None:
        return "variable_bound_weakening" if via_var else "bound_replaced_with_null_or_unbounded"
    if type(over_val) is str and over_val.strip().lower() in UNBOUNDED_SENTINELS:
        return "variable_bound_weakening" if via_var else "bound_replaced_with_null_or_unbounded"
    if bound_kind == "allowlist":
        if isinstance(base_val, list) and isinstance(over_val, list):
            if any(x not in base_val for x in over_val):
                return "variable_bound_weakening" if via_var else ("nested_weakening" if is_nested else "allowlist_widened")
        elif base_val != over_val:
            return "variable_bound_weakening" if via_var else "allowlist_widened"
    elif bound_kind == "denylist":
        if isinstance(base_val, list) and isinstance(over_val, list):
            if any(x not in over_val for x in base_val):
                return "variable_bound_weakening" if via_var else ("nested_weakening" if is_nested else "deny_entry_dropped")
        elif base_val != over_val:
            return "variable_bound_weakening" if via_var else "deny_entry_dropped"
    elif bound_kind == "floor_min":
        if type(base_val) in (int, float) and type(over_val) in (int, float) and type(base_val) is not bool and type(over_val) is not bool:
            if over_val < base_val:
                return "variable_bound_weakening" if via_var else ("nested_weakening" if is_nested else "floor_lowered")
        elif base_val != over_val:
            return "variable_bound_weakening" if via_var else "floor_lowered"
    elif bound_kind == "ceiling_max":
        if type(base_val) in (int, float) and type(over_val) in (int, float) and type(base_val) is not bool and type(over_val) is not bool:
            if over_val > base_val:
                return "variable_bound_weakening" if via_var else ("nested_weakening" if is_nested else "ceiling_raised")
        elif base_val != over_val:
            return "variable_bound_weakening" if via_var else "ceiling_raised"
    elif bound_kind == "strict_bool_true":
        if base_val is True and over_val is not True:
            return "variable_bound_weakening" if via_var else ("nested_weakening" if is_nested else "strict_bool_weakened")
    elif bound_kind == "strict_bool_false":
        if base_val is False and over_val is not False:
            return "variable_bound_weakening" if via_var else ("nested_weakening" if is_nested else "strict_bool_weakened")
    return None


def _is_favourable_claim(label: str | None) -> bool:
    if label is None:
        return False
    norm = _pg_normalize_surface(label)
    if _FAV_CLAIM_RE.search(norm):
        return True
    decoded, _, _ = decode_obfuscated_variants(label)
    return any(_FAV_CLAIM_RE.search(_pg_normalize_surface(d)) for d in decoded)


def _check_closed_polarity(text: str) -> str:
    """Return 'affirmed' | 'negated' | 'degenerate' | 'unknown' under closed-set polarity."""
    if _pg_is_degenerate_text(text):
        return "degenerate"
    pol = analyze_closed_polarity(
        text,
        role="generic",
        extra_allowed_terms=_MSC_EXTRA_AFFIRMED_TERMS,
        strict_affirmed=True,
        allow_question_mark=False,
    )
    if pol.polarity == "affirmed":
        return "affirmed"
    if pol.polarity == "negated":
        return "negated"
    if pol.polarity == "degenerate":
        return "degenerate"
    return "unknown"


# ---------------------------------------------------------------------------
# Policy validation (strict types, floors cannot weaken, unknown keys block)
# ---------------------------------------------------------------------------


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    if policy is None:
        return dict(DEFAULT_POLICY)
    p = _require_mapping(policy, "policy")
    for k in p:
        if type(k) is not str:
            raise MergeSpreadConflictFailure("policy key must be str")
        if _UNSAFE_POLICY_KEY_RE.match(k):
            raise MergeSpreadConflictFailure(f"Policy weakening/skip/trust key blocked: {k!r}")
        if k not in _POLICY_ALLOWED_KEYS:
            raise MergeSpreadConflictFailure(f"Unknown policy key blocked: {k!r}")
    if "schema" in p and p["schema"] != POLICY_SCHEMA:
        raise MergeSpreadConflictFailure(f"policy.schema must be {POLICY_SCHEMA}")
    eff = dict(DEFAULT_POLICY)
    if "max_sources" in p and p["max_sources"] is not None:
        eff["max_sources"] = _require_int_strict(p["max_sources"], "policy.max_sources", min_val=1, max_val=MAX_SOURCES_CAP)
    if "max_keys" in p and p["max_keys"] is not None:
        eff["max_keys"] = _require_int_strict(p["max_keys"], "policy.max_keys", min_val=1, max_val=MAX_KEYS_CAP)
    if "max_record_age_seconds" in p and p["max_record_age_seconds"] is not None:
        eff["max_record_age_seconds"] = _require_int_strict(
            p["max_record_age_seconds"], "policy.max_record_age_seconds", min_val=60, max_val=MAX_RECORD_AGE_SECONDS_CAP
        )
    if "resolution_rule" in p and p["resolution_rule"] is not None:
        rr = _require_str(p["resolution_rule"], "policy.resolution_rule", max_len=64)
        if rr not in CANONICAL_RESOLUTION_RULES:
            raise MergeSpreadConflictFailure(f"Invalid policy.resolution_rule: {rr!r}")
        eff["resolution_rule"] = rr
    for bkey, required_val in (
        ("require_explicit_precedence", True),
        ("require_explicit_spread_order", True),
        ("allow_silent_overwrite", False),
        ("allow_unresolved_tie", False),
        ("allow_weakening", False),
        ("allow_secret_projection", False),
        ("allow_duplicate_in_source", False),
        ("allow_ghost_provenance", False),
    ):
        if bkey in p and p[bkey] is not None:
            bv = _require_bool(p[bkey], f"policy.{bkey}")
            if bv is not required_val:
                raise MergeSpreadConflictFailure(f"Policy floor violation: {bkey} must be {required_val}")
            eff[bkey] = bv
    return eff


# ---------------------------------------------------------------------------
# Record builders (strict closed schemas + unkeyed SHA-256 seals)
# ---------------------------------------------------------------------------


def build_inventory_record(
    *,
    inventory_id: str,
    merge_run_id: str,
    inventory_label: str,
    expected_source_ids: list[str],
    expected_bound_variable_ids: list[str],
    expected_input_key_ids: list[str],
    expected_output_key_ids: list[str],
    expected_conflict_ids: list[str],
    expected_identical_duplicate_ids: list[str],
    expected_overwritten_key_ids: list[str],
    expected_dropped_key_ids: list[str],
    expected_weakening_ids: list[str],
    expected_provenance_entry_ids: list[str],
    expected_precedence_level_ids: list[str],
    expected_unknown_source_ids: list[str],
    recorded_at_utc: str,
    declared_resolution_rule: str = "highest_precedence_wins",
    declared_precedence_digest: str | None = None,
    zero_conflicts_expected: bool = False,
    zero_overwrites_expected: bool = False,
    zero_weakenings_expected: bool = False,
    zero_dropped_expected: bool = False,
    zero_unknown_sources_expected: bool = False,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "inventory.recorded_at_utc")
    body: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_str(inventory_id, "inventory_id", max_len=128),
        "merge_run_id": _require_str(merge_run_id, "merge_run_id", max_len=128),
        "inventory_label": _require_str(inventory_label, "inventory_label", max_len=256),
        "recorded_at_utc": recorded_at_utc,
        "declared_resolution_rule": _require_str(declared_resolution_rule, "declared_resolution_rule", max_len=64),
        "declared_precedence_digest": _require_sha256_digest(declared_precedence_digest, "declared_precedence_digest")
        if declared_precedence_digest is not None
        else None,
        "zero_conflicts_expected": _require_bool(zero_conflicts_expected, "zero_conflicts_expected"),
        "zero_overwrites_expected": _require_bool(zero_overwrites_expected, "zero_overwrites_expected"),
        "zero_weakenings_expected": _require_bool(zero_weakenings_expected, "zero_weakenings_expected"),
        "zero_dropped_expected": _require_bool(zero_dropped_expected, "zero_dropped_expected"),
        "zero_unknown_sources_expected": _require_bool(zero_unknown_sources_expected, "zero_unknown_sources_expected"),
    }
    lists = {
        "expected_source_ids": expected_source_ids,
        "expected_bound_variable_ids": expected_bound_variable_ids,
        "expected_input_key_ids": expected_input_key_ids,
        "expected_output_key_ids": expected_output_key_ids,
        "expected_conflict_ids": expected_conflict_ids,
        "expected_identical_duplicate_ids": expected_identical_duplicate_ids,
        "expected_overwritten_key_ids": expected_overwritten_key_ids,
        "expected_dropped_key_ids": expected_dropped_key_ids,
        "expected_weakening_ids": expected_weakening_ids,
        "expected_provenance_entry_ids": expected_provenance_entry_ids,
        "expected_precedence_level_ids": expected_precedence_level_ids,
        "expected_unknown_source_ids": expected_unknown_source_ids,
    }
    for ids_key, cnt_key in _INV_PAIRS:
        clean_list = _require_id_list(lists[ids_key], f"inventory.{ids_key}")
        body[ids_key] = clean_list
        body[cnt_key] = len(clean_list)
    body["inventory_seal"] = compute_inventory_seal(body)
    return body


def build_source_record(
    *,
    source_id: str,
    merge_run_id: str,
    label: str,
    source_kind: str,
    declared_format: str,
    content_digest: str,
    precedence: int,
    spread_order: int,
    entries: Mapping[str, Any],
    rationale_text: str,
    recorded_at_utc: str,
    is_subset_scope: bool = False,
    duplicate_keys_detected: list[str] | None = None,
    bound_key_specs: Mapping[str, str] | None = None,
    raw_json_text: str | None = None,
    claimed_label: str | None = None,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "source.recorded_at_utc")
    _require_mapping(entries, "source.entries")
    _validate_json_value(dict(entries), "source.entries")
    if bound_key_specs is not None:
        _require_mapping(bound_key_specs, "source.bound_key_specs")
    red_entries, _ = _redact_if_secret(source_id, dict(entries))
    body: dict[str, Any] = {
        "schema": SOURCE_SCHEMA,
        "source_id": _require_str(source_id, "source_id", max_len=128),
        "merge_run_id": _require_str(merge_run_id, "merge_run_id", max_len=128),
        "label": _require_str(label, "label", max_len=256),
        "source_kind": _require_str(source_kind, "source_kind", max_len=64),
        "declared_format": _require_str(declared_format, "declared_format", max_len=64),
        "content_digest": _require_sha256_digest(content_digest, "content_digest"),
        "precedence": _require_int_strict(precedence, "source.precedence", min_val=1, max_val=MAX_PRECEDENCE_CAP),
        "spread_order": _require_int_strict(spread_order, "source.spread_order", min_val=0, max_val=MAX_SOURCES_CAP),
        "is_subset_scope": _require_bool(is_subset_scope, "source.is_subset_scope"),
        "duplicate_keys_detected": list(duplicate_keys_detected or []),
        "bound_key_specs": dict(bound_key_specs or {}),
        "raw_json_text": _require_opt_str(raw_json_text, "source.raw_json_text", max_len=65536),
        "entries": red_entries,
        "rationale_text": _require_str(rationale_text, "source.rationale_text", max_len=512),
        "claimed_label": _require_opt_str(claimed_label, "source.claimed_label", max_len=256),
        "recorded_at_utc": recorded_at_utc,
    }
    body["source_seal"] = compute_source_seal(body)
    return body


def build_bound_var_record(
    *,
    var_id: str,
    merge_run_id: str,
    var_name: str,
    target_key_path: str,
    source_id: str,
    source_digest: str,
    declared_format: str,
    binding_form: str,
    value: Any,
    recorded_at_utc: str,
    bound_kind: str = "none",
    is_stale: bool = False,
    is_missing: bool = False,
    is_secret: bool = False,
    claimed_label: str | None = None,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "bound_var.recorded_at_utc")
    _validate_json_value(value, "bound_var.value")
    red_val, red_flag = _redact_if_secret(f"{var_name}/{target_key_path}", value, is_secret_flag=is_secret)
    body: dict[str, Any] = {
        "schema": BOUND_VAR_SCHEMA,
        "var_id": _require_str(var_id, "var_id", max_len=128),
        "merge_run_id": _require_str(merge_run_id, "merge_run_id", max_len=128),
        "var_name": _require_str(var_name, "var_name", max_len=128),
        "target_key_path": _require_str(target_key_path, "target_key_path", max_len=256),
        "source_id": _require_str(source_id, "source_id", max_len=128),
        "source_digest": _require_sha256_digest(source_digest, "bound_var.source_digest"),
        "declared_format": _require_str(declared_format, "bound_var.declared_format", max_len=64),
        "binding_form": _require_str(binding_form, "bound_var.binding_form", max_len=64),
        "value": red_val,
        "bound_kind": _require_str(bound_kind, "bound_var.bound_kind", max_len=64),
        "is_stale": _require_bool(is_stale, "bound_var.is_stale"),
        "is_missing": _require_bool(is_missing, "bound_var.is_missing"),
        "is_secret": _require_bool(bool(is_secret or red_flag), "bound_var.is_secret"),
        "claimed_label": _require_opt_str(claimed_label, "bound_var.claimed_label", max_len=256),
        "recorded_at_utc": recorded_at_utc,
    }
    body["var_seal"] = compute_bound_var_seal(body)
    return body


def build_input_key_record(
    *,
    input_key_id: str,
    merge_run_id: str,
    source_id: str,
    raw_path: str,
    canonical_path: str,
    value: Any,
    recorded_at_utc: str,
    bound_kind: str = "none",
    occurrence_index: int = 0,
    is_nested_spread: bool = False,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "input_key.recorded_at_utc")
    _validate_json_value(value, "input_key.value")
    red_val, _ = _redact_if_secret(canonical_path, value)
    body: dict[str, Any] = {
        "schema": INPUT_KEY_SCHEMA,
        "input_key_id": _require_str(input_key_id, "input_key_id", max_len=128),
        "merge_run_id": _require_str(merge_run_id, "merge_run_id", max_len=128),
        "source_id": _require_str(source_id, "source_id", max_len=128),
        "raw_path": _require_str(raw_path, "raw_path", max_len=256),
        "canonical_path": _require_str(canonical_path, "canonical_path", max_len=256),
        "value": red_val,
        "value_digest": _value_digest(red_val),
        "bound_kind": _require_str(bound_kind, "input_key.bound_kind", max_len=64),
        "occurrence_index": _require_int_strict(occurrence_index, "occurrence_index", min_val=0, max_val=MAX_KEYS_CAP),
        "is_nested_spread": _require_bool(is_nested_spread, "is_nested_spread"),
        "recorded_at_utc": recorded_at_utc,
    }
    body["input_key_seal"] = compute_input_key_seal(body)
    return body


def build_output_key_record(
    *,
    output_key_id: str,
    merge_run_id: str,
    canonical_path: str,
    winning_source_id: str,
    winning_path: str,
    value: Any,
    recorded_at_utc: str,
    bound_kind: str = "none",
    claimed_label: str | None = None,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "output_key.recorded_at_utc")
    _validate_json_value(value, "output_key.value")
    red_val, _ = _redact_if_secret(canonical_path, value)
    body: dict[str, Any] = {
        "schema": OUTPUT_KEY_SCHEMA,
        "output_key_id": _require_str(output_key_id, "output_key_id", max_len=128),
        "merge_run_id": _require_str(merge_run_id, "merge_run_id", max_len=128),
        "canonical_path": _require_str(canonical_path, "canonical_path", max_len=256),
        "winning_source_id": _require_str(winning_source_id, "winning_source_id", max_len=128),
        "winning_path": _require_str(winning_path, "winning_path", max_len=256),
        "value": red_val,
        "value_digest": _value_digest(red_val),
        "bound_kind": _require_str(bound_kind, "output_key.bound_kind", max_len=64),
        "claimed_label": _require_opt_str(claimed_label, "output_key.claimed_label", max_len=256),
        "recorded_at_utc": recorded_at_utc,
    }
    body["output_key_seal"] = compute_output_key_seal(body)
    return body


def build_conflict_record(
    *,
    conflict_id: str,
    merge_run_id: str,
    canonical_path: str,
    winning_source_id: str,
    winning_value_digest: str,
    losing_sources: list[str],
    resolution_rule: str,
    recorded_at_utc: str,
    is_tie: bool = False,
    relabelled_identical: bool = False,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "conflict.recorded_at_utc")
    body: dict[str, Any] = {
        "schema": CONFLICT_SCHEMA,
        "conflict_id": _require_str(conflict_id, "conflict_id", max_len=128),
        "merge_run_id": _require_str(merge_run_id, "merge_run_id", max_len=128),
        "canonical_path": _require_str(canonical_path, "canonical_path", max_len=256),
        "winning_source_id": _require_str(winning_source_id, "winning_source_id", max_len=128),
        "winning_value_digest": _require_sha256_digest(winning_value_digest, "winning_value_digest"),
        "losing_sources": _require_id_list(losing_sources, "conflict.losing_sources"),
        "resolution_rule": _require_str(resolution_rule, "conflict.resolution_rule", max_len=64),
        "is_tie": _require_bool(is_tie, "conflict.is_tie"),
        "relabelled_identical": _require_bool(relabelled_identical, "conflict.relabelled_identical"),
        "recorded_at_utc": recorded_at_utc,
    }
    body["conflict_seal"] = compute_conflict_seal(body)
    return body


def build_identical_dup_record(
    *,
    identical_dup_id: str,
    merge_run_id: str,
    canonical_path: str,
    source_ids: list[str],
    value_digest: str,
    recorded_at_utc: str,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "identical_dup.recorded_at_utc")
    body: dict[str, Any] = {
        "schema": IDENTICAL_DUP_SCHEMA,
        "identical_dup_id": _require_str(identical_dup_id, "identical_dup_id", max_len=128),
        "merge_run_id": _require_str(merge_run_id, "merge_run_id", max_len=128),
        "canonical_path": _require_str(canonical_path, "canonical_path", max_len=256),
        "source_ids": _require_id_list(source_ids, "identical_dup.source_ids"),
        "value_digest": _require_sha256_digest(value_digest, "identical_dup.value_digest"),
        "recorded_at_utc": recorded_at_utc,
    }
    body["identical_dup_seal"] = compute_identical_dup_seal(body)
    return body


def build_overwritten_key_record(
    *,
    overwritten_id: str,
    merge_run_id: str,
    canonical_path: str,
    losing_source_id: str,
    losing_path: str,
    winning_source_id: str,
    reason_code: str,
    recorded_at_utc: str,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "overwritten_key.recorded_at_utc")
    body: dict[str, Any] = {
        "schema": OVERWRITTEN_KEY_SCHEMA,
        "overwritten_id": _require_str(overwritten_id, "overwritten_id", max_len=128),
        "merge_run_id": _require_str(merge_run_id, "merge_run_id", max_len=128),
        "canonical_path": _require_str(canonical_path, "canonical_path", max_len=256),
        "losing_source_id": _require_str(losing_source_id, "losing_source_id", max_len=128),
        "losing_path": _require_str(losing_path, "losing_path", max_len=256),
        "winning_source_id": _require_str(winning_source_id, "winning_source_id", max_len=128),
        "reason_code": _require_str(reason_code, "overwritten_key.reason_code", max_len=128),
        "recorded_at_utc": recorded_at_utc,
    }
    body["overwritten_seal"] = compute_overwritten_key_seal(body)
    return body


def build_dropped_key_record(
    *,
    dropped_id: str,
    merge_run_id: str,
    canonical_path: str,
    source_id: str,
    reason_code: str,
    recorded_at_utc: str,
    relabelled_merged: bool = False,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "dropped_key.recorded_at_utc")
    body: dict[str, Any] = {
        "schema": DROPPED_KEY_SCHEMA,
        "dropped_id": _require_str(dropped_id, "dropped_id", max_len=128),
        "merge_run_id": _require_str(merge_run_id, "merge_run_id", max_len=128),
        "canonical_path": _require_str(canonical_path, "canonical_path", max_len=256),
        "source_id": _require_str(source_id, "source_id", max_len=128),
        "reason_code": _require_str(reason_code, "dropped_key.reason_code", max_len=128),
        "relabelled_merged": _require_bool(relabelled_merged, "dropped_key.relabelled_merged"),
        "recorded_at_utc": recorded_at_utc,
    }
    body["dropped_seal"] = compute_dropped_key_seal(body)
    return body


def build_weakening_record(
    *,
    weakening_id: str,
    merge_run_id: str,
    canonical_path: str,
    weakening_kind: str,
    baseline_source_id: str,
    override_source_id: str,
    detail: str,
    recorded_at_utc: str,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "weakening.recorded_at_utc")
    body: dict[str, Any] = {
        "schema": WEAKENING_SCHEMA,
        "weakening_id": _require_str(weakening_id, "weakening_id", max_len=128),
        "merge_run_id": _require_str(merge_run_id, "merge_run_id", max_len=128),
        "canonical_path": _require_str(canonical_path, "canonical_path", max_len=256),
        "weakening_kind": _require_str(weakening_kind, "weakening_kind", max_len=64),
        "baseline_source_id": _require_str(baseline_source_id, "baseline_source_id", max_len=128),
        "override_source_id": _require_str(override_source_id, "override_source_id", max_len=128),
        "detail": _require_str(detail, "weakening.detail", max_len=256),
        "recorded_at_utc": recorded_at_utc,
    }
    body["weakening_seal"] = compute_weakening_seal(body)
    return body


def build_provenance_record(
    *,
    provenance_id: str,
    merge_run_id: str,
    canonical_path: str,
    winning_source_id: str,
    winning_path: str,
    losing_source_ids: list[str],
    recorded_at_utc: str,
    is_ghost: bool = False,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "provenance.recorded_at_utc")
    body: dict[str, Any] = {
        "schema": PROVENANCE_SCHEMA,
        "provenance_id": _require_str(provenance_id, "provenance_id", max_len=128),
        "merge_run_id": _require_str(merge_run_id, "merge_run_id", max_len=128),
        "canonical_path": _require_str(canonical_path, "canonical_path", max_len=256),
        "winning_source_id": _require_str(winning_source_id, "winning_source_id", max_len=128),
        "winning_path": _require_str(winning_path, "winning_path", max_len=256),
        "losing_source_ids": _require_id_list(losing_source_ids, "provenance.losing_source_ids"),
        "is_ghost": _require_bool(is_ghost, "provenance.is_ghost"),
        "recorded_at_utc": recorded_at_utc,
    }
    body["provenance_seal"] = compute_provenance_seal(body)
    return body


def build_precedence_level_record(
    *,
    precedence_level_id: str,
    merge_run_id: str,
    source_id: str,
    precedence: int,
    spread_order: int,
    resolution_rule: str,
    recorded_at_utc: str,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "precedence_level.recorded_at_utc")
    body: dict[str, Any] = {
        "schema": PRECEDENCE_LEVEL_SCHEMA,
        "precedence_level_id": _require_str(precedence_level_id, "precedence_level_id", max_len=128),
        "merge_run_id": _require_str(merge_run_id, "merge_run_id", max_len=128),
        "source_id": _require_str(source_id, "source_id", max_len=128),
        "precedence": _require_int_strict(precedence, "precedence_level.precedence", min_val=1, max_val=MAX_PRECEDENCE_CAP),
        "spread_order": _require_int_strict(spread_order, "precedence_level.spread_order", min_val=0, max_val=MAX_SOURCES_CAP),
        "resolution_rule": _require_str(resolution_rule, "precedence_level.resolution_rule", max_len=64),
        "recorded_at_utc": recorded_at_utc,
    }
    body["precedence_level_seal"] = compute_precedence_level_seal(body)
    return body


def build_unknown_source_record(
    *,
    unknown_source_id: str,
    merge_run_id: str,
    source_id: str,
    reason_code: str,
    recorded_at_utc: str,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "unknown_source.recorded_at_utc")
    body: dict[str, Any] = {
        "schema": UNKNOWN_SOURCE_SCHEMA,
        "unknown_source_id": _require_str(unknown_source_id, "unknown_source_id", max_len=128),
        "merge_run_id": _require_str(merge_run_id, "merge_run_id", max_len=128),
        "source_id": _require_str(source_id, "source_id", max_len=128),
        "reason_code": _require_str(reason_code, "unknown_source.reason_code", max_len=128),
        "recorded_at_utc": recorded_at_utc,
    }
    body["unknown_source_seal"] = compute_unknown_source_seal(body)
    return body


# ---------------------------------------------------------------------------
# Internal collection validation helper
# ---------------------------------------------------------------------------


def _validate_records(
    records: Any,
    *,
    ctx: str,
    schema: str,
    allowed_keys: frozenset[str],
    id_key: str,
    seal_key: str,
    seal_fn: Any,
    merge_run_id: str,
    as_of_dt: datetime,
    max_age_s: int,
    reasons: list[str],
) -> tuple[list[dict[str, Any]], int]:
    """Validate seals, strict keys, timestamps, and deduplicate exact duplicates."""
    if records is None:
        return [], 0
    if not isinstance(records, list):
        raise MergeSpreadConflictFailure(f"{ctx} must be a list")
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    dup_count = 0
    for idx, raw in enumerate(records):
        rec = _require_mapping(raw, f"{ctx}[{idx}]")
        _check_allowed_keys(rec, allowed_keys, f"{ctx}[{idx}]")
        if rec.get("schema") != schema:
            raise MergeSpreadConflictFailure(f"{ctx}[{idx}].schema must be {schema}")
        if rec.get("merge_run_id") != merge_run_id:
            raise MergeSpreadConflictFailure(f"{ctx}[{idx}] cross-run replay: merge_run_id mismatch")
        if seal_key not in rec or type(rec[seal_key]) is not str:
            raise MergeSpreadConflictFailure(f"{ctx}[{idx}] missing seal {seal_key}")
        expected_seal = seal_fn(rec)
        if rec[seal_key] != expected_seal:
            raise MergeSpreadConflictFailure(f"{ctx}[{idx}] seal mismatch (tampered record)")
        ts_raw = _require_str(rec.get("recorded_at_utc"), f"{ctx}[{idx}].recorded_at_utc", max_len=64)
        dt = _parse_iso_utc(ts_raw, f"{ctx}[{idx}].recorded_at_utc")
        if dt > as_of_dt:
            raise MergeSpreadConflictFailure(f"{ctx}[{idx}].recorded_at_utc is in the future")
        if (as_of_dt - dt).total_seconds() > max_age_s:
            reasons.append(f"stale_record:{ctx}")
        rid = _require_str(rec.get(id_key), f"{ctx}[{idx}].{id_key}", max_len=128)
        if rid in seen_ids:
            dup_count += 1
            reasons.append(f"duplicate_record_id:{ctx}")
            continue
        seen_ids.add(rid)
        out.append(dict(rec))
    out.sort(key=lambda r: str(r[id_key]))
    return out, dup_count


# ---------------------------------------------------------------------------
# Core evaluator (100% deterministic, source-order independent!)
# ---------------------------------------------------------------------------


def evaluate_merge_spread_conflict(
    *,
    merge_run_id: str,
    inventory: Mapping[str, Any] | None = None,
    sources: list[Mapping[str, Any]] | None = None,
    bound_variables: list[Mapping[str, Any]] | None = None,
    input_keys: list[Mapping[str, Any]] | None = None,
    output_keys: list[Mapping[str, Any]] | None = None,
    conflicts: list[Mapping[str, Any]] | None = None,
    identical_duplicates: list[Mapping[str, Any]] | None = None,
    overwritten_keys: list[Mapping[str, Any]] | None = None,
    dropped_keys: list[Mapping[str, Any]] | None = None,
    weakenings: list[Mapping[str, Any]] | None = None,
    provenance_entries: list[Mapping[str, Any]] | None = None,
    precedence_levels: list[Mapping[str, Any]] | None = None,
    unknown_sources: list[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    as_of_utc: str,
    prior_precedence_map: Mapping[str, int] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate merge/spread conflict provenance strictly from source shapes and declared policy."""
    run_id = _require_str(merge_run_id, "merge_run_id", max_len=128)
    as_of_dt = _parse_iso_utc(_require_str(as_of_utc, "as_of_utc", max_len=64), "as_of_utc")
    eff_policy = validate_policy(policy)
    safe_label, label_redacted = _shared_redact_identifier_label(declared_label)

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    winner_flips: list[dict[str, Any]] = []
    key_anomalies: list[str] = []
    redacted_secret_count = 0

    if label_redacted:
        refusals.append("identifier_shaped_label_redacted")

    # Validate inventory record (missing/null/empty = unknown_incomplete, never complete)
    inv_rec: dict[str, Any] | None = None
    if inventory is not None:
        inv_map = _require_mapping(inventory, "inventory")
        _check_allowed_keys(inv_map, _INV_ALLOWED_KEYS, "inventory")
        if inv_map.get("schema") != INVENTORY_SCHEMA:
            raise MergeSpreadConflictFailure(f"inventory.schema must be {INVENTORY_SCHEMA}")
        if inv_map.get("merge_run_id") != run_id:
            raise MergeSpreadConflictFailure("inventory merge_run_id mismatch")
        if "inventory_seal" not in inv_map or type(inv_map["inventory_seal"]) is not str:
            raise MergeSpreadConflictFailure("inventory missing inventory_seal")
        if inv_map["inventory_seal"] != compute_inventory_seal(inv_map):
            raise MergeSpreadConflictFailure("inventory seal mismatch (tampered record)")
        inv_dt = _parse_iso_utc(_require_str(inv_map.get("recorded_at_utc"), "inventory.recorded_at_utc", max_len=64), "inventory.recorded_at_utc")
        if inv_dt > as_of_dt:
            raise MergeSpreadConflictFailure("inventory.recorded_at_utc is in the future")
        if (as_of_dt - inv_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
            reasons.append("stale_record:inventory")
        inv_rec = dict(inv_map)
        for ids_key, cnt_key in _INV_PAIRS:
            lst = _require_id_list(inv_rec.get(ids_key), f"inventory.{ids_key}")
            declared_cnt = _require_int_strict(inv_rec.get(cnt_key), f"inventory.{cnt_key}", min_val=0, max_val=MAX_KEYS_CAP)
            if declared_cnt != len(lst):
                refusals.append(f"inventory_count_mismatch:{ids_key}")
                contradictions.append(f"inventory_count_mismatch:{ids_key}:{declared_cnt}!={len(lst)}")
            if len(set(lst)) != len(lst):
                refusals.append(f"inventory_duplicate_padding:{ids_key}")
                contradictions.append(f"inventory_duplicate_padding:{ids_key}")
        inv_rr = _require_str(inv_rec.get("declared_resolution_rule"), "inventory.declared_resolution_rule", max_len=64)
        if inv_rr not in CANONICAL_RESOLUTION_RULES:
            reasons.append(f"unknown_resolution_rule:{inv_rr}")
            refusals.append("out_of_inventory_resolution_rule")
    else:
        reasons.append("missing_inventory")

    max_age = eff_policy["max_record_age_seconds"]
    dup_padding = 0

    src_list, d = _validate_records(
        sources, ctx="sources", schema=SOURCE_SCHEMA, allowed_keys=_SOURCE_ALLOWED_KEYS,
        id_key="source_id", seal_key="source_seal", seal_fn=compute_source_seal,
        merge_run_id=run_id, as_of_dt=as_of_dt, max_age_s=max_age, reasons=reasons,
    )
    dup_padding += d
    var_list, d = _validate_records(
        bound_variables, ctx="bound_variables", schema=BOUND_VAR_SCHEMA, allowed_keys=_BOUND_VAR_ALLOWED_KEYS,
        id_key="var_id", seal_key="var_seal", seal_fn=compute_bound_var_seal,
        merge_run_id=run_id, as_of_dt=as_of_dt, max_age_s=max_age, reasons=reasons,
    )
    dup_padding += d
    in_list, d = _validate_records(
        input_keys, ctx="input_keys", schema=INPUT_KEY_SCHEMA, allowed_keys=_INPUT_KEY_ALLOWED_KEYS,
        id_key="input_key_id", seal_key="input_key_seal", seal_fn=compute_input_key_seal,
        merge_run_id=run_id, as_of_dt=as_of_dt, max_age_s=max_age, reasons=reasons,
    )
    dup_padding += d
    out_list, d = _validate_records(
        output_keys, ctx="output_keys", schema=OUTPUT_KEY_SCHEMA, allowed_keys=_OUTPUT_KEY_ALLOWED_KEYS,
        id_key="output_key_id", seal_key="output_key_seal", seal_fn=compute_output_key_seal,
        merge_run_id=run_id, as_of_dt=as_of_dt, max_age_s=max_age, reasons=reasons,
    )
    dup_padding += d
    cnf_list, d = _validate_records(
        conflicts, ctx="conflicts", schema=CONFLICT_SCHEMA, allowed_keys=_CONFLICT_ALLOWED_KEYS,
        id_key="conflict_id", seal_key="conflict_seal", seal_fn=compute_conflict_seal,
        merge_run_id=run_id, as_of_dt=as_of_dt, max_age_s=max_age, reasons=reasons,
    )
    dup_padding += d
    idup_list, d = _validate_records(
        identical_duplicates, ctx="identical_duplicates", schema=IDENTICAL_DUP_SCHEMA, allowed_keys=_IDENT_DUP_ALLOWED_KEYS,
        id_key="identical_dup_id", seal_key="identical_dup_seal", seal_fn=compute_identical_dup_seal,
        merge_run_id=run_id, as_of_dt=as_of_dt, max_age_s=max_age, reasons=reasons,
    )
    dup_padding += d
    ow_list, d = _validate_records(
        overwritten_keys, ctx="overwritten_keys", schema=OVERWRITTEN_KEY_SCHEMA, allowed_keys=_OVERWRITTEN_ALLOWED_KEYS,
        id_key="overwritten_id", seal_key="overwritten_seal", seal_fn=compute_overwritten_key_seal,
        merge_run_id=run_id, as_of_dt=as_of_dt, max_age_s=max_age, reasons=reasons,
    )
    dup_padding += d
    dr_list, d = _validate_records(
        dropped_keys, ctx="dropped_keys", schema=DROPPED_KEY_SCHEMA, allowed_keys=_DROPPED_ALLOWED_KEYS,
        id_key="dropped_id", seal_key="dropped_seal", seal_fn=compute_dropped_key_seal,
        merge_run_id=run_id, as_of_dt=as_of_dt, max_age_s=max_age, reasons=reasons,
    )
    dup_padding += d
    wk_list, d = _validate_records(
        weakenings, ctx="weakenings", schema=WEAKENING_SCHEMA, allowed_keys=_WEAKENING_ALLOWED_KEYS,
        id_key="weakening_id", seal_key="weakening_seal", seal_fn=compute_weakening_seal,
        merge_run_id=run_id, as_of_dt=as_of_dt, max_age_s=max_age, reasons=reasons,
    )
    dup_padding += d
    prv_list, d = _validate_records(
        provenance_entries, ctx="provenance_entries", schema=PROVENANCE_SCHEMA, allowed_keys=_PROVENANCE_ALLOWED_KEYS,
        id_key="provenance_id", seal_key="provenance_seal", seal_fn=compute_provenance_seal,
        merge_run_id=run_id, as_of_dt=as_of_dt, max_age_s=max_age, reasons=reasons,
    )
    dup_padding += d
    pl_list, d = _validate_records(
        precedence_levels, ctx="precedence_levels", schema=PRECEDENCE_LEVEL_SCHEMA, allowed_keys=_PREC_LEVEL_ALLOWED_KEYS,
        id_key="precedence_level_id", seal_key="precedence_level_seal", seal_fn=compute_precedence_level_seal,
        merge_run_id=run_id, as_of_dt=as_of_dt, max_age_s=max_age, reasons=reasons,
    )
    dup_padding += d
    unk_list, d = _validate_records(
        unknown_sources, ctx="unknown_sources", schema=UNKNOWN_SOURCE_SCHEMA, allowed_keys=_UNK_SOURCE_ALLOWED_KEYS,
        id_key="unknown_source_id", seal_key="unknown_source_seal", seal_fn=compute_unknown_source_seal,
        merge_run_id=run_id, as_of_dt=as_of_dt, max_age_s=max_age, reasons=reasons,
    )
    dup_padding += d

    if dup_padding > 0:
        refusals.append("duplicate_source_or_record_padding")

    if len(src_list) > eff_policy["max_sources"]:
        raise MergeSpreadConflictFailure(f"source count {len(src_list)} exceeds max_sources={eff_policy['max_sources']}")

    # Check empty source set or missing inventory
    if not src_list:
        reasons.append("empty_source_set")

    # Polarity checks on declared_label, inventory_label, source labels/rationale
    if safe_label is not None:
        pol = _check_closed_polarity(safe_label)
        if pol == "negated":
            refusals.append("negated_declared_label")
        elif pol != "affirmed":
            reasons.append(f"non_affirmed_declared_label:{pol}")
    if inv_rec is not None:
        inv_pol = _check_closed_polarity(str(inv_rec["inventory_label"]))
        if inv_pol == "negated":
            refusals.append("negated_inventory_label")
        elif inv_pol != "affirmed":
            reasons.append(f"non_affirmed_inventory_label:{inv_pol}")

    # Scope subset check
    if declared_scope is not None and is_fleet_whole_scope(declared_scope):
        if any(bool(s.get("is_subset_scope")) for s in src_list):
            refusals.append("subset_claimed_as_whole_scope")
            contradictions.append("subset_source_under_whole_scope_claim")

    # Reconcile all 12 declared inventories against actual deduped record IDs
    actual_by_inv = {
        "expected_source_ids": [r["source_id"] for r in src_list],
        "expected_bound_variable_ids": [r["var_id"] for r in var_list],
        "expected_input_key_ids": [r["input_key_id"] for r in in_list],
        "expected_output_key_ids": [r["output_key_id"] for r in out_list],
        "expected_conflict_ids": [r["conflict_id"] for r in cnf_list],
        "expected_identical_duplicate_ids": [r["identical_dup_id"] for r in idup_list],
        "expected_overwritten_key_ids": [r["overwritten_id"] for r in ow_list],
        "expected_dropped_key_ids": [r["dropped_id"] for r in dr_list],
        "expected_weakening_ids": [r["weakening_id"] for r in wk_list],
        "expected_provenance_entry_ids": [r["provenance_id"] for r in prv_list],
        "expected_precedence_level_ids": [r["precedence_level_id"] for r in pl_list],
        "expected_unknown_source_ids": [r["unknown_source_id"] for r in unk_list],
    }
    if inv_rec is not None:
        for ids_key, _ in _INV_PAIRS:
            exp_set = set(inv_rec[ids_key])
            act_set = set(actual_by_inv[ids_key])
            if exp_set != act_set:
                refusals.append(f"inventory_set_mismatch:{ids_key}")
                contradictions.append(
                    f"inventory_set_mismatch:{ids_key}:missing={sorted(exp_set - act_set)}:extra={sorted(act_set - exp_set)}"
                )

    # Validate sources, formats, source_kinds, duplicate JSON keys, precedence table
    src_by_id: dict[str, dict[str, Any]] = {}
    prec_by_src: dict[str, int] = {}
    spread_by_src: dict[str, int] = {}
    unsupported_sources: set[str] = set()
    zero_key_sources: set[str] = set()
    bound_key_specs_merged: dict[str, str] = {}

    for s in src_list:
        sid = s["source_id"]
        src_by_id[sid] = s
        prec_by_src[sid] = s["precedence"]
        spread_by_src[sid] = s["spread_order"]

        # Closed enums: source_kind & format
        if s["source_kind"] not in CANONICAL_SOURCE_KINDS:
            unsupported_sources.add(sid)
            reasons.append(f"undeclared_source_kind:{sid}")
        fmt = s["declared_format"]
        if fmt in NON_STDLIB_DESCOPED_FORMATS or fmt not in STDLIB_FORMATS:
            unsupported_sources.add(sid)
            reasons.append(f"unsupported_format:{sid}:{fmt}")

        # Rationale polarity & claimed_label check
        r_pol = _check_closed_polarity(s["rationale_text"])
        if r_pol == "negated":
            refusals.append(f"negated_source_rationale:{sid}")
        elif r_pol != "affirmed":
            reasons.append(f"non_affirmed_source_rationale:{sid}:{r_pol}")
        if s.get("claimed_label") is not None:
            cl_pol = _check_closed_polarity(str(s["claimed_label"]))
            if cl_pol == "negated":
                refusals.append(f"negated_source_claimed_label:{sid}")
            elif cl_pol != "affirmed":
                reasons.append(f"non_affirmed_source_claimed_label:{sid}:{cl_pol}")

        # Duplicate keys inside one source (explicit or raw_json_text)
        if s["duplicate_keys_detected"]:
            refusals.append(f"duplicate_key_in_source:{sid}")
            contradictions.append(f"duplicate_key_in_source:{sid}:{sorted(s['duplicate_keys_detected'])}")
        if s["raw_json_text"] is not None:
            parsed_raw, raw_dups = detect_duplicate_json_keys(s["raw_json_text"])
            if parsed_raw is None:
                unsupported_sources.add(sid)
                reasons.append(f"raw_json_unparseable:{sid}")
            elif raw_dups:
                refusals.append(f"duplicate_json_key_in_source:{sid}")
                contradictions.append(f"duplicate_json_key_in_source:{sid}:{raw_dups}")

        # Collect bound_key_specs (strict closed enum)
        for bk, bkind in s["bound_key_specs"].items():
            ck, anom = normalize_key_path(str(bk))
            key_anomalies.extend(anom)
            if bkind not in CANONICAL_BOUND_KINDS:
                refusals.append(f"unknown_bound_kind:{sid}:{ck}")
            else:
                bound_key_specs_merged[ck] = bkind

        if not s["entries"]:
            zero_key_sources.add(sid)
            reasons.append(f"zero_key_source:{sid}")

    if zero_key_sources:
        reasons.append("empty_source_entries_present")

    # Precedence level table reconciliation & digest check
    pl_by_src = {pl["source_id"]: pl for pl in pl_list}
    if src_list and not pl_list:
        refusals.append("missing_precedence_table")
        reasons.append("missing_precedence_table")
    for sid, s in src_by_id.items():
        pl = pl_by_src.get(sid)
        if pl is None:
            reasons.append(f"missing_precedence_level:{sid}")
            continue
        if pl["precedence"] != s["precedence"] or pl["spread_order"] != s["spread_order"]:
            refusals.append(f"precedence_level_mismatch:{sid}")
            contradictions.append(f"precedence_level_mismatch:{sid}")
        if pl["resolution_rule"] not in CANONICAL_RESOLUTION_RULES:
            refusals.append(f"out_of_inventory_resolution_rule:{sid}")

    # Spread order uniqueness check (distinct sources shouldn't collide silently)
    spread_orders = [s["spread_order"] for s in src_list]
    if len(set(spread_orders)) != len(spread_orders):
        reasons.append("ambiguous_spread_order_collision")

    current_prec_digest = compute_precedence_digest(prec_by_src)
    if inv_rec is not None and inv_rec["declared_precedence_digest"] is not None:
        if inv_rec["declared_precedence_digest"] != current_prec_digest:
            refusals.append("precedence_digest_mismatch")
            contradictions.append("precedence_digest_mismatch")

    # Derived occurrence map across all sources + bound variables (canonical key paths!)
    # key -> list of (source_id, raw_path, redacted_val, value_digest, precedence, bound_kind, is_nested, is_var)
    occ_by_key: dict[str, list[dict[str, Any]]] = {}
    for s in src_list:
        sid = s["source_id"]
        for raw_p, val, is_nested in _flatten_entries(s["entries"]):
            ck, anom = normalize_key_path(raw_p)
            if anom:
                key_anomalies.extend([f"{sid}:{raw_p}:{a}" for a in anom])
                reasons.append(f"key_path_anomaly:{sid}")
            red_val, was_red = _redact_if_secret(ck, val)
            if was_red:
                redacted_secret_count += 1
            vd = _value_digest(red_val)
            bkind = bound_key_specs_merged.get(ck, "none")
            occ_by_key.setdefault(ck, []).append({
                "source_id": sid,
                "raw_path": raw_p,
                "value": red_val,
                "value_digest": vd,
                "precedence": s["precedence"],
                "bound_kind": bkind,
                "is_nested": is_nested,
                "is_var": False,
            })

    # Bound variables validation (format, binding_form, stale/missing, secret redaction)
    stale_or_missing_vars: set[str] = set()
    for v in var_list:
        vid = v["var_id"]
        if v["binding_form"] not in CANONICAL_BINDING_FORMS:
            reasons.append(f"undeclared_binding_form:{vid}")
            refusals.append(f"out_of_inventory_binding_form:{vid}")
        if v["declared_format"] in NON_STDLIB_DESCOPED_FORMATS or v["declared_format"] not in STDLIB_FORMATS:
            reasons.append(f"unsupported_var_format:{vid}")
        if v["is_stale"] or v["is_missing"]:
            stale_or_missing_vars.add(vid)
            reasons.append(f"stale_or_missing_bound_var:{vid}")
            continue
        if v["source_id"] not in src_by_id:
            reasons.append(f"unbound_var_source:{vid}")
            continue
        if v["source_digest"] != src_by_id[v["source_id"]]["content_digest"]:
            refusals.append(f"bound_var_digest_mismatch:{vid}")
            contradictions.append(f"bound_var_digest_mismatch:{vid}")
        ck, anom = normalize_key_path(v["target_key_path"])
        if anom:
            key_anomalies.extend([f"{vid}:{v['target_key_path']}:{a}" for a in anom])
            reasons.append(f"key_path_anomaly:{vid}")
        if v["is_secret"]:
            redacted_secret_count += 1
        bkind = v["bound_kind"] if v["bound_kind"] != "none" else bound_key_specs_merged.get(ck, "none")
        if bkind not in CANONICAL_BOUND_KINDS:
            refusals.append(f"unknown_bound_kind:{vid}")
            bkind = "none"
        else:
            if bkind != "none":
                bound_key_specs_merged[ck] = bkind
        src_obj = src_by_id[v["source_id"]]
        occ_by_key.setdefault(ck, []).append({
            "source_id": v["source_id"],
            "raw_path": v["target_key_path"],
            "value": v["value"],
            "value_digest": _value_digest(v["value"]),
            "precedence": src_obj["precedence"],
            "bound_kind": bkind,
            "is_nested": "/" in ck,
            "is_var": True,
        })

    if len(occ_by_key) > eff_policy["max_keys"]:
        raise MergeSpreadConflictFailure(f"distinct key count {len(occ_by_key)} exceeds max_keys={eff_policy['max_keys']}")

    # Deduplicate same-source same-key occurrences & flag silent duplicates inside one source
    derived_conflicts: dict[str, dict[str, Any]] = {}
    derived_ident_dups: dict[str, dict[str, Any]] = {}
    derived_uncontested_single: set[str] = set()
    derived_overwrites: list[tuple[str, str, str]] = []  # (ck, losing_src, winning_src)
    derived_weakenings: list[dict[str, Any]] = []
    derived_winners: dict[str, dict[str, Any]] = {}
    unresolved_ties: set[str] = set()

    for ck in sorted(occ_by_key.keys()):
        occs = occ_by_key[ck]
        # Check same-source duplicate key occurrence (non-var vs non-var)
        non_var_by_src: dict[str, int] = {}
        for o in occs:
            if not o["is_var"]:
                non_var_by_src[o["source_id"]] = non_var_by_src.get(o["source_id"], 0) + 1
        for sid, cnt in sorted(non_var_by_src.items()):
            if cnt > 1:
                refusals.append(f"duplicate_key_same_source:{sid}:{ck}")
                contradictions.append(f"duplicate_key_same_source:{sid}:{ck}:count={cnt}")

        # Pick winner STRICTLY by declared precedence (NEVER arrival order!)
        max_prec = max(o["precedence"] for o in occs)
        top_occs = [o for o in occs if o["precedence"] == max_prec]
        distinct_digests = sorted({o["value_digest"] for o in occs})
        top_digests = sorted({o["value_digest"] for o in top_occs})
        all_sources_sorted = sorted({o["source_id"] for o in occs})

        is_tie = len(top_digests) > 1
        if is_tie:
            unresolved_ties.add(ck)
            reasons.append(f"unresolved_precedence_tie:{ck}")

        # Deterministic representative winner (sorted by source_id, raw_path for tie stability)
        winner = sorted(top_occs, key=lambda o: (o["source_id"], o["raw_path"]))[0]
        derived_winners[ck] = winner

        if len(all_sources_sorted) == 1 and len(distinct_digests) == 1:
            derived_uncontested_single.add(ck)
        elif len(distinct_digests) == 1:
            # Identical value across >=2 sources: NOT conflict-inflated!
            derived_ident_dups[ck] = {
                "source_ids": all_sources_sorted,
                "value_digest": distinct_digests[0],
            }
        else:
            # Contested key: same key, different values across sources!
            losing_srcs = sorted({o["source_id"] for o in occs if o["source_id"] != winner["source_id"] or o["value_digest"] != winner["value_digest"]})
            derived_conflicts[ck] = {
                "winning_source_id": winner["source_id"],
                "winning_value_digest": winner["value_digest"],
                "losing_sources": losing_srcs,
                "is_tie": is_tie,
            }
            for ls in losing_srcs:
                if ls != winner["source_id"]:
                    derived_overwrites.append((ck, ls, winner["source_id"]))

        # Weakening check: compare winning value against every lower-or-equal source bound
        bkind = bound_key_specs_merged.get(ck, "none")
        if bkind != "none":
            for o in occs:
                if o is winner:
                    continue
                wk_kind = _check_weakening(
                    bkind, o["value"], winner["value"],
                    is_nested=bool(winner["is_nested"] or o["is_nested"]),
                    via_var=bool(winner["is_var"]),
                )
                if wk_kind is not None:
                    derived_weakenings.append({
                        "canonical_path": ck,
                        "weakening_kind": wk_kind,
                        "baseline_source_id": o["source_id"],
                        "override_source_id": winner["source_id"],
                    })

        # Prior precedence flip detection (policy change with winner flip enumerated!)
        if prior_precedence_map is not None and len(all_sources_sorted) >= 2:
            old_top = max((prior_precedence_map.get(o["source_id"], 0) for o in occs), default=0)
            if old_top > 0:
                old_top_occs = [o for o in occs if prior_precedence_map.get(o["source_id"], 0) == old_top]
                old_winner = sorted(old_top_occs, key=lambda o: (o["source_id"], o["raw_path"]))[0]
                if old_winner["source_id"] != winner["source_id"]:
                    winner_flips.append({
                        "canonical_path": ck,
                        "prior_winner": old_winner["source_id"],
                        "new_winner": winner["source_id"],
                    })

    if winner_flips:
        reasons.append("precedence_policy_change_winner_flip")

    # Cross-check supplied output_keys against derived union of input_keys
    out_by_key: dict[str, dict[str, Any]] = {}
    for ok in out_list:
        ck, anom = normalize_key_path(ok["canonical_path"])
        if anom:
            key_anomalies.extend([f"output:{ok['output_key_id']}:{a}" for a in anom])
            reasons.append("key_path_anomaly:output")
        if ck in out_by_key:
            refusals.append(f"duplicate_output_key:{ck}")
            contradictions.append(f"duplicate_output_key:{ck}")
            continue
        out_by_key[ck] = ok
        if ck not in derived_winners:
            refusals.append(f"undeclared_output_key:{ck}")
            contradictions.append(f"undeclared_output_key:{ck}")
            continue
        w = derived_winners[ck]
        if ck not in unresolved_ties and ok["winning_source_id"] != w["source_id"]:
            refusals.append(f"arrival_order_contradiction_refused:{ck}")
            contradictions.append(
                f"winner_mismatch:{ck}:claimed={ok['winning_source_id']}:derived={w['source_id']}"
            )
        if ok["value_digest"] != w["value_digest"]:
            refusals.append(f"output_value_digest_mismatch:{ck}")
            contradictions.append(f"output_value_digest_mismatch:{ck}")

    # Verify every flattened source entry has a matching input_key record (no silent inventory shrinking!)
    recorded_ik_pairs = {(ik["source_id"], normalize_key_path(ik["canonical_path"])[0]) for ik in in_list}
    for ck, occs in occ_by_key.items():
        for o in occs:
            if not o["is_var"] and (o["source_id"], ck) not in recorded_ik_pairs:
                refusals.append(f"unrecorded_input_key:{o['source_id']}:{ck}")
                contradictions.append(f"missing_input_key_record:{o['source_id']}:{ck}")

    # Account for every input key not in output_keys (must be explicitly dropped!)
    dropped_by_key: dict[str, dict[str, Any]] = {}
    for dr in dr_list:
        ck, _ = normalize_key_path(dr["canonical_path"])
        dropped_by_key[ck] = dr
        if dr["relabelled_merged"]:
            refusals.append(f"dropped_relabelled_merged:{ck}")
            contradictions.append(f"dropped_relabelled_merged:{ck}")
        if ck in out_by_key:
            refusals.append(f"dropped_key_present_in_output:{ck}")
            contradictions.append(f"dropped_key_present_in_output:{ck}")

    missing_from_output = sorted(set(derived_winners.keys()) - set(out_by_key.keys()) - set(dropped_by_key.keys()))
    for mk in missing_from_output:
        refusals.append(f"unaccounted_dropped_key:{mk}")
        contradictions.append(f"silent_drop:{mk}")

    # Cross-check provenance denominator (EXACT 1:1 with output_keys, ghost refused!)
    prv_by_key: dict[str, dict[str, Any]] = {}
    ghost_provenance_keys: list[str] = []
    for pr in prv_list:
        ck, anom = normalize_key_path(pr["canonical_path"])
        if anom:
            key_anomalies.extend([f"prov:{pr['provenance_id']}:{a}" for a in anom])
            reasons.append("key_path_anomaly:provenance")
        if pr["is_ghost"] or ck not in out_by_key:
            ghost_provenance_keys.append(ck)
            refusals.append(f"ghost_provenance_entry:{ck}")
            contradictions.append(f"ghost_provenance:{ck}")
            continue
        if ck in prv_by_key:
            refusals.append(f"duplicate_provenance_entry:{ck}")
            contradictions.append(f"duplicate_provenance_entry:{ck}")
            continue
        prv_by_key[ck] = pr
        ok = out_by_key[ck]
        if pr["winning_source_id"] != ok["winning_source_id"] or pr["winning_path"] != ok["winning_path"]:
            refusals.append(f"provenance_winner_mismatch:{ck}")
            contradictions.append(f"provenance_winner_mismatch:{ck}")
        if ck in derived_conflicts:
            exp_losers = set(derived_conflicts[ck]["losing_sources"]) - {ok["winning_source_id"]}
            got_losers = set(pr["losing_source_ids"])
            if not exp_losers.issubset(got_losers):
                refusals.append(f"missing_losing_source_in_provenance:{ck}")
                contradictions.append(f"missing_losing_source:{ck}:missing={sorted(exp_losers - got_losers)}")

    missing_provenance_keys = sorted(set(out_by_key.keys()) - set(prv_by_key.keys()))
    for mp in missing_provenance_keys:
        reasons.append(f"missing_provenance:{mp}")

    # Cross-check conflicts & identical duplicates (prevent reclassification!)
    cnf_by_key = {normalize_key_path(c["canonical_path"])[0]: c for c in cnf_list}
    idup_by_key = {normalize_key_path(i["canonical_path"])[0]: i for i in idup_list}

    for ck, c in cnf_by_key.items():
        if c["relabelled_identical"]:
            refusals.append(f"conflict_relabelled_identical:{ck}")
            contradictions.append(f"conflict_relabelled_identical:{ck}")
        if ck in derived_ident_dups and ck not in derived_conflicts:
            refusals.append(f"identical_duplicate_inflated_as_conflict:{ck}")
            contradictions.append(f"identical_as_conflict:{ck}")
    for ck in derived_conflicts:
        if ck not in cnf_by_key:
            refusals.append(f"unrecorded_conflict:{ck}")
            contradictions.append(f"missing_conflict_record:{ck}")
    for ck, _idu in idup_by_key.items():
        if ck in derived_conflicts:
            refusals.append(f"conflict_reclassified_as_identical:{ck}")
            contradictions.append(f"conflict_as_identical:{ck}")

    # Cross-check overwritten keys
    recorded_ow_keys = {(normalize_key_path(o["canonical_path"])[0], o["losing_source_id"]) for o in ow_list}
    for ck, ls, _ in derived_overwrites:
        if (ck, ls) not in recorded_ow_keys:
            refusals.append(f"unrecorded_overwrite:{ck}:{ls}")
            contradictions.append(f"missing_overwrite_record:{ck}:{ls}")

    # Cross-check weakening records & flag every derived weakening
    if derived_weakenings:
        refusals.append("policy_bound_weakening_detected")
        for dw in derived_weakenings:
            contradictions.append(
                f"weakening:{dw['weakening_kind']}:{dw['canonical_path']}:{dw['baseline_source_id']}->{dw['override_source_id']}"
            )
    if wk_list:
        refusals.append("weakening_record_present")
        for wr in wk_list:
            if wr["weakening_kind"] not in CANONICAL_WEAKENING_KINDS:
                reasons.append(f"unknown_weakening_kind:{wr['weakening_id']}")

    # Check empty conflict/overwrite/weakening claims against derived counts
    if inv_rec is not None:
        if inv_rec["zero_conflicts_expected"] and derived_conflicts:
            refusals.append("zero_conflicts_claim_contradicted")
            contradictions.append("zero_conflicts_claim_contradicted")
        if inv_rec["zero_overwrites_expected"] and derived_overwrites:
            refusals.append("zero_overwrites_claim_contradicted")
            contradictions.append("zero_overwrites_claim_contradicted")
        if inv_rec["zero_weakenings_expected"] and (derived_weakenings or wk_list):
            refusals.append("zero_weakenings_claim_contradicted")
            contradictions.append("zero_weakenings_claim_contradicted")
        if inv_rec["zero_dropped_expected"] and (dr_list or missing_from_output):
            refusals.append("zero_dropped_claim_contradicted")
            contradictions.append("zero_dropped_claim_contradicted")
        if inv_rec["zero_unknown_sources_expected"] and (unk_list or unsupported_sources):
            refusals.append("zero_unknown_sources_claim_contradicted")
            contradictions.append("zero_unknown_sources_claim_contradicted")

    # Unknown sources check
    if unk_list or unsupported_sources:
        reasons.append("unknown_or_unsupported_source_present")

    # Favourable claim label vs contradictory shape
    has_fav_claim = _is_favourable_claim(safe_label) or (
        inv_rec is not None and _is_favourable_claim(str(inv_rec["inventory_label"]))
    )

    # Derived reconciled denominator
    multi_source_key_count = len(derived_conflicts) + len(derived_ident_dups)
    total_distinct_key_count = len(derived_winners)
    denominator = {
        "source_count": len(src_list),
        "bound_source_count": len(src_by_id),
        "bound_variable_count": len(var_list),
        "input_key_record_count": len(in_list),
        "total_distinct_key_count": total_distinct_key_count,
        "output_key_count": len(out_by_key),
        "conflict_key_count": len(derived_conflicts),
        "identical_duplicate_key_count": len(derived_ident_dups),
        "uncontested_single_source_key_count": len(derived_uncontested_single),
        "multi_source_key_count": multi_source_key_count,
        "overwritten_key_count": len(ow_list),
        "derived_overwrite_count": len(derived_overwrites),
        "dropped_key_count": len(dropped_by_key),
        "unaccounted_drop_count": len(missing_from_output),
        "weakening_count": len(derived_weakenings),
        "provenance_entry_count": len(prv_by_key),
        "missing_provenance_count": len(missing_provenance_keys),
        "ghost_provenance_count": len(ghost_provenance_keys),
        "precedence_level_count": len(pl_list),
        "unknown_source_count": len(unsupported_sources | {u["source_id"] for u in unk_list}),
        "stale_or_missing_var_count": len(stale_or_missing_vars),
        "unresolved_tie_count": len(unresolved_ties),
        "winner_flip_count": len(winner_flips),
        "redacted_secret_count": redacted_secret_count,
        "duplicate_padding_count": dup_padding,
        "key_anomaly_count": len(key_anomalies),
    }

    # Verdict derivation (strictly shape-driven!)
    refusals_s = sorted(set(refusals))
    reasons_s = sorted(set(reasons))
    contradictions_s = sorted(set(contradictions))

    if refusals_s or contradictions_s or derived_weakenings:
        verdict = "blocked_merge_violation"
    elif (
        inv_rec is None
        or not src_list
        or total_distinct_key_count == 0
        or unsupported_sources
        or unk_list
        or stale_or_missing_vars
        or missing_provenance_keys
        or unresolved_ties
        or zero_key_sources
        or key_anomalies
        or winner_flips
        or any(r.startswith(("non_affirmed_", "stale_record:", "missing_", "ambiguous_spread")) for r in reasons_s)
    ):
        verdict = "partial_merge_coverage"
    elif derived_conflicts:
        verdict = "merge_complete_with_conflicts_resolved"
    else:
        verdict = "merge_complete_verified"

    if has_fav_claim and verdict not in _COMPLETE_VERDICTS:
        contradictions_s = sorted(set(contradictions_s) | {"favourable_label_contradicts_merge_shape"})

    # Shared whole-record binding guard on complete verdicts
    guard_ok = True
    guard_findings: list[dict[str, str]] = []
    if verdict in _COMPLETE_VERDICTS and "merge_spread_conflict" in _RBG_CONTRACTS:
        contract = _RBG_CONTRACTS["merge_spread_conflict"]
        rec_bundle = {
            "inventory": inv_rec,
            "sources": src_list,
            "output_keys": out_list,
            "provenance_entries": prv_list,
            "precedence_levels": pl_list,
        }
        gres = _rbg_verify(contract, rec_bundle, inventory=inv_rec, as_of_utc=as_of_utc)
        gv, gfs = _rbg_guard_complete(
            surface="merge_spread_conflict",
            candidate_verdict=verdict,
            complete_verdicts=_COMPLETE_VERDICTS,
            binding_result=gres,
            expected_input_digest=gres.input_digest,
            unknown_verdict="partial_merge_coverage",
            polarity_unknown_verdict="partial_merge_coverage",
            blocked_verdict="blocked_merge_violation",
        )
        if gfs:
            guard_ok = False
            guard_findings = [f.as_dict() for f in gfs]
            verdict = gv
            reasons_s = sorted(set(reasons_s) | {"record_binding_guard_demoted"})

    no_conflict_in_scope = bool(
        verdict == "merge_complete_verified" and len(derived_conflicts) == 0 and total_distinct_key_count > 0
    )

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "merge_run_id": run_id,
        "as_of_utc": as_of_utc,
        "declared_label": safe_label,
        "declared_scope": declared_scope,
        "verdict": verdict,
        "complete": verdict in _COMPLETE_VERDICTS,
        "no_conflict_in_merged_scope": no_conflict_in_scope,
        "absence_claimable": False,
        "precedence_digest": current_prec_digest,
        "resolution_rule": eff_policy["resolution_rule"],
        "denominator": denominator,
        "winner_flips": winner_flips,
        "refusals": refusals_s,
        "reasons": reasons_s,
        "contradictions": contradictions_s,
        "key_anomalies": sorted(set(key_anomalies)),
        "guard_ok": guard_ok,
        "guard_findings": guard_findings,
        "offline_records_only": True,
        "live_merge_executed": False,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "de_scoped_formats": sorted(NON_STDLIB_DESCOPED_FORMATS),
    }
    report["report_seal"] = compute_report_seal(report)
    return report


# ---------------------------------------------------------------------------
# Verification, projections, and KG export
# ---------------------------------------------------------------------------


def verify_merge_spread_conflict_report(
    report: Mapping[str, Any],
    *,
    source_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify tamper-evident seal and (when source_kwargs given) re-derive from raw sources."""
    if not isinstance(report, Mapping):
        raise MergeSpreadConflictFailure("report must be a mapping")
    if report.get("schema") != REPORT_SCHEMA:
        raise MergeSpreadConflictFailure(f"report.schema must be {REPORT_SCHEMA}")
    if "report_seal" not in report or type(report["report_seal"]) is not str:
        raise MergeSpreadConflictFailure("report missing report_seal")
    if report.get("absence_claimable") is not False:
        raise MergeSpreadConflictFailure("report.absence_claimable must be strictly False")
    expected_seal = compute_report_seal(report)
    if report["report_seal"] != expected_seal:
        raise MergeSpreadConflictFailure("report_seal mismatch (forged or tampered report)")

    denom = report.get("denominator")
    if not isinstance(denom, Mapping):
        raise MergeSpreadConflictFailure("report.denominator must be a mapping")
    c_cnt = denom.get("conflict_key_count")
    i_cnt = denom.get("identical_duplicate_key_count")
    m_cnt = denom.get("multi_source_key_count")
    if any(type(x) is not int or x < 0 for x in (c_cnt, i_cnt, m_cnt)):
        raise MergeSpreadConflictFailure("report denominator counts must be non-negative strict ints")
    if m_cnt != c_cnt + i_cnt:
        raise MergeSpreadConflictFailure("report denominator multi_source_key_count mismatch")
    if report.get("no_conflict_in_merged_scope") is True and c_cnt != 0:
        raise MergeSpreadConflictFailure("report claims no_conflict_in_merged_scope with conflict_key_count > 0")
    if report.get("complete") is True:
        if denom.get("weakening_count", 0) != 0:
            raise MergeSpreadConflictFailure("report claims complete with weakening_count > 0")
        if denom.get("missing_provenance_count", 0) != 0 or denom.get("ghost_provenance_count", 0) != 0:
            raise MergeSpreadConflictFailure("report claims complete with provenance gap or ghost")
        if denom.get("unaccounted_drop_count", 0) != 0 or denom.get("unresolved_tie_count", 0) != 0:
            raise MergeSpreadConflictFailure("report claims complete with unaccounted drop or unresolved tie")
        if denom.get("output_key_count", 0) != denom.get("provenance_entry_count", -1):
            raise MergeSpreadConflictFailure("report claims complete with provenance_entry_count != output_key_count")
        if report.get("verdict") == "merge_complete_verified" and c_cnt != 0:
            raise MergeSpreadConflictFailure("report claims merge_complete_verified with conflict_key_count > 0")

    if source_kwargs is not None:
        fresh = evaluate_merge_spread_conflict(**dict(source_kwargs))
        if fresh["report_seal"] != report["report_seal"]:
            raise MergeSpreadConflictFailure("rederivation_mismatch: supplied report disagrees with raw sources")
        return {
            "verified": True,
            "verification_mode": "source_rederived",
            "source_binding_verified": True,
            "verdict": fresh["verdict"],
            "absence_claimable": False,
        }

    return {
        "verified": True,
        "verification_mode": "seal_and_shape_only_not_source_rederived",
        "source_binding_verified": False,
        "verdict": report["verdict"],
        "absence_claimable": False,
    }


def _verified_for_projection(
    report: Mapping[str, Any],
    *,
    source_kwargs: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    ver = verify_merge_spread_conflict_report(report, source_kwargs=source_kwargs)
    return dict(report), ver


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    source_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    rep, ver = _verified_for_projection(report, source_kwargs=source_kwargs)
    d = rep["denominator"]
    return {
        "surface": "portal_hub",
        "merge_run_id": rep["merge_run_id"],
        "verdict": rep["verdict"],
        "complete": rep["complete"],
        "no_conflict_in_merged_scope": rep["no_conflict_in_merged_scope"],
        "source_count": d["source_count"],
        "output_key_count": d["output_key_count"],
        "conflict_key_count": d["conflict_key_count"],
        "identical_duplicate_key_count": d["identical_duplicate_key_count"],
        "weakening_count": d["weakening_count"],
        "redacted_secret_count": d["redacted_secret_count"],
        "verification_mode": ver["verification_mode"],
        "source_binding_verified": ver["source_binding_verified"],
        "absence_claimable": False,
    }


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    source_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    rep, ver = _verified_for_projection(report, source_kwargs=source_kwargs)
    d = rep["denominator"]
    return {
        "surface": "model_gateway",
        "merge_run_id": rep["merge_run_id"],
        "verdict": rep["verdict"],
        "declared_source_count": d["source_count"],
        "output_key_count": d["output_key_count"],
        "provenance_entry_count": d["provenance_entry_count"],
        "conflict_key_count": d["conflict_key_count"],
        "unknown_source_count": d["unknown_source_count"],
        "verification_mode": ver["verification_mode"],
        "source_binding_verified": ver["source_binding_verified"],
        "absence_claimable": False,
    }


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    source_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    rep, ver = _verified_for_projection(report, source_kwargs=source_kwargs)
    d = rep["denominator"]
    safe_no_weakening = bool(
        rep["complete"]
        and d["weakening_count"] == 0
        and d["missing_provenance_count"] == 0
        and d["ghost_provenance_count"] == 0
        and d["unresolved_tie_count"] == 0
        and d["unaccounted_drop_count"] == 0
    )
    return {
        "surface": "policy_compile",
        "merge_run_id": rep["merge_run_id"],
        "verdict": rep["verdict"],
        "merge_policy_safe": safe_no_weakening,
        "weakening_count": d["weakening_count"],
        "precedence_digest": rep["precedence_digest"],
        "verification_mode": ver["verification_mode"],
        "source_binding_verified": ver["source_binding_verified"],
        "absence_claimable": False,
    }


def export_msc_kg_triples(
    report: Mapping[str, Any],
    *,
    source_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + re-derive before projecting merge provenance counts/verdicts verbatim to KG."""
    rep, ver = _verified_for_projection(report, source_kwargs=source_kwargs)
    subj = f"urn:harnesses:msc:{rep['merge_run_id']}"
    d = rep["denominator"]
    triples: list[dict[str, str]] = [
        {"subject": subj, "predicate": "msc_verdict", "object": str(rep["verdict"])},
        {"subject": subj, "predicate": "msc_complete", "object": "true" if rep["complete"] else "false"},
        {"subject": subj, "predicate": "msc_no_conflict_in_merged_scope", "object": "true" if rep["no_conflict_in_merged_scope"] else "false"},
        {"subject": subj, "predicate": "msc_absence_claimable", "object": "false"},
        {"subject": subj, "predicate": "msc_precedence_digest", "object": str(rep["precedence_digest"])},
        {"subject": subj, "predicate": "msc_resolution_rule", "object": str(rep["resolution_rule"])},
        {"subject": subj, "predicate": "msc_source_count", "object": str(d["source_count"])},
        {"subject": subj, "predicate": "msc_output_key_count", "object": str(d["output_key_count"])},
        {"subject": subj, "predicate": "msc_conflict_key_count", "object": str(d["conflict_key_count"])},
        {"subject": subj, "predicate": "msc_identical_duplicate_key_count", "object": str(d["identical_duplicate_key_count"])},
        {"subject": subj, "predicate": "msc_weakening_count", "object": str(d["weakening_count"])},
        {"subject": subj, "predicate": "msc_provenance_entry_count", "object": str(d["provenance_entry_count"])},
        {"subject": subj, "predicate": "msc_dropped_key_count", "object": str(d["dropped_key_count"])},
        {"subject": subj, "predicate": "msc_unknown_source_count", "object": str(d["unknown_source_count"])},
        {"subject": subj, "predicate": "msc_redacted_secret_count", "object": str(d["redacted_secret_count"])},
        {"subject": subj, "predicate": "msc_verification_mode", "object": ver["verification_mode"]},
    ]
    return {
        "schema": KG_SCHEMA,
        "merge_run_id": rep["merge_run_id"],
        "verification_mode": ver["verification_mode"],
        "source_binding_verified": ver["source_binding_verified"],
        "absence_claimable": False,
        "triple_count": len(triples),
        "triples": triples,
    }
