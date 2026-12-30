"""Dasel #5: Scalar type fidelity audit (ambiguous scalars stay ambiguous).

Pure-stdlib offline evaluator that enforces exact format-aware scalar typing,
preserves ambiguous lexemes as string/unknown instead of silently coercing on
ingest, requires declared schemas for any CSV/INI/XML string inference (and
labels inferred values ``inferred`` — never ``declared``), reports IEEE-754
float53 / decimal / overflow / NaN / Infinity / datetime-timezone precision
loss honestly, and reconciles 12 declared inventories against derived counts.

Zero Go binaries, zero third-party parsers, zero ``eval``/``exec``. YAML, HCL,
and KDL have no stdlib parser and stay de-scoped as ``unknown_unsupported_format``
(never regex-parsed). ``absence_claimable: False`` on every record, verdict,
projection, and KG triple.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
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
from .unified_selector import (
    NON_STDLIB_DESCOPED_FORMATS,
    STDLIB_FORMATS,
)

# ---------------------------------------------------------------------------
# Schemas, constants, closed enums
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.stf_policy/1"
INVENTORY_SCHEMA = "compose_core.stf_inventory/1"
SCALAR_SCHEMA = "compose_core.stf_scalar/1"
RAW_LEXEME_SCHEMA = "compose_core.stf_raw_lexeme/1"
DECLARED_FORMAT_SCHEMA = "compose_core.stf_declared_format/1"
DERIVED_TYPE_SCHEMA = "compose_core.stf_derived_type/1"
DERIVATION_RULE_SCHEMA = "compose_core.stf_derivation_rule/1"
AMBIGUOUS_LEXEME_SCHEMA = "compose_core.stf_ambiguous_lexeme/1"
INFERRED_VALUE_SCHEMA = "compose_core.stf_inferred_value/1"
SCHEMA_RECORD_SCHEMA = "compose_core.stf_schema/1"
PRECISION_LOSS_SCHEMA = "compose_core.stf_precision_loss/1"
DATETIME_SCHEMA = "compose_core.stf_datetime/1"
CONTRADICTION_SCHEMA = "compose_core.stf_contradiction/1"
UNKNOWN_TYPE_SCHEMA = "compose_core.stf_unknown_type/1"
REPORT_SCHEMA = "compose_core.stf_report/1"
KG_SCHEMA = "compose_core.stf_kg_triples/1"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "dasel_go_binary",
    "yaml_hcl_kdl_parsers",
    "live_scalar_ingest_runtime",
)

CANONICAL_SCALAR_TYPES: frozenset[str] = frozenset(
    {"string", "int", "float", "decimal", "bool", "null", "missing", "date", "time", "datetime", "timestamp", "unknown"}
)
CANONICAL_CLASSIFICATIONS: frozenset[str] = frozenset(
    {"unambiguously_typed", "ambiguous_preserved", "schema_inferred_labelled", "precision_lossy", "unknown"}
)
CANONICAL_ORIGINS: frozenset[str] = frozenset({"declared", "inferred", "preserved", "unknown"})
CANONICAL_DERIVATION_RULES: frozenset[str] = frozenset(
    {
        "json_spec_exact",
        "toml_spec_exact",
        "csv_string_preserved",
        "xml_string_preserved",
        "ini_string_preserved",
        "schema_declared_inference",
        "ambiguous_preserved_string",
        "whitespace_trimmed_declared",
        "precision_loss_flagged",
        "format_unsupported_unknown",
        "special_float_explicit",
        "null_spelling_distinguished",
        "datetime_tz_checked",
        "unicode_preserved_ambiguous",
        "unknown_rule",
    }
)
ALLOWED_TRIM_RULES: frozenset[str] = frozenset({"strip_ascii_ws", "strip_unicode_ws"})
_ASCII_WS_CHARS: frozenset[str] = frozenset({" ", "\t", "\r", "\n", "\v", "\f"})
STRING_ONLY_FORMATS: frozenset[str] = frozenset({"csv", "xml", "ini"})
FLOAT53_MAX: int = (1 << 53) - 1  # 9007199254740991
INT64_MAX: int = (1 << 63) - 1
INT64_MIN: int = -(1 << 63)
MAX_RECORD_AGE_SECONDS_CAP: int = 86400 * 365 * 5
MAX_SCALAR_COUNT_CAP: int = 100000

DEFAULT_POLICY: dict[str, Any] = {
    "min_scalar_count": 1,
    "require_schema_for_inference": True,
    "allow_silent_coercion": False,
    "allow_lossy_rounding": False,
    "allow_ambiguous_bound": False,
    "max_record_age_seconds": 86400 * 30,
}

_POLICY_ALLOWED_KEYS: frozenset[str] = frozenset({"schema", *DEFAULT_POLICY.keys()})
_UNSAFE_POLICY_KEY_RE = re.compile(r"^(?:skip|trust|ignore|disable|bypass|allow_unsafe|force|override)", re.IGNORECASE)
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:[Zz]|[+-]\d{2}:\d{2})$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DT_NAIVE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?$")
_TOML_LOCAL_TIME_RE = re.compile(r"^\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?$")
_TOML_OFFSET_DT_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})[Tt ](\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?)([Zz]|[+-](\d{2}):(\d{2}))$"
)
_TOML_LOCAL_DT_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[Tt ](\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?)$")
_TOML_DEC_INT_RE = re.compile(r"^[+-]?(?:0|[1-9](?:_?[0-9])*)$")
_TOML_HEX_INT_RE = re.compile(r"^0x[0-9a-fA-F](?:_?[0-9a-fA-F])*$")
_TOML_OCT_INT_RE = re.compile(r"^0o[0-7](?:_?[0-7])*$")
_TOML_BIN_INT_RE = re.compile(r"^0b[01](?:_?[01])*$")
_TOML_FLOAT_RE = re.compile(
    r"^[+-]?(?:0|[1-9](?:_?[0-9])*)(?:\.[0-9](?:_?[0-9])*(?:[eE][+-]?[0-9](?:_?[0-9])*)?|[eE][+-]?[0-9](?:_?[0-9])*)$"
)
_TOML_UNDERSCORE_BAD_NUM_RE = re.compile(
    r"^[+-]?(?:0[xXoObB][_0-9a-fA-F]*|\d[_0-9]*(?:\.[_0-9]*)?(?:[eE][+-]?[_0-9]*)?|_[0-9_]+(?:\.[0-9_]*)?)$"
)
_TOML_SIGNED_RADIX_RE = re.compile(r"^[+-]0[xXoObB][0-9a-fA-F_]+$")
_TOML_SPECIAL_FLOAT_CANONICAL: frozenset[str] = frozenset({"inf", "+inf", "-inf", "nan", "+nan", "-nan"})
_TOML_SPECIAL_FLOAT_NON_CANON_RE = re.compile(r"^[+-]?(?:\.?(?:inf|infinity|nan))$", re.IGNORECASE)
_INTERNAL_WS_NUMERIC_RE = re.compile(
    r"^(?:[+-]\s+\d[\d._eE+\-\s]*|\d[\d_]*\s+[eE][+-]?\s*\d[\d_]*|\d[\d_]*[eE]\s+[+-]?\s*\d[\d_]*|\d[\d_]*[eE][+-]\s+\d[\d_]*|\d[\d_]*\.\s+\d[\d_]*|\d[\d_]*\s+\.\d[\d_]*|\d[\d_]*_\s+\d[\d_]*|\d[\d_]*\s+_\d[\d_]*)$"
)
_HEX_RE = re.compile(r"^[+-]?0[xX][0-9a-fA-F_]+$")
_OCT_RE = re.compile(r"^[+-]?0[oO][0-7_]+$")
_BIN_RE = re.compile(r"^[+-]?0[bB][01_]+$")
_LEADING_ZERO_INT_RE = re.compile(r"^[+-]?0\d+$")
_PLAIN_INT_RE = re.compile(r"^(?:0|-?[1-9]\d*)$")
_PLUS_INT_RE = re.compile(r"^\+\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+|\d+(?:\.\d+)?[eE][+-]?\d+)$")
_SCI_RE = re.compile(r"[eE][+-]?\d+$")
_THOUSANDS_RE = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?$")
_CURRENCY_PCT_RE = re.compile(r"^(?:[$€£¥]\s*\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s*%)$")
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.\-]+)?$")
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_IPV4_RE = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$")
_PHONE_RE = re.compile(r"^\+?\d[\d\s\-()]{6,}\d$")
_ESCAPED_UNIT_RE = re.compile(r"(?:\\u[0-9a-fA-F]{4}|\\x[0-9a-fA-F]{2}|&#(?:x[0-9a-fA-F]+|\d+);)")
_ZERO_WIDTH_CHARS: frozenset[str] = frozenset({"\u200b", "\u200c", "\u200d", "\ufeff", "\u00a0", "\u202f", "\u2060"})
_UNICODE_MINUS_CHARS: frozenset[str] = frozenset({"\u2212", "\u2013", "\u2014", "\ufe63", "\uff0d"})

_BOOL_SPELLINGS: frozenset[str] = frozenset({"true", "false", "yes", "no", "on", "off", "y", "n", "t", "f"})
_NULL_SPELLINGS: frozenset[str] = frozenset({"null", "none", "nil", "~", "n/a"})
_SPECIAL_FLOAT_SPELLINGS: frozenset[str] = frozenset(
    {
        "nan", "+nan", "-nan", ".nan", "+.nan", "-.nan",
        "inf", "+inf", "-inf", ".inf", "+.inf", "-.inf",
        "infinity", "+infinity", "-infinity", ".infinity", "+.infinity", "-.infinity",
    }
)

_STF_EXTRA_AFFIRMED_TERMS: tuple[str, ...] = (
    "scalar", "scalars", "type", "types", "typed", "fidelity", "exact", "lexeme",
    "lexemes", "format", "formats", "schema", "inferred", "inference", "declared",
    "rule", "rules", "derivation", "derived", "ambiguous", "ambiguity", "preserved",
    "precision", "lossy", "loss", "datetime", "timezone", "bound", "bounds",
    "policy", "reconciled", "zero", "complete", "faithful", "clean", "consistent",
    "json", "toml", "csv", "xml", "ini", "string", "int", "integer", "float",
    "decimal", "bool", "boolean", "null", "missing", "date", "timestamp",
    "contradiction", "unknown", "unambiguous", "unambiguously", "under", "labelled",
    "labeled", "checked", "check", "verified", "explicit", "explicitly", "audit",
    "audited", "value", "values", "record", "records", "field", "fields",
)

_INV_PAIRS: tuple[tuple[str, str], ...] = (
    ("expected_scalar_ids", "declared_scalar_count"),
    ("expected_raw_lexeme_ids", "declared_raw_lexeme_count"),
    ("expected_declared_format_ids", "declared_format_count"),
    ("expected_derived_type_ids", "declared_derived_type_count"),
    ("expected_derivation_rule_ids", "declared_derivation_rule_count"),
    ("expected_ambiguous_lexeme_ids", "declared_ambiguous_lexeme_count"),
    ("expected_inferred_value_ids", "declared_inferred_value_count"),
    ("expected_schema_ids", "declared_schema_count"),
    ("expected_precision_loss_ids", "declared_precision_loss_count"),
    ("expected_datetime_ids", "declared_datetime_count"),
    ("expected_contradiction_ids", "declared_contradiction_count"),
    ("expected_unknown_type_ids", "declared_unknown_type_count"),
)

_INV_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "inventory_id", "audit_run_id", "inventory_label", "recorded_at_utc",
        "zero_ambiguous_expected", "zero_lossy_expected", "zero_unknown_expected", "zero_contradictions_expected",
        "inventory_seal",
        *(k for pair in _INV_PAIRS for k in pair),
    }
)
_SCALAR_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema", "scalar_id", "audit_run_id", "path", "label", "raw_lexeme",
        "declared_format", "derived_type", "derivation_rule", "classification",
        "origin", "is_bound_field", "schema_id", "is_missing", "float_roundtrip",
        "trim_rule", "rationale_text", "claimed_label", "recorded_at_utc", "scalar_seal",
    }
)
_RAW_LEXEME_ALLOWED_KEYS: frozenset[str] = frozenset(
    {"schema", "lexeme_id", "audit_run_id", "scalar_id", "raw_lexeme", "null_spelling_kind", "recorded_at_utc", "lexeme_seal"}
)
_DECL_FMT_ALLOWED_KEYS: frozenset[str] = frozenset(
    {"schema", "format_record_id", "audit_run_id", "scalar_id", "format_name", "is_stdlib", "recorded_at_utc", "format_seal"}
)
_DERIVED_TYPE_ALLOWED_KEYS: frozenset[str] = frozenset(
    {"schema", "type_record_id", "audit_run_id", "scalar_id", "derived_type", "classification", "recorded_at_utc", "type_seal"}
)
_RULE_ALLOWED_KEYS: frozenset[str] = frozenset(
    {"schema", "rule_record_id", "audit_run_id", "scalar_id", "derivation_rule", "recorded_at_utc", "rule_seal"}
)
_AMBIG_ALLOWED_KEYS: frozenset[str] = frozenset(
    {"schema", "ambiguous_id", "audit_run_id", "scalar_id", "reason_code", "preserved_as", "recorded_at_utc", "ambiguous_seal"}
)
_INFERRED_ALLOWED_KEYS: frozenset[str] = frozenset(
    {"schema", "inferred_id", "audit_run_id", "scalar_id", "schema_id", "origin", "derivation_rule", "recorded_at_utc", "inferred_seal"}
)
_SCHEMA_ALLOWED_KEYS: frozenset[str] = frozenset(
    {"schema", "schema_id", "audit_run_id", "declared_format", "field_path", "target_type", "derivation_rule", "recorded_at_utc", "schema_seal"}
)
_LOSS_ALLOWED_KEYS: frozenset[str] = frozenset(
    {"schema", "loss_id", "audit_run_id", "scalar_id", "loss_kind", "path", "recorded_at_utc", "loss_seal"}
)
_DT_ALLOWED_KEYS: frozenset[str] = frozenset(
    {"schema", "datetime_id", "audit_run_id", "scalar_id", "has_timezone", "valid_calendar", "precision_kind", "recorded_at_utc", "datetime_seal"}
)
_CONTRA_ALLOWED_KEYS: frozenset[str] = frozenset(
    {"schema", "contradiction_id", "audit_run_id", "scalar_id", "reason_code", "detail", "recorded_at_utc", "contradiction_seal"}
)
_UNK_ALLOWED_KEYS: frozenset[str] = frozenset(
    {"schema", "unknown_type_id", "audit_run_id", "scalar_id", "reason_code", "recorded_at_utc", "unknown_seal"}
)

_FAV_CLAIM_RE = re.compile(
    r"\b(?:complete|faithful|exact|lossless|clean|all[_\s]+typed|zero[_\s]+ambiguous|zero[_\s]+loss|verified|unambiguous)\b",
    re.IGNORECASE,
)


class ScalarTypeFidelityFailure(ValueError):
    """Raised on malformed input, policy floor violations, seal forgery, or bad KG export."""


# ---------------------------------------------------------------------------
# Canonical JSON, seals, strict helpers
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _seal(prefix: str, body: Mapping[str, Any], exclude_key: str) -> str:
    clean = {k: v for k, v in body.items() if k != exclude_key}
    digest = hashlib.sha256(_canonical_json(clean).encode("utf-8")).hexdigest()
    return f"{prefix}:{digest}"


def compute_inventory_seal(rec: Mapping[str, Any]) -> str:
    return _seal("stfi", rec, "inventory_seal")


def compute_scalar_seal(rec: Mapping[str, Any]) -> str:
    return _seal("stfs", rec, "scalar_seal")


def compute_raw_lexeme_seal(rec: Mapping[str, Any]) -> str:
    return _seal("stfl", rec, "lexeme_seal")


def compute_declared_format_seal(rec: Mapping[str, Any]) -> str:
    return _seal("stff", rec, "format_seal")


def compute_derived_type_seal(rec: Mapping[str, Any]) -> str:
    return _seal("stft", rec, "type_seal")


def compute_derivation_rule_seal(rec: Mapping[str, Any]) -> str:
    return _seal("stfrl", rec, "rule_seal")


def compute_ambiguous_lexeme_seal(rec: Mapping[str, Any]) -> str:
    return _seal("stfa", rec, "ambiguous_seal")


def compute_inferred_value_seal(rec: Mapping[str, Any]) -> str:
    return _seal("stfin", rec, "inferred_seal")


def compute_schema_seal(rec: Mapping[str, Any]) -> str:
    return _seal("stfsc", rec, "schema_seal")


def compute_precision_loss_seal(rec: Mapping[str, Any]) -> str:
    return _seal("stfpl", rec, "loss_seal")


def compute_datetime_seal(rec: Mapping[str, Any]) -> str:
    return _seal("stfdt", rec, "datetime_seal")


def compute_contradiction_seal(rec: Mapping[str, Any]) -> str:
    return _seal("stfc", rec, "contradiction_seal")


def compute_unknown_type_seal(rec: Mapping[str, Any]) -> str:
    return _seal("stfu", rec, "unknown_seal")


def compute_report_seal(report: Mapping[str, Any]) -> str:
    return _seal("stfr", report, "report_seal")


def _require_mapping(val: Any, ctx: str) -> Mapping[str, Any]:
    if not isinstance(val, Mapping):
        raise ScalarTypeFidelityFailure(f"{ctx} must be a mapping")
    return val


def _require_str(val: Any, ctx: str, *, max_len: int = 512, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise ScalarTypeFidelityFailure(f"{ctx} must be a string (got {type(val).__name__})")
    if not allow_empty and not val.strip():
        raise ScalarTypeFidelityFailure(f"{ctx} must be non-empty")
    if len(val) > max_len:
        raise ScalarTypeFidelityFailure(f"{ctx} exceeds max_len={max_len}")
    return val


def _require_opt_str(val: Any, ctx: str, *, max_len: int = 512, allow_empty: bool = True) -> str | None:
    if val is None:
        return None
    return _require_str(val, ctx, max_len=max_len, allow_empty=allow_empty)


def _require_bool(val: Any, ctx: str) -> bool:
    if type(val) is not bool:
        raise ScalarTypeFidelityFailure(f"{ctx} must be strictly bool (got {type(val).__name__})")
    return val


def _require_int_strict(val: Any, ctx: str, *, min_val: int = 0, max_val: int = MAX_SCALAR_COUNT_CAP) -> int:
    if type(val) is not int:
        raise ScalarTypeFidelityFailure(f"{ctx} must be strictly int (got {type(val).__name__})")
    if val < min_val or val > max_val:
        raise ScalarTypeFidelityFailure(f"{ctx} out of bounds [{min_val}, {max_val}]: {val}")
    return val


def _parse_iso_utc(raw: str, ctx: str) -> datetime:
    s = raw.strip()
    if not _ISO_UTC_RE.match(s):
        raise ScalarTypeFidelityFailure(f"{ctx} must be strict ISO-8601 with timezone: {raw!r}")
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    if " " in s:
        s = s.replace(" ", "T", 1)
    if "t" in s:
        s = s.replace("t", "T", 1)
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise ScalarTypeFidelityFailure(f"{ctx} invalid calendar timestamp: {raw!r}") from exc
    if dt.tzinfo is None:
        raise ScalarTypeFidelityFailure(f"{ctx} missing timezone")
    return dt.astimezone(timezone.utc)


def _check_allowed_keys(rec: Mapping[str, Any], allowed: frozenset[str], ctx: str) -> None:
    for k in rec:
        if type(k) is not str:
            raise ScalarTypeFidelityFailure(f"{ctx} contains non-string key")
        if k not in allowed:
            raise ScalarTypeFidelityFailure(f"{ctx} contains unknown/disallowed key: {k!r}")


def _scan_text(text: str, ctx: str) -> None:
    if _shared_scan_secret_shapes(text):
        raise ScalarTypeFidelityFailure(f"Secret-shaped content refused in {ctx}")


def _normalize_dedup_key(raw: str) -> str:
    """Normalize Unicode/case/ws/quotes strictly for duplicate detection (never coercion!)."""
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
# Policy validation (strict types, floors cannot weaken, unknown keys block)
# ---------------------------------------------------------------------------


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    if policy is None:
        return dict(DEFAULT_POLICY)
    p = _require_mapping(policy, "policy")
    for k in p:
        if type(k) is not str:
            raise ScalarTypeFidelityFailure("policy key must be string")
        if _UNSAFE_POLICY_KEY_RE.match(k):
            raise ScalarTypeFidelityFailure(f"Policy weakening/skip/trust key blocked: {k!r}")
        if k not in _POLICY_ALLOWED_KEYS:
            raise ScalarTypeFidelityFailure(f"Unknown policy key blocked: {k!r}")
    if "schema" in p and p["schema"] != POLICY_SCHEMA:
        raise ScalarTypeFidelityFailure(f"policy.schema must be {POLICY_SCHEMA}")
    eff = dict(DEFAULT_POLICY)
    if "min_scalar_count" in p:
        v = p["min_scalar_count"]
        if v is None:
            eff["min_scalar_count"] = DEFAULT_POLICY["min_scalar_count"]
        else:
            eff["min_scalar_count"] = _require_int_strict(v, "policy.min_scalar_count", min_val=1, max_val=MAX_SCALAR_COUNT_CAP)
    for bkey, required_val in (
        ("require_schema_for_inference", True),
        ("allow_silent_coercion", False),
        ("allow_lossy_rounding", False),
        ("allow_ambiguous_bound", False),
    ):
        if bkey in p:
            bv = p[bkey]
            if bv is None:
                eff[bkey] = required_val
            else:
                bv_strict = _require_bool(bv, f"policy.{bkey}")
                if bv_strict is not required_val:
                    raise ScalarTypeFidelityFailure(f"Policy floor violation: {bkey} must stay {required_val}")
                eff[bkey] = bv_strict
    if "max_record_age_seconds" in p:
        mv = p["max_record_age_seconds"]
        if mv is None:
            eff["max_record_age_seconds"] = DEFAULT_POLICY["max_record_age_seconds"]
        else:
            eff["max_record_age_seconds"] = _require_int_strict(
                mv, "policy.max_record_age_seconds", min_val=1, max_val=MAX_RECORD_AGE_SECONDS_CAP
            )
    return eff


# ---------------------------------------------------------------------------
# Pure scalar classification engine (NO silent coercion!)
# ---------------------------------------------------------------------------


def _has_unicode_or_escape_anomaly(lex: str) -> list[str]:
    issues: list[str] = []
    if any(ch in _ZERO_WIDTH_CHARS for ch in lex):
        issues.append("zero_width_or_nbsp")
    if any(ch in _UNICODE_MINUS_CHARS for ch in lex):
        issues.append("unicode_minus")
    if _ESCAPED_UNIT_RE.search(lex):
        issues.append("escaped_character_sequence")
    for ch in lex:
        if ord(ch) > 127:
            cat = unicodedata.category(ch)
            if cat == "Nd":
                issues.append("non_ascii_digit")
                break
            if unicodedata.normalize("NFKC", ch) != ch:
                issues.append("compatibility_unicode_char")
                break
    if unicodedata.normalize("NFC", lex) != lex:
        issues.append("non_nfc_unicode")
    return sorted(set(issues))


def _check_calendar_date(date_str: str) -> bool:
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def _check_local_time(time_str: str) -> bool:
    parts = time_str.split(".", 1)[0].split(":")
    if len(parts) != 3:
        return False
    try:
        hh, mm, ss = int(parts[0]), int(parts[1]), int(parts[2])
    except ValueError:
        return False
    return 0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59


def _check_toml_offset(off_hh: str, off_mm: str) -> bool:
    try:
        hh, mm = int(off_hh), int(off_mm)
    except ValueError:
        return False
    return 0 <= hh <= 23 and 0 <= mm <= 59


def _analyze_toml_float_str(clean_num: str, *, float_roundtrip: bool = False) -> dict[str, Any]:
    """Check precision, overflow, underflow, and negative-zero on a valid TOML float lexeme (underscores removed)."""
    try:
        dec = Decimal(clean_num)
    except InvalidOperation:
        return {"kind": "unknown", "lossy": False, "ambiguous": True, "reason": "decimal_parse_error"}
    try:
        fv = float(clean_num)
    except OverflowError:
        return {"kind": "overflow", "lossy": True, "ambiguous": False, "reason": "float_overflow"}
    if math.isinf(fv) or math.isnan(fv):
        return {"kind": "overflow", "lossy": True, "ambiguous": False, "reason": "float_overflow_to_inf_or_nan"}
    if fv == 0.0 and dec != 0:
        return {"kind": "underflow_subnormal", "lossy": True, "ambiguous": False, "reason": "float_underflow_to_zero"}
    if clean_num.startswith("-0.0") or clean_num == "-0" or clean_num.startswith("-0e") or clean_num.startswith("-0E"):
        return {"kind": "negative_zero", "lossy": False, "ambiguous": True, "reason": "negative_zero_sign"}
    if float_roundtrip or ("." in clean_num and not _SCI_RE.search(clean_num)):
        try:
            rt_dec = Decimal(fv)
        except InvalidOperation:
            rt_dec = dec
        if rt_dec != dec or (fv != 0.0 and abs(fv) < 2.2250738585072014e-308):
            return {"kind": "decimal_float_loss", "lossy": True, "ambiguous": False, "reason": "binary_float_precision_loss"}
    if _SCI_RE.search(clean_num):
        return {"kind": "sci_float", "lossy": False, "ambiguous": False, "reason": "scientific_notation"}
    return {"kind": "exact_float", "lossy": False, "ambiguous": False, "reason": "exact_float"}


def _trim_matches_rule(raw_lexeme: str, trim_rule: str) -> bool:
    """Return True iff every leading/trailing whitespace char is permitted by ``trim_rule``."""
    stripped = raw_lexeme.strip()
    if stripped == raw_lexeme:
        return True
    lead_len = len(raw_lexeme) - len(raw_lexeme.lstrip())
    trail_start = len(raw_lexeme.rstrip())
    pad = raw_lexeme[:lead_len] + raw_lexeme[trail_start:]
    if trim_rule == "strip_ascii_ws":
        return all(ch in _ASCII_WS_CHARS for ch in pad)
    if trim_rule == "strip_unicode_ws":
        return all(ch.isspace() for ch in pad)
    return False


def classify_null_spelling(raw_lexeme: str | None, *, is_missing: bool, declared_format: str) -> str:
    if is_missing:
        return "missing"
    if raw_lexeme is None:
        return "format_null"
    if raw_lexeme == "":
        return "empty_string"
    low = raw_lexeme.strip().lower()
    if raw_lexeme == "null" and declared_format == "json":
        return "json_null_literal"
    if low == "~":
        return "tilde_null_spelling"
    if low in _NULL_SPELLINGS:
        return f"null_spelling:{raw_lexeme.strip()}"
    return "non_null"


def _analyze_numeric_lexeme(raw_lexeme: str, *, float_roundtrip: bool = False) -> dict[str, Any]:
    """Inspect a numeric-looking lexeme for exactness, ambiguity, or precision loss."""
    s = raw_lexeme.strip()
    low = s.lower()
    if low in _SPECIAL_FLOAT_SPELLINGS:
        return {"kind": "special_float", "lossy": False, "ambiguous": True, "reason": f"special_float:{low}"}
    if _HEX_RE.match(s) or _OCT_RE.match(s) or _BIN_RE.match(s):
        return {"kind": "radix_literal", "lossy": False, "ambiguous": True, "reason": "non_decimal_radix_lexeme"}
    if _THOUSANDS_RE.match(s):
        return {"kind": "thousands_sep", "lossy": False, "ambiguous": True, "reason": "thousands_separator_lexeme"}
    if _CURRENCY_PCT_RE.match(s):
        return {"kind": "currency_or_pct", "lossy": False, "ambiguous": True, "reason": "currency_or_percent_lexeme"}
    if _LEADING_ZERO_INT_RE.match(s):
        return {"kind": "leading_zero", "lossy": False, "ambiguous": True, "reason": "leading_zero_octal_or_id"}
    if _PLUS_INT_RE.match(s):
        return {"kind": "plus_signed_int", "lossy": False, "ambiguous": True, "reason": "leading_plus_sign"}
    if _PLAIN_INT_RE.match(s):
        try:
            n = int(s)
        except ValueError:
            return {"kind": "unknown", "lossy": False, "ambiguous": True, "reason": "int_parse_error"}
        if abs(n) > FLOAT53_MAX and float_roundtrip:
            return {"kind": "big_int_float_loss", "lossy": True, "ambiguous": False, "reason": "int_exceeds_float53_lossy"}
        if abs(n) > INT64_MAX or n < INT64_MIN:
            return {"kind": "big_int_exact", "lossy": bool(float_roundtrip), "ambiguous": False, "reason": "int_exceeds_int64"}
        return {"kind": "exact_int", "lossy": False, "ambiguous": False, "reason": "exact_int"}
    if _FLOAT_RE.match(s):
        if s.startswith(".") or s.endswith("."):
            return {"kind": "partial_dot_float", "lossy": False, "ambiguous": True, "reason": "leading_or_trailing_dot"}
        try:
            dec = Decimal(s)
        except InvalidOperation:
            return {"kind": "unknown", "lossy": False, "ambiguous": True, "reason": "decimal_parse_error"}
        try:
            fv = float(s)
        except OverflowError:
            return {"kind": "overflow", "lossy": True, "ambiguous": False, "reason": "float_overflow"}
        if math.isinf(fv) or math.isnan(fv):
            return {"kind": "overflow", "lossy": True, "ambiguous": False, "reason": "float_overflow_to_inf_or_nan"}
        if fv == 0.0 and dec != 0:
            return {"kind": "underflow_subnormal", "lossy": True, "ambiguous": False, "reason": "float_underflow_to_zero"}
        if s.startswith("-0.0") or s == "-0":
            return {"kind": "negative_zero", "lossy": False, "ambiguous": True, "reason": "negative_zero_sign"}
        # Check exact binary64 representability against decimal lexeme (Decimal(fv) != Decimal(s) catches 0.1!)
        if float_roundtrip or ("." in s and not _SCI_RE.search(s)):
            try:
                rt_dec = Decimal(fv)
            except InvalidOperation:
                rt_dec = dec
            if rt_dec != dec or (fv != 0.0 and abs(fv) < 2.2250738585072014e-308):
                return {"kind": "decimal_float_loss", "lossy": True, "ambiguous": False, "reason": "binary_float_precision_loss"}
        if _SCI_RE.search(s):
            return {"kind": "sci_float", "lossy": False, "ambiguous": False, "reason": "scientific_notation"}
        return {"kind": "exact_float", "lossy": False, "ambiguous": False, "reason": "exact_float"}
    return {"kind": "not_numeric", "lossy": False, "ambiguous": False, "reason": "not_numeric"}


def _validate_schema_inference(
    raw_lexeme: str,
    target_type: str,
    *,
    float_roundtrip: bool,
    null_kind: str,
) -> dict[str, Any]:
    """Validate lexeme syntax, calendar validity, and conversion precision before schema inference.

    Never emits ``schema_inferred_labelled`` with ``issues=[]`` when the lexeme
    does not strictly parse as ``target_type`` or loses precision on conversion.
    """
    s = raw_lexeme.strip()

    def _fail(reason: str, *, dt_info: dict[str, Any] | None = None, loss_k: str | None = None) -> dict[str, Any]:
        return {
            "derived_type": "unknown",
            "classification": "unknown",
            "origin": "inferred",
            "derivation_rule": "datetime_tz_checked" if dt_info is not None else "ambiguous_preserved_string",
            "null_spelling_kind": null_kind,
            "datetime_info": dt_info,
            "loss_kind": loss_k or reason,
            "issues": [reason],
        }

    def _lossy(derived_t: str, reason: str, *, dt_info: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "derived_type": derived_t,
            "classification": "precision_lossy",
            "origin": "inferred",
            "derivation_rule": "datetime_tz_checked" if dt_info is not None else "precision_loss_flagged",
            "null_spelling_kind": null_kind,
            "datetime_info": dt_info,
            "loss_kind": reason,
            "issues": [reason],
        }

    if target_type not in CANONICAL_SCALAR_TYPES:
        return _fail("invalid_schema_target_type")
    if target_type == "unknown":
        return _fail("unknown_schema_target_type")
    if target_type == "missing":
        return _fail("unparseable_missing_lexeme")
    if target_type == "string":
        return {
            "derived_type": "string",
            "classification": "schema_inferred_labelled",
            "origin": "inferred",
            "derivation_rule": "schema_declared_inference",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": [],
        }
    if target_type == "bool":
        if s in ("true", "false"):
            return {
                "derived_type": "bool",
                "classification": "schema_inferred_labelled",
                "origin": "inferred",
                "derivation_rule": "schema_declared_inference",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": None,
                "issues": [],
            }
        return _fail("unparseable_bool_lexeme")
    if target_type == "null":
        if s == "null":
            return {
                "derived_type": "null",
                "classification": "schema_inferred_labelled",
                "origin": "inferred",
                "derivation_rule": "schema_declared_inference",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": None,
                "issues": [],
            }
        return _fail("unparseable_null_lexeme")
    if target_type == "int":
        if not _PLAIN_INT_RE.match(s):
            return _fail("unparseable_int_lexeme")
        try:
            n = int(s)
        except ValueError:
            return _lossy("int", "int_digit_limit_exceeded")
        if abs(n) > FLOAT53_MAX and float_roundtrip:
            return _lossy("int", "int_exceeds_float53_lossy")
        return {
            "derived_type": "int",
            "classification": "schema_inferred_labelled",
            "origin": "inferred",
            "derivation_rule": "schema_declared_inference",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": [],
        }
    if target_type == "float":
        if s.lower() in _SPECIAL_FLOAT_SPELLINGS:
            return _fail("non_finite_float_lexeme")
        if _PLAIN_INT_RE.match(s):
            try:
                n = int(s)
            except ValueError:
                return _lossy("float", "float_overflow")
            try:
                fv = float(n)
            except OverflowError:
                return _lossy("float", "float_overflow")
            if math.isinf(fv) or math.isnan(fv):
                return _lossy("float", "float_overflow_to_inf_or_nan")
            if abs(n) > FLOAT53_MAX or int(fv) != n:
                return _lossy("float", "int_to_float_precision_loss")
            if s.startswith("-0"):
                return {
                    "derived_type": "float",
                    "classification": "ambiguous_preserved",
                    "origin": "inferred",
                    "derivation_rule": "ambiguous_preserved_string",
                    "null_spelling_kind": null_kind,
                    "datetime_info": None,
                    "loss_kind": "negative_zero_sign",
                    "issues": ["negative_zero_sign"],
                }
            return {
                "derived_type": "float",
                "classification": "schema_inferred_labelled",
                "origin": "inferred",
                "derivation_rule": "schema_declared_inference",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": None,
                "issues": [],
            }
        if not _FLOAT_RE.match(s) or s.startswith(".") or s.endswith("."):
            return _fail("unparseable_float_lexeme")
        try:
            dec = Decimal(s)
        except InvalidOperation:
            return _fail("unparseable_float_lexeme")
        try:
            fv = float(s)
        except OverflowError:
            return _lossy("float", "float_overflow")
        if math.isinf(fv) or math.isnan(fv):
            return _lossy("float", "float_overflow_to_inf_or_nan")
        if fv == 0.0 and dec != 0:
            return _lossy("float", "float_underflow_to_zero")
        if s.startswith("-0") and dec == 0:
            return {
                "derived_type": "float",
                "classification": "ambiguous_preserved",
                "origin": "inferred",
                "derivation_rule": "ambiguous_preserved_string",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": "negative_zero_sign",
                "issues": ["negative_zero_sign"],
            }
        try:
            rt_dec = Decimal(fv)
        except InvalidOperation:
            rt_dec = dec
        if rt_dec != dec or (fv != 0.0 and abs(fv) < 2.2250738585072014e-308):
            return _lossy("float", "binary_float_precision_loss")
        return {
            "derived_type": "float",
            "classification": "schema_inferred_labelled",
            "origin": "inferred",
            "derivation_rule": "schema_declared_inference",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": [],
        }
    if target_type == "decimal":
        if not (_PLAIN_INT_RE.match(s) or (_FLOAT_RE.match(s) and not s.startswith(".") and not s.endswith("."))):
            return _fail("unparseable_decimal_lexeme")
        try:
            Decimal(s)
        except InvalidOperation:
            return _fail("unparseable_decimal_lexeme")
        return {
            "derived_type": "decimal",
            "classification": "schema_inferred_labelled",
            "origin": "inferred",
            "derivation_rule": "schema_declared_inference",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": [],
        }
    if target_type == "date":
        if not _ISO_DATE_RE.match(s):
            return _fail("unparseable_date_lexeme", dt_info={"has_timezone": False, "valid_calendar": False, "precision_kind": "date"}, loss_k="invalid_calendar_date")
        ok_cal = _check_calendar_date(s)
        dt_info = {"has_timezone": False, "valid_calendar": ok_cal, "precision_kind": "date"}
        if not ok_cal:
            return _fail("invalid_calendar_date", dt_info=dt_info, loss_k="invalid_calendar_date")
        return {
            "derived_type": "date",
            "classification": "schema_inferred_labelled",
            "origin": "inferred",
            "derivation_rule": "schema_declared_inference",
            "null_spelling_kind": null_kind,
            "datetime_info": dt_info,
            "loss_kind": None,
            "issues": [],
        }
    if target_type == "time":
        if not _TOML_LOCAL_TIME_RE.match(s):
            return _fail("unparseable_time_lexeme", dt_info={"has_timezone": False, "valid_calendar": False, "precision_kind": "local_time"}, loss_k="invalid_local_time")
        ok_t = _check_local_time(s)
        dt_info = {"has_timezone": False, "valid_calendar": ok_t, "precision_kind": "local_time"}
        if not ok_t:
            return _fail("invalid_local_time", dt_info=dt_info, loss_k="invalid_local_time")
        return _lossy("time", "missing_date_and_timezone", dt_info=dt_info)
    # datetime / timestamp
    if _ISO_UTC_RE.match(s):
        try:
            _parse_iso_utc(s, "scalar")
            ok_cal = True
        except ScalarTypeFidelityFailure:
            ok_cal = False
        dt_info = {"has_timezone": True, "valid_calendar": ok_cal, "precision_kind": "datetime_tz"}
        if not ok_cal:
            return _fail("invalid_calendar_date", dt_info=dt_info, loss_k="invalid_calendar_date")
        return {
            "derived_type": target_type,
            "classification": "schema_inferred_labelled",
            "origin": "inferred",
            "derivation_rule": "schema_declared_inference",
            "null_spelling_kind": null_kind,
            "datetime_info": dt_info,
            "loss_kind": None,
            "issues": [],
        }
    if _ISO_DT_NAIVE_RE.match(s):
        m_dt = _TOML_LOCAL_DT_RE.match(s)
        ok_cal = bool(m_dt and _check_calendar_date(m_dt.group(1)) and _check_local_time(m_dt.group(2)))
        dt_info = {"has_timezone": False, "valid_calendar": ok_cal, "precision_kind": "naive_datetime"}
        if not ok_cal:
            return _fail("invalid_calendar_date", dt_info=dt_info, loss_k="invalid_calendar_date")
        return _lossy(target_type, "missing_timezone", dt_info=dt_info)
    return _fail("unparseable_datetime_lexeme", dt_info={"has_timezone": False, "valid_calendar": False, "precision_kind": "datetime"}, loss_k="unparseable_datetime_lexeme")


def classify_scalar(
    *,
    raw_lexeme: str | None,
    declared_format: str | None,
    is_missing: bool = False,
    schema_target_type: str | None = None,
    float_roundtrip: bool = False,
    claimed_type: str | None = None,
    is_quoted_string: bool = False,
    trim_rule: str | None = None,
) -> dict[str, Any]:
    """Derive exact format-aware scalar type, classification, origin, and issues without silent coercion."""
    if declared_format is None or declared_format != declared_format.strip() or declared_format not in STDLIB_FORMATS:
        return {
            "derived_type": "unknown",
            "classification": "unknown",
            "origin": "unknown",
            "derivation_rule": "format_unsupported_unknown",
            "null_spelling_kind": classify_null_spelling(raw_lexeme, is_missing=is_missing, declared_format=str(declared_format or "")),
            "datetime_info": None,
            "loss_kind": None,
            "issues": ["unsupported_or_alias_format"],
        }

    null_kind = classify_null_spelling(raw_lexeme, is_missing=is_missing, declared_format=declared_format)
    if is_missing:
        return {
            "derived_type": "missing",
            "classification": "unambiguously_typed",
            "origin": "declared",
            "derivation_rule": "null_spelling_distinguished",
            "null_spelling_kind": "missing",
            "datetime_info": None,
            "loss_kind": None,
            "issues": [],
        }

    # Explicit null value (None Python object, not string "null")
    if raw_lexeme is None:
        if declared_format == "json":
            return {
                "derived_type": "null",
                "classification": "unambiguously_typed",
                "origin": "declared",
                "derivation_rule": "json_spec_exact",
                "null_spelling_kind": "format_null",
                "datetime_info": None,
                "loss_kind": None,
                "issues": [],
            }
        return {
            "derived_type": "null",
            "classification": "ambiguous_preserved",
            "origin": "preserved",
            "derivation_rule": "null_spelling_distinguished",
            "null_spelling_kind": "format_null",
            "datetime_info": None,
            "loss_kind": None,
            "issues": ["null_in_non_json_format"],
        }

    if raw_lexeme == "":
        return {
            "derived_type": "string",
            "classification": "ambiguous_preserved",
            "origin": "preserved",
            "derivation_rule": "ambiguous_preserved_string",
            "null_spelling_kind": "empty_string",
            "datetime_info": None,
            "loss_kind": None,
            "issues": ["empty_string_distinguished_from_null"],
        }

    # Unicode / escape anomalies never silently normalize into a typed value!
    uni_issues = _has_unicode_or_escape_anomaly(raw_lexeme)
    if uni_issues:
        return {
            "derived_type": "string",
            "classification": "ambiguous_preserved",
            "origin": "preserved",
            "derivation_rule": "unicode_preserved_ambiguous",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": uni_issues,
        }

    # Internal whitespace inside numeric/sign/exponent lexeme (e.g. "+ 42", "1e +5", "1 .5")
    # must NEVER silently normalize or read clean exact!
    if not is_quoted_string and _INTERNAL_WS_NUMERIC_RE.match(raw_lexeme.strip()):
        return {
            "derived_type": "string",
            "classification": "ambiguous_preserved",
            "origin": "preserved",
            "derivation_rule": "ambiguous_preserved_string",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": ["internal_whitespace_in_numeric_lexeme"],
        }

    # Leading/trailing whitespace padding MUST be named (never silently stripped!).
    has_outer_ws = raw_lexeme != raw_lexeme.strip()
    if has_outer_ws and not is_quoted_string:
        if trim_rule is None:
            return {
                "derived_type": "string",
                "classification": "ambiguous_preserved",
                "origin": "preserved",
                "derivation_rule": "ambiguous_preserved_string",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": None,
                "issues": ["whitespace_padded_lexeme"],
            }
        if trim_rule not in ALLOWED_TRIM_RULES or not _trim_matches_rule(raw_lexeme, trim_rule):
            return {
                "derived_type": "string",
                "classification": "ambiguous_preserved",
                "origin": "preserved",
                "derivation_rule": "ambiguous_preserved_string",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": None,
                "issues": ["whitespace_pad_exceeds_trim_rule"],
            }
        inner_res = classify_scalar(
            raw_lexeme=raw_lexeme.strip(),
            declared_format=declared_format,
            is_missing=is_missing,
            schema_target_type=schema_target_type,
            float_roundtrip=float_roundtrip,
            claimed_type=claimed_type,
            is_quoted_string=False,
            trim_rule=None,
        )
        # An explicit declared trim rule NEVER upgrades a padded lexeme to spec-exact!
        trimmed_cls = inner_res["classification"]
        if trimmed_cls == "unambiguously_typed":
            trimmed_cls = "schema_inferred_labelled"
        return {
            "derived_type": inner_res["derived_type"],
            "classification": trimmed_cls,
            "origin": "inferred" if inner_res["origin"] == "declared" else inner_res["origin"],
            "derivation_rule": "whitespace_trimmed_declared",
            "null_spelling_kind": inner_res["null_spelling_kind"],
            "datetime_info": inner_res["datetime_info"],
            "loss_kind": inner_res["loss_kind"],
            "issues": sorted(set(inner_res["issues"]) | {f"whitespace_trimmed:{trim_rule}"}),
        }

    s = raw_lexeme.strip()
    low = s.lower()

    # Check identifier-shaped strings that must NEVER become date/number without declared schema!
    is_id_shape = bool(_SEMVER_RE.match(s) or _UUID_RE.match(s) or _IPV4_RE.match(s) or _PHONE_RE.match(s))

    # Special float lexemes (NaN/Infinity/-Infinity/.inf/.nan) handled explicitly per format!
    if low in _SPECIAL_FLOAT_SPELLINGS:
        if declared_format == "toml":
            is_canon_toml = s in _TOML_SPECIAL_FLOAT_CANONICAL
            return {
                "derived_type": "float",
                "classification": "ambiguous_preserved",
                "origin": "preserved",
                "derivation_rule": "special_float_explicit",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": "special_float_non_finite",
                "issues": ["non_finite_float_never_bound" if is_canon_toml else "non_canonical_toml_special_float"],
            }
        return {
            "derived_type": "string",
            "classification": "ambiguous_preserved",
            "origin": "preserved",
            "derivation_rule": "special_float_explicit",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": "special_float_non_json" if declared_format == "json" else "special_float_non_finite",
            "issues": [f"special_float_lexeme_{declared_format}"],
        }

    # Quoted string literal (e.g. JSON `"false"`, `"1"`, `"0"`) stays string — NEVER coerced!
    if is_quoted_string:
        if schema_target_type is not None and schema_target_type != "string":
            return _validate_schema_inference(
                s, schema_target_type, float_roundtrip=float_roundtrip, null_kind=null_kind
            )
        return {
            "derived_type": "string",
            "classification": "unambiguously_typed",
            "origin": "declared",
            "derivation_rule": f"{declared_format}_spec_exact" if declared_format in ("json", "toml") else f"{declared_format}_string_preserved",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": [],
        }

    # String-only formats: CSV, XML, INI
    if declared_format in STRING_ONLY_FORMATS:
        if schema_target_type is not None:
            # Declared schema permits inference ONLY when lexeme strictly parses as target_type
            # and precision loss is flagged (labelled strictly as inferred, never declared!).
            return _validate_schema_inference(
                s, schema_target_type, float_roundtrip=float_roundtrip, null_kind=null_kind
            )
        # No declared schema in CSV/XML/INI: ambiguous lexemes stay ambiguous_preserved string!
        if low in _BOOL_SPELLINGS or low in _NULL_SPELLINGS:
            return {
                "derived_type": "string",
                "classification": "ambiguous_preserved",
                "origin": "preserved",
                "derivation_rule": "ambiguous_preserved_string",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": None,
                "issues": ["ambiguous_bool_or_null_in_string_format"],
            }
        num = _analyze_numeric_lexeme(s, float_roundtrip=float_roundtrip)
        if num["kind"] != "not_numeric":
            return {
                "derived_type": "string",
                "classification": "ambiguous_preserved",
                "origin": "preserved",
                "derivation_rule": "precision_loss_flagged" if num["lossy"] else "ambiguous_preserved_string",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": num["reason"] if num["lossy"] else None,
                "issues": [num["reason"]],
            }
        if _ISO_DATE_RE.match(s) or _ISO_UTC_RE.match(s) or _ISO_DT_NAIVE_RE.match(s):
            return {
                "derived_type": "string",
                "classification": "ambiguous_preserved",
                "origin": "preserved",
                "derivation_rule": "ambiguous_preserved_string",
                "null_spelling_kind": null_kind,
                "datetime_info": {"has_timezone": bool(_ISO_UTC_RE.match(s)), "valid_calendar": True, "precision_kind": "unparsed_string"},
                "loss_kind": None,
                "issues": ["date_like_string_without_schema"],
            }
        if is_id_shape:
            return {
                "derived_type": "string",
                "classification": "unambiguously_typed",
                "origin": "declared",
                "derivation_rule": f"{declared_format}_string_preserved",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": None,
                "issues": [],
            }
        return {
            "derived_type": "string",
            "classification": "unambiguously_typed",
            "origin": "declared",
            "derivation_rule": f"{declared_format}_string_preserved",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": [],
        }

    # Typed formats: JSON and TOML
    if declared_format == "json":
        if s in ("true", "false"):
            return {
                "derived_type": "bool",
                "classification": "unambiguously_typed",
                "origin": "declared",
                "derivation_rule": "json_spec_exact",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": None,
                "issues": [],
            }
        if s == "null":
            return {
                "derived_type": "null",
                "classification": "unambiguously_typed",
                "origin": "declared",
                "derivation_rule": "json_null_literal" if False else "json_spec_exact",
                "null_spelling_kind": "json_null_literal",
                "datetime_info": None,
                "loss_kind": None,
                "issues": [],
            }
        if low in _BOOL_SPELLINGS or low in _NULL_SPELLINGS:
            return {
                "derived_type": "string",
                "classification": "ambiguous_preserved",
                "origin": "preserved",
                "derivation_rule": "ambiguous_preserved_string",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": None,
                "issues": ["non_json_bool_or_null_spelling"],
            }
        num = _analyze_numeric_lexeme(s, float_roundtrip=float_roundtrip)
        if num["kind"] == "exact_int":
            return {
                "derived_type": "int",
                "classification": "unambiguously_typed",
                "origin": "declared",
                "derivation_rule": "json_spec_exact",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": None,
                "issues": [],
            }
        if num["kind"] == "big_int_exact":
            return {
                "derived_type": "int",
                "classification": "precision_lossy" if num["lossy"] else "unambiguously_typed",
                "origin": "declared",
                "derivation_rule": "precision_loss_flagged" if num["lossy"] else "json_spec_exact",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": num["reason"] if num["lossy"] else None,
                "issues": [num["reason"]] if num["lossy"] else [],
            }
        if num["lossy"]:
            return {
                "derived_type": "float" if num["kind"] != "big_int_float_loss" else "int",
                "classification": "precision_lossy",
                "origin": "declared",
                "derivation_rule": "precision_loss_flagged",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": num["reason"],
                "issues": [num["reason"]],
            }
        if num["ambiguous"]:
            return {
                "derived_type": "string",
                "classification": "ambiguous_preserved",
                "origin": "preserved",
                "derivation_rule": "ambiguous_preserved_string",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": None,
                "issues": [num["reason"]],
            }
        if num["kind"] in ("exact_float", "sci_float"):
            return {
                "derived_type": "float",
                "classification": "unambiguously_typed",
                "origin": "declared",
                "derivation_rule": "json_spec_exact",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": None,
                "issues": [],
            }
        return {
            "derived_type": "string",
            "classification": "unambiguously_typed",
            "origin": "declared",
            "derivation_rule": "json_spec_exact",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": [],
        }

    # TOML
    if s in ("true", "false"):
        return {
            "derived_type": "bool",
            "classification": "unambiguously_typed",
            "origin": "declared",
            "derivation_rule": "toml_spec_exact",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": [],
        }
    m_off = _TOML_OFFSET_DT_RE.match(s)
    if m_off:
        d_part, t_part, _, off_hh, off_mm = m_off.groups()
        ok_cal = _check_calendar_date(d_part) and _check_local_time(t_part) and (
            off_hh is None or _check_toml_offset(off_hh, off_mm)
        )
        dt_info = {"has_timezone": True, "valid_calendar": ok_cal, "precision_kind": "offset_datetime"}
        if not ok_cal:
            return {
                "derived_type": "unknown",
                "classification": "unknown",
                "origin": "declared",
                "derivation_rule": "datetime_tz_checked",
                "null_spelling_kind": null_kind,
                "datetime_info": dt_info,
                "loss_kind": "invalid_calendar_date",
                "issues": ["invalid_calendar_date"],
            }
        return {
            "derived_type": "datetime",
            "classification": "unambiguously_typed",
            "origin": "declared",
            "derivation_rule": "toml_spec_exact",
            "null_spelling_kind": null_kind,
            "datetime_info": dt_info,
            "loss_kind": None,
            "issues": [],
        }
    m_ldt = _TOML_LOCAL_DT_RE.match(s)
    if m_ldt:
        d_part, t_part = m_ldt.groups()
        ok_cal = _check_calendar_date(d_part) and _check_local_time(t_part)
        dt_info = {"has_timezone": False, "valid_calendar": ok_cal, "precision_kind": "local_datetime"}
        if not ok_cal:
            return {
                "derived_type": "unknown",
                "classification": "unknown",
                "origin": "declared",
                "derivation_rule": "datetime_tz_checked",
                "null_spelling_kind": null_kind,
                "datetime_info": dt_info,
                "loss_kind": "invalid_calendar_date",
                "issues": ["invalid_calendar_date"],
            }
        return {
            "derived_type": "datetime",
            "classification": "precision_lossy",
            "origin": "declared",
            "derivation_rule": "datetime_tz_checked",
            "null_spelling_kind": null_kind,
            "datetime_info": dt_info,
            "loss_kind": "missing_timezone",
            "issues": ["toml_local_datetime_missing_timezone"],
        }
    if _TOML_LOCAL_TIME_RE.match(s):
        ok_time = _check_local_time(s)
        dt_info = {"has_timezone": False, "valid_calendar": ok_time, "precision_kind": "local_time"}
        if not ok_time:
            return {
                "derived_type": "unknown",
                "classification": "unknown",
                "origin": "declared",
                "derivation_rule": "datetime_tz_checked",
                "null_spelling_kind": null_kind,
                "datetime_info": dt_info,
                "loss_kind": "invalid_local_time",
                "issues": ["invalid_local_time"],
            }
        return {
            "derived_type": "time",
            "classification": "precision_lossy",
            "origin": "declared",
            "derivation_rule": "datetime_tz_checked",
            "null_spelling_kind": null_kind,
            "datetime_info": dt_info,
            "loss_kind": "missing_date_and_timezone",
            "issues": ["toml_local_time_missing_date_and_timezone"],
        }
    if _ISO_DATE_RE.match(s):
        ok_cal = _check_calendar_date(s)
        dt_info = {"has_timezone": False, "valid_calendar": ok_cal, "precision_kind": "local_date"}
        if not ok_cal:
            return {
                "derived_type": "unknown",
                "classification": "unknown",
                "origin": "declared",
                "derivation_rule": "datetime_tz_checked",
                "null_spelling_kind": null_kind,
                "datetime_info": dt_info,
                "loss_kind": "invalid_calendar_date",
                "issues": ["invalid_calendar_date"],
            }
        return {
            "derived_type": "date",
            "classification": "unambiguously_typed",
            "origin": "declared",
            "derivation_rule": "toml_spec_exact",
            "null_spelling_kind": null_kind,
            "datetime_info": dt_info,
            "loss_kind": None,
            "issues": [],
        }
    if low in _BOOL_SPELLINGS or low in _NULL_SPELLINGS:
        return {
            "derived_type": "string",
            "classification": "ambiguous_preserved",
            "origin": "preserved",
            "derivation_rule": "ambiguous_preserved_string",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": ["non_toml_bool_or_null_spelling"],
        }
    # TOML signed radix literals (+0x10, -0o7, +0b1) are invalid per TOML 1.0 spec.
    if _TOML_SIGNED_RADIX_RE.match(s):
        return {
            "derived_type": "unknown",
            "classification": "unknown",
            "origin": "unknown",
            "derivation_rule": "unknown_rule",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": ["invalid_toml_signed_radix_literal"],
        }
    # Valid TOML hex / octal / binary integer literals (with optional valid underscores).
    for _radix_re, _base in ((_TOML_HEX_INT_RE, 16), (_TOML_OCT_INT_RE, 8), (_TOML_BIN_INT_RE, 2)):
        if _radix_re.match(s):
            n_val = int(s.replace("_", ""), _base)
            lossy_rt = abs(n_val) > FLOAT53_MAX and float_roundtrip
            return {
                "derived_type": "int",
                "classification": "precision_lossy" if lossy_rt else "unambiguously_typed",
                "origin": "declared",
                "derivation_rule": "precision_loss_flagged" if lossy_rt else "toml_spec_exact",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": "int_exceeds_float53_lossy" if lossy_rt else None,
                "issues": ["int_exceeds_float53_lossy"] if lossy_rt else [],
            }
    # Valid TOML decimal integer (including valid underscores like 1_000, +1_000, -1_000).
    if _TOML_DEC_INT_RE.match(s):
        clean_i = s.replace("_", "")
        n_val = int(clean_i)
        if abs(n_val) > FLOAT53_MAX and float_roundtrip:
            return {
                "derived_type": "int",
                "classification": "precision_lossy",
                "origin": "declared",
                "derivation_rule": "precision_loss_flagged",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": "int_exceeds_float53_lossy",
                "issues": ["int_exceeds_float53_lossy"],
            }
        return {
            "derived_type": "int",
            "classification": "unambiguously_typed",
            "origin": "declared",
            "derivation_rule": "toml_spec_exact",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": [],
        }
    # Valid TOML float (including valid underscores like 1_234.5_67, 1_0e1_0).
    if _TOML_FLOAT_RE.match(s):
        clean_f = s.replace("_", "")
        fres = _analyze_toml_float_str(clean_f, float_roundtrip=float_roundtrip)
        if fres["lossy"]:
            return {
                "derived_type": "float",
                "classification": "precision_lossy",
                "origin": "declared",
                "derivation_rule": "precision_loss_flagged",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": fres["reason"],
                "issues": [fres["reason"]],
            }
        if fres["ambiguous"]:
            return {
                "derived_type": "string",
                "classification": "ambiguous_preserved",
                "origin": "preserved",
                "derivation_rule": "ambiguous_preserved_string",
                "null_spelling_kind": null_kind,
                "datetime_info": None,
                "loss_kind": None,
                "issues": [fres["reason"]],
            }
        return {
            "derived_type": "float",
            "classification": "unambiguously_typed",
            "origin": "declared",
            "derivation_rule": "toml_spec_exact",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": [],
        }
    # Invalid underscore placement in TOML numeric-like tokens (e.g. _100, 100_, 1__000, 0x_ff, 1_.5, 1e_2).
    if "_" in s and _TOML_UNDERSCORE_BAD_NUM_RE.match(s):
        return {
            "derived_type": "unknown",
            "classification": "unknown",
            "origin": "unknown",
            "derivation_rule": "unknown_rule",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": ["invalid_toml_underscore_placement"],
        }
    # Non-canonical special float spellings (e.g. .inf, +.nan, INF) never fall through to string!
    if _TOML_SPECIAL_FLOAT_NON_CANON_RE.match(s):
        return {
            "derived_type": "float",
            "classification": "ambiguous_preserved",
            "origin": "preserved",
            "derivation_rule": "special_float_explicit",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": "special_float_non_finite",
            "issues": ["non_canonical_toml_special_float"],
        }
    num = _analyze_numeric_lexeme(s, float_roundtrip=float_roundtrip)
    if num["kind"] in ("exact_int", "big_int_exact"):
        return {
            "derived_type": "int",
            "classification": "precision_lossy" if num["lossy"] else "unambiguously_typed",
            "origin": "declared",
            "derivation_rule": "precision_loss_flagged" if num["lossy"] else "toml_spec_exact",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": num["reason"] if num["lossy"] else None,
            "issues": [num["reason"]] if num["lossy"] else [],
        }
    if num["lossy"]:
        return {
            "derived_type": "float" if num["kind"] != "big_int_float_loss" else "int",
            "classification": "precision_lossy",
            "origin": "declared",
            "derivation_rule": "precision_loss_flagged",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": num["reason"],
            "issues": [num["reason"]],
        }
    if num["ambiguous"]:
        return {
            "derived_type": "string",
            "classification": "ambiguous_preserved",
            "origin": "preserved",
            "derivation_rule": "ambiguous_preserved_string",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": [num["reason"]],
        }
    if num["kind"] in ("exact_float", "sci_float"):
        return {
            "derived_type": "float",
            "classification": "unambiguously_typed",
            "origin": "declared",
            "derivation_rule": "toml_spec_exact",
            "null_spelling_kind": null_kind,
            "datetime_info": None,
            "loss_kind": None,
            "issues": [],
        }
    return {
        "derived_type": "string",
        "classification": "unambiguously_typed",
        "origin": "declared",
        "derivation_rule": "toml_spec_exact",
        "null_spelling_kind": null_kind,
        "datetime_info": None,
        "loss_kind": None,
        "issues": [],
    }


# ---------------------------------------------------------------------------
# Record builders (sealed, schema-tagged, strictly validated)
# ---------------------------------------------------------------------------


def build_inventory_record(
    *,
    inventory_id: str,
    audit_run_id: str,
    recorded_at_utc: str,
    expected_scalar_ids: Sequence[str],
    expected_raw_lexeme_ids: Sequence[str],
    expected_declared_format_ids: Sequence[str],
    expected_derived_type_ids: Sequence[str],
    expected_derivation_rule_ids: Sequence[str],
    expected_ambiguous_lexeme_ids: Sequence[str],
    expected_inferred_value_ids: Sequence[str],
    expected_schema_ids: Sequence[str],
    expected_precision_loss_ids: Sequence[str],
    expected_datetime_ids: Sequence[str],
    expected_contradiction_ids: Sequence[str],
    expected_unknown_type_ids: Sequence[str],
    zero_ambiguous_expected: bool = False,
    zero_lossy_expected: bool = False,
    zero_unknown_expected: bool = False,
    zero_contradictions_expected: bool = False,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_str(inventory_id, "inventory_id", max_len=128),
        "audit_run_id": _require_str(audit_run_id, "audit_run_id", max_len=128),
        "recorded_at_utc": recorded_at_utc,
        "zero_ambiguous_expected": _require_bool(zero_ambiguous_expected, "zero_ambiguous_expected"),
        "zero_lossy_expected": _require_bool(zero_lossy_expected, "zero_lossy_expected"),
        "zero_unknown_expected": _require_bool(zero_unknown_expected, "zero_unknown_expected"),
        "zero_contradictions_expected": _require_bool(zero_contradictions_expected, "zero_contradictions_expected"),
    }
    if inventory_label is not None:
        rec["inventory_label"] = _require_str(inventory_label, "inventory_label", max_len=128)
    id_lists = {
        "expected_scalar_ids": expected_scalar_ids,
        "expected_raw_lexeme_ids": expected_raw_lexeme_ids,
        "expected_declared_format_ids": expected_declared_format_ids,
        "expected_derived_type_ids": expected_derived_type_ids,
        "expected_derivation_rule_ids": expected_derivation_rule_ids,
        "expected_ambiguous_lexeme_ids": expected_ambiguous_lexeme_ids,
        "expected_inferred_value_ids": expected_inferred_value_ids,
        "expected_schema_ids": expected_schema_ids,
        "expected_precision_loss_ids": expected_precision_loss_ids,
        "expected_datetime_ids": expected_datetime_ids,
        "expected_contradiction_ids": expected_contradiction_ids,
        "expected_unknown_type_ids": expected_unknown_type_ids,
    }
    for list_k, count_k in _INV_PAIRS:
        raw_list = id_lists[list_k]
        if not isinstance(raw_list, (list, tuple)):
            raise ScalarTypeFidelityFailure(f"{list_k} must be a list/tuple")
        cleaned = [_require_str(x, f"{list_k}[]", max_len=128) for x in raw_list]
        rec[list_k] = cleaned
        rec[count_k] = len(set(cleaned))
    rec["inventory_seal"] = compute_inventory_seal(rec)
    return rec


def build_scalar_record(
    *,
    scalar_id: str,
    audit_run_id: str,
    path: str,
    label: str,
    raw_lexeme: str | None,
    declared_format: str | None,
    derived_type: str,
    derivation_rule: str,
    classification: str,
    origin: str,
    rationale_text: str,
    recorded_at_utc: str,
    is_bound_field: bool = False,
    schema_id: str | None = None,
    is_missing: bool = False,
    float_roundtrip: bool = False,
    claimed_label: str | None = None,
    trim_rule: str | None = None,
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": SCALAR_SCHEMA,
        "scalar_id": _require_str(scalar_id, "scalar_id", max_len=128),
        "audit_run_id": _require_str(audit_run_id, "audit_run_id", max_len=128),
        "path": _require_str(path, "path", max_len=256),
        "label": _require_str(label, "label", max_len=128),
        "raw_lexeme": None if raw_lexeme is None else _require_str(raw_lexeme, "raw_lexeme", max_len=2048, allow_empty=True),
        "declared_format": _require_opt_str(declared_format, "declared_format", max_len=64, allow_empty=False),
        "derived_type": _require_str(derived_type, "derived_type", max_len=64),
        "derivation_rule": _require_str(derivation_rule, "derivation_rule", max_len=64),
        "classification": _require_str(classification, "classification", max_len=64),
        "origin": _require_str(origin, "origin", max_len=32),
        "is_bound_field": _require_bool(is_bound_field, "is_bound_field"),
        "schema_id": _require_opt_str(schema_id, "schema_id", max_len=128, allow_empty=False),
        "is_missing": _require_bool(is_missing, "is_missing"),
        "float_roundtrip": _require_bool(float_roundtrip, "float_roundtrip"),
        "rationale_text": _require_str(rationale_text, "rationale_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
    }
    if trim_rule is not None:
        tr = _require_str(trim_rule, "trim_rule", max_len=64)
        if tr not in ALLOWED_TRIM_RULES:
            raise ScalarTypeFidelityFailure(f"Unsupported trim_rule: {tr!r}")
        rec["trim_rule"] = tr
    if claimed_label is not None:
        rec["claimed_label"] = _require_str(claimed_label, "claimed_label", max_len=128)
    rec["scalar_seal"] = compute_scalar_seal(rec)
    return rec


def build_raw_lexeme_record(
    *, lexeme_id: str, audit_run_id: str, scalar_id: str, raw_lexeme: str | None, null_spelling_kind: str, recorded_at_utc: str
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": RAW_LEXEME_SCHEMA,
        "lexeme_id": _require_str(lexeme_id, "lexeme_id", max_len=128),
        "audit_run_id": _require_str(audit_run_id, "audit_run_id", max_len=128),
        "scalar_id": _require_str(scalar_id, "scalar_id", max_len=128),
        "raw_lexeme": None if raw_lexeme is None else _require_str(raw_lexeme, "raw_lexeme", max_len=2048, allow_empty=True),
        "null_spelling_kind": _require_str(null_spelling_kind, "null_spelling_kind", max_len=64),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["lexeme_seal"] = compute_raw_lexeme_seal(rec)
    return rec


def build_declared_format_record(
    *, format_record_id: str, audit_run_id: str, scalar_id: str, format_name: str | None, is_stdlib: bool, recorded_at_utc: str
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": DECLARED_FORMAT_SCHEMA,
        "format_record_id": _require_str(format_record_id, "format_record_id", max_len=128),
        "audit_run_id": _require_str(audit_run_id, "audit_run_id", max_len=128),
        "scalar_id": _require_str(scalar_id, "scalar_id", max_len=128),
        "format_name": _require_opt_str(format_name, "format_name", max_len=64, allow_empty=False),
        "is_stdlib": _require_bool(is_stdlib, "is_stdlib"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["format_seal"] = compute_declared_format_seal(rec)
    return rec


def build_derived_type_record(
    *, type_record_id: str, audit_run_id: str, scalar_id: str, derived_type: str, classification: str, recorded_at_utc: str
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": DERIVED_TYPE_SCHEMA,
        "type_record_id": _require_str(type_record_id, "type_record_id", max_len=128),
        "audit_run_id": _require_str(audit_run_id, "audit_run_id", max_len=128),
        "scalar_id": _require_str(scalar_id, "scalar_id", max_len=128),
        "derived_type": _require_str(derived_type, "derived_type", max_len=64),
        "classification": _require_str(classification, "classification", max_len=64),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["type_seal"] = compute_derived_type_seal(rec)
    return rec


def build_derivation_rule_record(
    *, rule_record_id: str, audit_run_id: str, scalar_id: str, derivation_rule: str, recorded_at_utc: str
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": DERIVATION_RULE_SCHEMA,
        "rule_record_id": _require_str(rule_record_id, "rule_record_id", max_len=128),
        "audit_run_id": _require_str(audit_run_id, "audit_run_id", max_len=128),
        "scalar_id": _require_str(scalar_id, "scalar_id", max_len=128),
        "derivation_rule": _require_str(derivation_rule, "derivation_rule", max_len=64),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["rule_seal"] = compute_derivation_rule_seal(rec)
    return rec


def build_ambiguous_lexeme_record(
    *, ambiguous_id: str, audit_run_id: str, scalar_id: str, reason_code: str, preserved_as: str, recorded_at_utc: str
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": AMBIGUOUS_LEXEME_SCHEMA,
        "ambiguous_id": _require_str(ambiguous_id, "ambiguous_id", max_len=128),
        "audit_run_id": _require_str(audit_run_id, "audit_run_id", max_len=128),
        "scalar_id": _require_str(scalar_id, "scalar_id", max_len=128),
        "reason_code": _require_str(reason_code, "reason_code", max_len=128),
        "preserved_as": _require_str(preserved_as, "preserved_as", max_len=32),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["ambiguous_seal"] = compute_ambiguous_lexeme_seal(rec)
    return rec


def build_inferred_value_record(
    *, inferred_id: str, audit_run_id: str, scalar_id: str, schema_id: str, origin: str, derivation_rule: str, recorded_at_utc: str
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": INFERRED_VALUE_SCHEMA,
        "inferred_id": _require_str(inferred_id, "inferred_id", max_len=128),
        "audit_run_id": _require_str(audit_run_id, "audit_run_id", max_len=128),
        "scalar_id": _require_str(scalar_id, "scalar_id", max_len=128),
        "schema_id": _require_str(schema_id, "schema_id", max_len=128),
        "origin": _require_str(origin, "origin", max_len=32),
        "derivation_rule": _require_str(derivation_rule, "derivation_rule", max_len=64),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["inferred_seal"] = compute_inferred_value_seal(rec)
    return rec


def build_schema_record(
    *, schema_id: str, audit_run_id: str, declared_format: str, field_path: str, target_type: str, derivation_rule: str, recorded_at_utc: str
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": SCHEMA_RECORD_SCHEMA,
        "schema_id": _require_str(schema_id, "schema_id", max_len=128),
        "audit_run_id": _require_str(audit_run_id, "audit_run_id", max_len=128),
        "declared_format": _require_str(declared_format, "declared_format", max_len=64),
        "field_path": _require_str(field_path, "field_path", max_len=256),
        "target_type": _require_str(target_type, "target_type", max_len=64),
        "derivation_rule": _require_str(derivation_rule, "derivation_rule", max_len=64),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["schema_seal"] = compute_schema_seal(rec)
    return rec


def build_precision_loss_record(
    *, loss_id: str, audit_run_id: str, scalar_id: str, loss_kind: str, path: str, recorded_at_utc: str
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": PRECISION_LOSS_SCHEMA,
        "loss_id": _require_str(loss_id, "loss_id", max_len=128),
        "audit_run_id": _require_str(audit_run_id, "audit_run_id", max_len=128),
        "scalar_id": _require_str(scalar_id, "scalar_id", max_len=128),
        "loss_kind": _require_str(loss_kind, "loss_kind", max_len=128),
        "path": _require_str(path, "path", max_len=256),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["loss_seal"] = compute_precision_loss_seal(rec)
    return rec


def build_datetime_record(
    *, datetime_id: str, audit_run_id: str, scalar_id: str, has_timezone: bool, valid_calendar: bool, precision_kind: str, recorded_at_utc: str
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": DATETIME_SCHEMA,
        "datetime_id": _require_str(datetime_id, "datetime_id", max_len=128),
        "audit_run_id": _require_str(audit_run_id, "audit_run_id", max_len=128),
        "scalar_id": _require_str(scalar_id, "scalar_id", max_len=128),
        "has_timezone": _require_bool(has_timezone, "has_timezone"),
        "valid_calendar": _require_bool(valid_calendar, "valid_calendar"),
        "precision_kind": _require_str(precision_kind, "precision_kind", max_len=64),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["datetime_seal"] = compute_datetime_seal(rec)
    return rec


def build_contradiction_record(
    *, contradiction_id: str, audit_run_id: str, scalar_id: str, reason_code: str, detail: str, recorded_at_utc: str
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": CONTRADICTION_SCHEMA,
        "contradiction_id": _require_str(contradiction_id, "contradiction_id", max_len=128),
        "audit_run_id": _require_str(audit_run_id, "audit_run_id", max_len=128),
        "scalar_id": _require_str(scalar_id, "scalar_id", max_len=128),
        "reason_code": _require_str(reason_code, "reason_code", max_len=128),
        "detail": _require_str(detail, "detail", max_len=256),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["contradiction_seal"] = compute_contradiction_seal(rec)
    return rec


def build_unknown_type_record(
    *, unknown_type_id: str, audit_run_id: str, scalar_id: str, reason_code: str, recorded_at_utc: str
) -> dict[str, Any]:
    _parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": UNKNOWN_TYPE_SCHEMA,
        "unknown_type_id": _require_str(unknown_type_id, "unknown_type_id", max_len=128),
        "audit_run_id": _require_str(audit_run_id, "audit_run_id", max_len=128),
        "scalar_id": _require_str(scalar_id, "scalar_id", max_len=128),
        "reason_code": _require_str(reason_code, "reason_code", max_len=128),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["unknown_seal"] = compute_unknown_type_seal(rec)
    return rec


# ---------------------------------------------------------------------------
# Ingestion helper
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
    audit_run_id: str,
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
        raise ScalarTypeFidelityFailure(f"{name} must be a list/tuple")
    for idx, raw in enumerate(items):
        m = _require_mapping(raw, f"{name}[{idx}]")
        _check_allowed_keys(m, allowed_keys, f"{name}[{idx}]")
        if m.get("schema") != schema:
            raise ScalarTypeFidelityFailure(f"{name}[{idx}].schema must be {schema}")
        if m.get("audit_run_id") != audit_run_id:
            refusals.append("cross_run_record_replay_refused")
            contradictions.append(f"cross_run:{name}[{idx}]")
        rid = _require_str(m.get(id_key), f"{name}[{idx}].{id_key}", max_len=128)
        _scan_text(rid, f"{name}[{idx}].{id_key}")
        rec_ts = _parse_iso_utc(_require_str(m.get("recorded_at_utc"), f"{name}[{idx}].recorded_at_utc"), f"{name}[{idx}].recorded_at_utc")
        if rec_ts > as_of_dt:
            refusals.append("future_timestamp_refused")
            contradictions.append(f"future_ts:{name}:{rid}")
        elif (as_of_dt - rec_ts).total_seconds() > max_age_seconds:
            reasons.append("stale_record")
        supplied_seal = m.get(seal_key)
        if type(supplied_seal) is not str or not supplied_seal.strip():
            raise ScalarTypeFidelityFailure(f"Missing {seal_key} on {name}[{idx}]")
        if supplied_seal != seal_fn(m):
            raise ScalarTypeFidelityFailure(f"Forged {seal_key} on {name}[{idx}]")
        if rid in out:
            dup_count += 1
            reasons.append("duplicate_record_deduped")
            continue
        out[rid] = dict(m)
    return out, dup_count


# ---------------------------------------------------------------------------
# Main evaluator
# ---------------------------------------------------------------------------


def evaluate_scalar_type_fidelity(
    *,
    audit_run_id: str,
    as_of_utc: str,
    inventory: Mapping[str, Any] | None,
    scalars: Sequence[Mapping[str, Any]] | None,
    raw_lexemes: Sequence[Mapping[str, Any]] | None = None,
    declared_formats: Sequence[Mapping[str, Any]] | None = None,
    derived_types: Sequence[Mapping[str, Any]] | None = None,
    derivation_rules: Sequence[Mapping[str, Any]] | None = None,
    ambiguous_lexemes: Sequence[Mapping[str, Any]] | None = None,
    inferred_values: Sequence[Mapping[str, Any]] | None = None,
    schemas: Sequence[Mapping[str, Any]] | None = None,
    precision_losses: Sequence[Mapping[str, Any]] | None = None,
    datetimes: Sequence[Mapping[str, Any]] | None = None,
    contradiction_records: Sequence[Mapping[str, Any]] | None = None,
    unknown_types: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    rid = _require_str(audit_run_id, "audit_run_id", max_len=128)
    as_of_dt = _parse_iso_utc(_require_str(as_of_utc, "as_of_utc"), "as_of_utc")
    eff_policy = validate_policy(policy)

    safe_declared_label, lbl_redacted = _shared_redact_identifier_label(declared_label)
    lbl_str = _require_opt_str(declared_label, "declared_label", max_len=128, allow_empty=False)
    scope_str = _require_opt_str(declared_scope, "declared_scope", max_len=128, allow_empty=False)

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []

    if lbl_redacted:
        refusals.append("identifier_shaped_declared_label_refused")
        contradictions.append("identifier_shaped_declared_label")
    elif lbl_str is not None:
        if _shared_scan_secret_shapes(lbl_str):
            safe_declared_label = "[REDACTED_IDENTIFIER_LABEL]"
            lbl_redacted = True
            refusals.append("secret_shape_declared_label_refused")
            contradictions.append("secret_shape_declared_label")

    # Validate inventory
    inv_map: dict[str, Any] | None = None
    label_only_inv = False
    zero_ambig_exp = False
    zero_lossy_exp = False
    zero_unk_exp = False
    zero_contra_exp = False
    missing_inv_count = 0
    if inventory is None:
        reasons.append("missing_inventory")
        missing_inv_count += 1
    else:
        im = _require_mapping(inventory, "inventory")
        _check_allowed_keys(im, _INV_ALLOWED_KEYS, "inventory")
        if im.get("schema") != INVENTORY_SCHEMA:
            raise ScalarTypeFidelityFailure(f"inventory.schema must be {INVENTORY_SCHEMA}")
        if im.get("audit_run_id") != rid:
            refusals.append("cross_run_inventory_replay_refused")
            contradictions.append("cross_run_inventory")
        inv_seal = im.get("inventory_seal")
        if type(inv_seal) is not str or not inv_seal.strip():
            raise ScalarTypeFidelityFailure("Missing inventory_seal on inventory")
        if inv_seal != compute_inventory_seal(im):
            raise ScalarTypeFidelityFailure("Forged inventory_seal on inventory")
        zero_ambig_exp = _require_bool(im.get("zero_ambiguous_expected"), "inventory.zero_ambiguous_expected")
        zero_lossy_exp = _require_bool(im.get("zero_lossy_expected"), "inventory.zero_lossy_expected")
        zero_unk_exp = _require_bool(im.get("zero_unknown_expected"), "inventory.zero_unknown_expected")
        zero_contra_exp = _require_bool(im.get("zero_contradictions_expected"), "inventory.zero_contradictions_expected")
        for list_k, count_k in _INV_PAIRS:
            if list_k not in im or count_k not in im:
                label_only_inv = True
                reasons.append("label_only_inventory")
                break
            raw_l = im[list_k]
            if not isinstance(raw_l, (list, tuple)):
                raise ScalarTypeFidelityFailure(f"inventory.{list_k} must be list/tuple")
            dc = _require_int_strict(im[count_k], f"inventory.{count_k}", min_val=0)
            if dc != len(set(raw_l)):
                refusals.append("inventory_count_mismatch_refused")
                contradictions.append(f"inventory_count_mismatch:{list_k}")
        inv_map = dict(im)

    # Ingest all 12 collections
    dup_total = 0
    max_age = eff_policy["max_record_age_seconds"]
    kw = {"audit_run_id": rid, "as_of_dt": as_of_dt, "max_age_seconds": max_age, "refusals": refusals, "reasons": reasons, "contradictions": contradictions}
    sc_map, d = _ingest_collection(scalars, name="scalars", schema=SCALAR_SCHEMA, allowed_keys=_SCALAR_ALLOWED_KEYS, id_key="scalar_id", seal_key="scalar_seal", seal_fn=compute_scalar_seal, **kw)
    dup_total += d
    lx_map, d = _ingest_collection(raw_lexemes, name="raw_lexemes", schema=RAW_LEXEME_SCHEMA, allowed_keys=_RAW_LEXEME_ALLOWED_KEYS, id_key="lexeme_id", seal_key="lexeme_seal", seal_fn=compute_raw_lexeme_seal, **kw)
    dup_total += d
    fm_map, d = _ingest_collection(declared_formats, name="declared_formats", schema=DECLARED_FORMAT_SCHEMA, allowed_keys=_DECL_FMT_ALLOWED_KEYS, id_key="format_record_id", seal_key="format_seal", seal_fn=compute_declared_format_seal, **kw)
    dup_total += d
    dt_map, d = _ingest_collection(derived_types, name="derived_types", schema=DERIVED_TYPE_SCHEMA, allowed_keys=_DERIVED_TYPE_ALLOWED_KEYS, id_key="type_record_id", seal_key="type_seal", seal_fn=compute_derived_type_seal, **kw)
    dup_total += d
    rl_map, d = _ingest_collection(derivation_rules, name="derivation_rules", schema=DERIVATION_RULE_SCHEMA, allowed_keys=_RULE_ALLOWED_KEYS, id_key="rule_record_id", seal_key="rule_seal", seal_fn=compute_derivation_rule_seal, **kw)
    dup_total += d
    am_map, d = _ingest_collection(ambiguous_lexemes, name="ambiguous_lexemes", schema=AMBIGUOUS_LEXEME_SCHEMA, allowed_keys=_AMBIG_ALLOWED_KEYS, id_key="ambiguous_id", seal_key="ambiguous_seal", seal_fn=compute_ambiguous_lexeme_seal, **kw)
    dup_total += d
    inf_map, d = _ingest_collection(inferred_values, name="inferred_values", schema=INFERRED_VALUE_SCHEMA, allowed_keys=_INFERRED_ALLOWED_KEYS, id_key="inferred_id", seal_key="inferred_seal", seal_fn=compute_inferred_value_seal, **kw)
    dup_total += d
    sch_map, d = _ingest_collection(schemas, name="schemas", schema=SCHEMA_RECORD_SCHEMA, allowed_keys=_SCHEMA_ALLOWED_KEYS, id_key="schema_id", seal_key="schema_seal", seal_fn=compute_schema_seal, **kw)
    dup_total += d
    pl_map, d = _ingest_collection(precision_losses, name="precision_losses", schema=PRECISION_LOSS_SCHEMA, allowed_keys=_LOSS_ALLOWED_KEYS, id_key="loss_id", seal_key="loss_seal", seal_fn=compute_precision_loss_seal, **kw)
    dup_total += d
    dtm_map, d = _ingest_collection(datetimes, name="datetimes", schema=DATETIME_SCHEMA, allowed_keys=_DT_ALLOWED_KEYS, id_key="datetime_id", seal_key="datetime_seal", seal_fn=compute_datetime_seal, **kw)
    dup_total += d
    cn_map, d = _ingest_collection(contradiction_records, name="contradiction_records", schema=CONTRADICTION_SCHEMA, allowed_keys=_CONTRA_ALLOWED_KEYS, id_key="contradiction_id", seal_key="contradiction_seal", seal_fn=compute_contradiction_seal, **kw)
    dup_total += d
    uk_map, d = _ingest_collection(unknown_types, name="unknown_types", schema=UNKNOWN_TYPE_SCHEMA, allowed_keys=_UNK_ALLOWED_KEYS, id_key="unknown_type_id", seal_key="unknown_seal", seal_fn=compute_unknown_type_seal, **kw)
    dup_total += d

    # Index auxiliary records by scalar_id
    def _by_scalar(mp: Mapping[str, dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        idx: dict[str, list[dict[str, Any]]] = {}
        for rec in mp.values():
            idx.setdefault(rec["scalar_id"], []).append(rec)
        return idx

    lx_by_s = _by_scalar(lx_map)
    fm_by_s = _by_scalar(fm_map)
    dt_by_s = _by_scalar(dt_map)
    rl_by_s = _by_scalar(rl_map)
    am_by_s = _by_scalar(am_map)
    inf_by_s = _by_scalar(inf_map)
    pl_by_s = _by_scalar(pl_map)
    dtm_by_s = _by_scalar(dtm_map)
    cn_by_s = _by_scalar(cn_map)

    # Buckets (every scalar in EXACTLY ONE bucket!)
    b_unambig: set[str] = set()
    b_ambig: set[str] = set()
    b_inferred: set[str] = set()
    b_lossy: set[str] = set()
    b_unknown: set[str] = set()

    clean_type_checks: set[str] = set()
    contra_scalars: set[str] = set()
    bound_ambig_scalars: set[str] = set()
    unsupported_fmt_scalars: set[str] = set()
    ambiguous_polarity_count = 0
    doc_fav_claimed = False
    seen_norm_lexemes: set[tuple[str, str, str]] = set()
    scalar_audits: list[dict[str, Any]] = []

    for sid in sorted(sc_map):
        sm = sc_map[sid]
        _scan_text(sm["label"], f"scalars[{sid}].label")
        _scan_text(sm["rationale_text"], f"scalars[{sid}].rationale_text")
        if sm.get("raw_lexeme") is not None:
            _scan_text(sm["raw_lexeme"], f"scalars[{sid}].raw_lexeme")
        if _pg_is_degenerate_text(sm["label"]):
            refusals.append("degenerate_scalar_label_refused")
            contradictions.append(f"degenerate_label:{sid}")
        if sm.get("claimed_label") is not None:
            _scan_text(sm["claimed_label"], f"scalars[{sid}].claimed_label")
            if _is_favourable_claim(sm["claimed_label"]):
                doc_fav_claimed = True

        # Check closed-set polarity on rationale_text
        r_pol = analyze_closed_polarity(
            sm["rationale_text"],
            role="generic",
            extra_allowed_terms=_STF_EXTRA_AFFIRMED_TERMS + (sid, sm["label"]),
            strict_affirmed=True,
        )
        if r_pol.polarity == "negated":
            refusals.append("negated_scalar_rationale_refused")
            contradictions.append(f"negated_rationale:{sid}")
        elif r_pol.polarity != "affirmed":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_scalar_polarity")
            caveats.append(f"scalar_polarity:{sid}:{r_pol.shape}")

        # Duplicate detection under normalization (unicode/case/ws/quotes)
        norm_lex = _normalize_dedup_key(sm["raw_lexeme"] or "")
        dup_key = (sm["path"].strip(), str(sm.get("declared_format") or ""), norm_lex)
        if dup_key in seen_norm_lexemes:
            dup_total += 1
            reasons.append("normalized_duplicate_scalar_detected")
            caveats.append(f"norm_duplicate:{sid}")
        seen_norm_lexemes.add(dup_key)

        dec_fmt = sm.get("declared_format")
        dec_type = sm["derived_type"]
        dec_rule = sm["derivation_rule"]
        dec_cls = sm["classification"]
        dec_origin = sm["origin"]
        is_bound = bool(sm["is_bound_field"])
        sch_id = sm.get("schema_id")
        is_miss = bool(sm["is_missing"])
        flt_rt = bool(sm["float_roundtrip"])

        # Out-of-inventory shape checks (fail closed, never silent coercion!)
        if dec_type not in CANONICAL_SCALAR_TYPES:
            refusals.append("undeclared_derived_type_refused")
            contradictions.append(f"undeclared_type:{sid}:{dec_type}")
            contra_scalars.add(sid)
        if dec_cls not in CANONICAL_CLASSIFICATIONS:
            refusals.append("undeclared_classification_refused")
            contradictions.append(f"undeclared_cls:{sid}:{dec_cls}")
            contra_scalars.add(sid)
        if dec_rule not in CANONICAL_DERIVATION_RULES:
            refusals.append("undeclared_derivation_rule_refused")
            contradictions.append(f"undeclared_rule:{sid}:{dec_rule}")
            contra_scalars.add(sid)
        if dec_origin not in CANONICAL_ORIGINS:
            refusals.append("undeclared_origin_refused")
            contradictions.append(f"undeclared_origin:{sid}:{dec_origin}")
            contra_scalars.add(sid)

        # Resolve declared schema if provided
        sch_rec = sch_map.get(sch_id) if sch_id is not None else None
        sch_target_type: str | None = None
        if sch_id is not None:
            if sch_rec is None:
                refusals.append("ghost_schema_reference_refused")
                contradictions.append(f"ghost_schema:{sid}:{sch_id}")
                contra_scalars.add(sid)
            elif sch_rec["declared_format"] != dec_fmt or sch_rec["field_path"] != sm["path"]:
                refusals.append("schema_binding_mismatch_refused")
                contradictions.append(f"schema_mismatch:{sid}:{sch_id}")
                contra_scalars.add(sid)
            elif sch_rec["target_type"] not in CANONICAL_SCALAR_TYPES:
                refusals.append("undeclared_schema_target_type_refused")
                contradictions.append(f"schema_bad_type:{sid}:{sch_rec['target_type']}")
                contra_scalars.add(sid)
            else:
                sch_target_type = sch_rec["target_type"]

        # Derive true classification from raw lexeme + declared format + optional schema
        raw_trim_rule = sm.get("trim_rule")
        if raw_trim_rule is not None and (type(raw_trim_rule) is not str or raw_trim_rule not in ALLOWED_TRIM_RULES):
            refusals.append("undeclared_trim_rule_refused")
            contradictions.append(f"undeclared_trim_rule:{sid}:{raw_trim_rule!r}")
            contra_scalars.add(sid)
        derived = classify_scalar(
            raw_lexeme=sm.get("raw_lexeme"),
            declared_format=dec_fmt,
            is_missing=is_miss,
            schema_target_type=sch_target_type,
            float_roundtrip=flt_rt,
            trim_rule=raw_trim_rule if type(raw_trim_rule) is str else None,
        )
        true_type = derived["derived_type"]
        true_cls = derived["classification"]
        true_origin = derived["origin"]
        s_issues = list(derived["issues"])

        if dec_fmt in NON_STDLIB_DESCOPED_FORMATS or dec_fmt is None or dec_fmt not in STDLIB_FORMATS:
            unsupported_fmt_scalars.add(sid)
            reasons.append("unsupported_format_for_scalar")

        # Schema-free inference check (CSV/INI/XML string->non-string without declared schema = contradiction!)
        if dec_fmt in STRING_ONLY_FORMATS and sch_rec is None and (dec_type != "string" or dec_cls == "schema_inferred_labelled" or dec_origin == "inferred"):
            refusals.append("schema_free_inference_refused")
            contradictions.append(f"schema_free_inference:{sid}")
            contra_scalars.add(sid)

        # Inferred value upgraded to declared = contradiction!
        if sch_rec is not None and dec_fmt in STRING_ONLY_FORMATS and dec_origin == "declared" and dec_type != "string":
            refusals.append("inferred_upgraded_to_declared_refused")
            contradictions.append(f"inferred_as_declared:{sid}")
            contra_scalars.add(sid)

        # Ambiguous reclassified as unambiguously typed = contradiction!
        if true_cls == "ambiguous_preserved" and dec_cls == "unambiguously_typed":
            refusals.append("ambiguous_reclassified_as_typed_refused")
            contradictions.append(f"ambiguous_as_typed:{sid}")
            contra_scalars.add(sid)

        # Precision loss concealed as exact = contradiction!
        if true_cls == "precision_lossy" and dec_cls == "unambiguously_typed":
            refusals.append("precision_loss_concealed_refused")
            contradictions.append(f"lossy_as_exact:{sid}")
            contra_scalars.add(sid)

        # Type mismatch (e.g. bool-as-int, int-as-bool, float-as-int, string-"false"-as-bool)
        if dec_type != true_type:
            refusals.append("scalar_type_contradiction_refused")
            contradictions.append(f"type_mismatch:{sid}:claimed={dec_type}:derived={true_type}")
            contra_scalars.add(sid)

        # Classification/origin mismatch against derived shape
        if dec_cls != true_cls and sid not in contra_scalars:
            refusals.append("scalar_classification_contradiction_refused")
            contradictions.append(f"cls_mismatch:{sid}:claimed={dec_cls}:derived={true_cls}")
            contra_scalars.add(sid)
        if dec_origin != true_origin and sid not in contra_scalars:
            refusals.append("scalar_origin_contradiction_refused")
            contradictions.append(f"origin_mismatch:{sid}:claimed={dec_origin}:derived={true_origin}")
            contra_scalars.add(sid)

        # Cross-check auxiliary records for this scalar
        for lr in lx_by_s.get(sid, []):
            if lr["raw_lexeme"] != sm.get("raw_lexeme") or lr["null_spelling_kind"] != derived["null_spelling_kind"]:
                refusals.append("raw_lexeme_record_mismatch_refused")
                contradictions.append(f"lexeme_mismatch:{sid}")
                contra_scalars.add(sid)
        for fr in fm_by_s.get(sid, []):
            if fr["format_name"] != dec_fmt:
                refusals.append("declared_format_record_mismatch_refused")
                contradictions.append(f"format_mismatch:{sid}")
                contra_scalars.add(sid)
        for dtr in dt_by_s.get(sid, []):
            if dtr["derived_type"] != dec_type or dtr["classification"] != dec_cls:
                refusals.append("derived_type_record_mismatch_refused")
                contradictions.append(f"derived_type_mismatch:{sid}")
                contra_scalars.add(sid)
        for rr in rl_by_s.get(sid, []):
            if rr["derivation_rule"] != dec_rule:
                refusals.append("derivation_rule_record_mismatch_refused")
                contradictions.append(f"rule_mismatch:{sid}")
                contra_scalars.add(sid)
        for ir in inf_by_s.get(sid, []):
            if ir["origin"] != "inferred":
                refusals.append("inferred_upgraded_to_declared_refused")
                contradictions.append(f"inferred_record_origin:{sid}")
                contra_scalars.add(sid)
        for ar in am_by_s.get(sid, []):
            if ar["preserved_as"] not in ("string", "unknown", "float"):
                refusals.append("ambiguous_coerced_in_record_refused")
                contradictions.append(f"ambiguous_coerced:{sid}:{ar['preserved_as']}")
                contra_scalars.add(sid)

        # Assign to EXACTLY ONE bucket based on DERIVED classification (never trusting claims!)
        if true_cls == "unambiguously_typed":
            b_unambig.add(sid)
        elif true_cls == "ambiguous_preserved":
            b_ambig.add(sid)
            if is_bound:
                bound_ambig_scalars.add(sid)
                refusals.append("ambiguous_scalar_feeds_bound_refused")
                contradictions.append(f"ambiguous_bound:{sid}:{sm['path']}")
        elif true_cls == "schema_inferred_labelled":
            b_inferred.add(sid)
        elif true_cls == "precision_lossy":
            b_lossy.add(sid)
            if is_bound:
                refusals.append("lossy_scalar_feeds_bound_refused")
                contradictions.append(f"lossy_bound:{sid}:{sm['path']}")
        else:
            b_unknown.add(sid)
            if is_bound:
                refusals.append("unknown_scalar_feeds_bound_refused")
                contradictions.append(f"unknown_bound:{sid}:{sm['path']}")

        # Check auxiliary record completeness (ambiguous/lossy/datetime/contradiction)
        if true_cls == "ambiguous_preserved" and not am_by_s.get(sid):
            reasons.append("unrecorded_ambiguous_scalar")
        if true_cls == "precision_lossy" and not pl_by_s.get(sid):
            reasons.append("unrecorded_precision_loss")
        if derived["datetime_info"] is not None and not dtm_by_s.get(sid):
            reasons.append("unrecorded_datetime_scalar")
        if sid in contra_scalars and not cn_by_s.get(sid):
            reasons.append("unrecorded_contradiction_detected")

        if sid not in contra_scalars:
            clean_type_checks.add(sid)

        scalar_audits.append(
            {
                "scalar_id": sid,
                "path": sm["path"],
                "raw_lexeme": sm.get("raw_lexeme"),
                "declared_format": dec_fmt,
                "derived_type": true_type,
                "classification": true_cls,
                "origin": true_origin,
                "derivation_rule": derived["derivation_rule"],
                "null_spelling_kind": derived["null_spelling_kind"],
                "is_bound_field": is_bound,
                "loss_kind": derived["loss_kind"],
                "issues": s_issues,
                "absence_claimable": False,
            }
        )

    # Reconcile partition & type-check denominators
    bucket_sum = len(b_unambig) + len(b_ambig) + len(b_inferred) + len(b_lossy) + len(b_unknown)
    partition_reconciled = (len(sc_map) == bucket_sum) and (
        len(b_unambig | b_ambig | b_inferred | b_lossy | b_unknown) == len(sc_map)
    )
    type_checked_total = len(clean_type_checks) + len(contra_scalars)
    type_checks_reconciled = type_checked_total == len(sc_map)

    # Verify all 12 declared inventories against deduped actual IDs
    actual_sets: dict[str, set[str]] = {
        "expected_scalar_ids": set(sc_map.keys()),
        "expected_raw_lexeme_ids": set(lx_map.keys()),
        "expected_declared_format_ids": set(fm_map.keys()),
        "expected_derived_type_ids": set(dt_map.keys()),
        "expected_derivation_rule_ids": set(rl_map.keys()),
        "expected_ambiguous_lexeme_ids": set(am_map.keys()),
        "expected_inferred_value_ids": set(inf_map.keys()),
        "expected_schema_ids": set(sch_map.keys()),
        "expected_precision_loss_ids": set(pl_map.keys()),
        "expected_datetime_ids": set(dtm_map.keys()),
        "expected_contradiction_ids": set(cn_map.keys()),
        "expected_unknown_type_ids": set(uk_map.keys()),
    }
    if inv_map is not None:
        for list_k, _ in _INV_PAIRS:
            exp_raw = inv_map.get(list_k)
            if exp_raw is None:
                continue
            if actual_sets[list_k] != set(exp_raw):
                missing_inv_count += 1
                reasons.append(f"inventory_mismatch:{list_k}")
                caveats.append(f"inv_mismatch:{list_k}")

    # Empty ambiguous/lossy/unknown/contradiction set => unknown unless declared zero AND reconciled!
    if len(am_map) == 0 and not b_ambig and not zero_ambig_exp:
        reasons.append("empty_ambiguous_unverified")
    if len(pl_map) == 0 and not b_lossy and not zero_lossy_exp:
        reasons.append("empty_lossy_unverified")
    if len(uk_map) == 0 and not b_unknown and not zero_unk_exp:
        reasons.append("empty_unknown_unverified")
    if len(cn_map) == 0 and not contra_scalars and not zero_contra_exp:
        reasons.append("empty_contradictions_unverified")

    # Subset presented as whole/fleet scope check
    if scope_str is not None and is_fleet_whole_scope(scope_str) and (
        b_ambig or b_lossy or b_unknown or contra_scalars or unsupported_fmt_scalars
    ):
        refusals.append("subset_presented_as_whole_refused")
        contradictions.append(f"whole_scope_claim_with_gaps:{scope_str}")

    if len(sc_map) < eff_policy["min_scalar_count"]:
        reasons.append("below_min_scalar_count_floor")

    has_non_clean = bool(
        refusals
        or b_ambig
        or b_lossy
        or b_unknown
        or contra_scalars
        or unsupported_fmt_scalars
        or missing_inv_count
        or label_only_inv
        or not partition_reconciled
        or not type_checks_reconciled
        or ambiguous_polarity_count
        or "empty_ambiguous_unverified" in reasons
        or "empty_lossy_unverified" in reasons
        or "empty_unknown_unverified" in reasons
        or "empty_contradictions_unverified" in reasons
    )
    global_fav = _is_favourable_claim(lbl_str) or doc_fav_claimed
    if global_fav and has_non_clean:
        refusals.append("favourable_label_contradicted_refused")
        contradictions.append("favourable_label_contradicted_by_scalar_shape")
    elif global_fav:
        refusals.append("favourable_label_uncontradicted_refused")
        contradictions.append("favourable_label_cannot_stand_uncontradicted")

    # Worst-first verdict derivation (shape always governs!)
    if refusals:
        verdict = "blocked_scalar_type_violation"
    elif ambiguous_polarity_count > 0:
        verdict = "unknown_polarity"
    elif (
        not sc_map
        or inv_map is None
        or label_only_inv
        or missing_inv_count > 0
        or not partition_reconciled
        or not type_checks_reconciled
        or "empty_ambiguous_unverified" in reasons
        or "empty_lossy_unverified" in reasons
        or "empty_unknown_unverified" in reasons
        or "empty_contradictions_unverified" in reasons
        or "below_min_scalar_count_floor" in reasons
        or "unrecorded_ambiguous_scalar" in reasons
        or "unrecorded_precision_loss" in reasons
        or "unrecorded_datetime_scalar" in reasons
        or "unrecorded_contradiction_detected" in reasons
    ):
        verdict = "unknown_incomplete"
    elif unsupported_fmt_scalars and not (b_unambig or b_inferred):
        verdict = "unknown_unsupported_format"
    elif b_unknown and not (b_unambig or b_inferred):
        verdict = "unknown_type"
    elif b_ambig or b_lossy or b_unknown or unsupported_fmt_scalars:
        verdict = "partial_scalar_fidelity"
    elif b_inferred:
        # Declared-schema inference labelled inferred passes as inferred (NEVER upgraded to declared complete!)
        verdict = "scalar_fidelity_inferred_verified"
    else:
        verdict = "scalar_fidelity_complete_verified"

    # Closed-set polarity on top-level declared_label
    if verdict in ("scalar_fidelity_complete_verified", "scalar_fidelity_inferred_verified") and lbl_str is not None:
        if _pg_is_degenerate_text(lbl_str):
            refusals.append("degenerate_declared_label_refused")
            contradictions.append("degenerate_declared_label")
            verdict = "blocked_scalar_type_violation"
        else:
            lbl_pol = analyze_closed_polarity(
                lbl_str,
                role="generic",
                extra_allowed_terms=_STF_EXTRA_AFFIRMED_TERMS,
                strict_affirmed=True,
            )
            if lbl_pol.polarity == "negated":
                refusals.append("negated_declared_label_refused")
                contradictions.append("negated_declared_label")
                verdict = "blocked_scalar_type_violation"
            elif lbl_pol.polarity != "affirmed":
                ambiguous_polarity_count += 1
                reasons.append("ambiguous_declared_label_polarity")
                verdict = "unknown_polarity"

    # Gate scalar_fidelity_complete_verified through shared closed-set record_binding_guard!
    if verdict == "scalar_fidelity_complete_verified":
        contract = _RBG_CONTRACTS.get("scalar_type_fidelity")
        guard_records = {
            "scalars": list(sc_map.values()),
            "raw_lexemes": list(lx_map.values()),
            "declared_formats": list(fm_map.values()),
            "derived_types": list(dt_map.values()),
            "derivation_rules": list(rl_map.values()),
        }
        rb_res = _rbg_verify(contract, guard_records, inventory=inv_map, as_of_utc=as_of_utc) if contract is not None else None
        verdict, rb_findings = _rbg_guard_complete(
            surface="scalar_type_fidelity",
            candidate_verdict=verdict,
            complete_verdicts=frozenset({"scalar_fidelity_complete_verified"}),
            binding_result=rb_res,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_polarity",
            blocked_verdict="blocked_scalar_type_violation",
        )
        for rf in rb_findings:
            reasons.append(f"rbg:{rf.reason}")
            if rf.severity == "block":
                refusals.append(f"rbg_{rf.reason}_refused")
                contradictions.append(f"rbg:{rf.collection}.{rf.record_id}.{rf.field}:{rf.reason}")

    denom = {
        "declared_scalar_count": len(sc_map),
        "unambiguously_typed_count": len(b_unambig),
        "ambiguous_preserved_count": len(b_ambig),
        "schema_inferred_labelled_count": len(b_inferred),
        "precision_lossy_count": len(b_lossy),
        "unknown_type_count": len(b_unknown),
        "partition_reconciled": partition_reconciled,
        "type_checked_total": type_checked_total,
        "clean_type_check_count": len(clean_type_checks),
        "contradiction_count": len(contra_scalars),
        "type_checks_reconciled": type_checks_reconciled,
        "raw_lexeme_record_count": len(lx_map),
        "declared_format_record_count": len(fm_map),
        "derived_type_record_count": len(dt_map),
        "derivation_rule_record_count": len(rl_map),
        "ambiguous_lexeme_record_count": len(am_map),
        "inferred_value_record_count": len(inf_map),
        "schema_record_count": len(sch_map),
        "precision_loss_record_count": len(pl_map),
        "datetime_record_count": len(dtm_map),
        "contradiction_record_count": len(cn_map),
        "unknown_type_record_count": len(uk_map),
        "duplicate_record_count": dup_total,
        "missing_inventory_count": missing_inv_count,
    }

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "audit_run_id": rid,
        "as_of_utc": as_of_utc,
        "verdict": verdict,
        "complete": verdict == "scalar_fidelity_complete_verified",
        "inferred_only": verdict == "scalar_fidelity_inferred_verified",
        "has_inferred": bool(b_inferred),
        "offline_records_only": True,
        "live_probe_executed": False,
        "absence_claimable": False,
        "declared_label": safe_declared_label,
        "declared_scope": scope_str,
        "label_redacted": lbl_redacted,
        "policy": eff_policy,
        "denominator": denom,
        "scalars": scalar_audits,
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


def verify_stf_report(report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Verify seal and (when source_kwargs given) re-derive verdicts/counts strictly."""
    if not isinstance(report, Mapping):
        raise ScalarTypeFidelityFailure("report must be a mapping")
    if "report_seal" not in report or report["report_seal"] is None:
        raise ScalarTypeFidelityFailure("Missing report_seal in report")
    if report["report_seal"] != compute_report_seal(report):
        raise ScalarTypeFidelityFailure("Seal mismatch in report")
    if report.get("absence_claimable") is not False:
        raise ScalarTypeFidelityFailure("absence_claimable must be strictly False")
    if source_kwargs is not None:
        rederived = evaluate_scalar_type_fidelity(**source_kwargs)
        if rederived["report_seal"] != report["report_seal"] or rederived["verdict"] != report["verdict"]:
            raise ScalarTypeFidelityFailure(
                f"Source re-derivation disagrees: supplied={report['verdict']} rederived={rederived['verdict']}"
            )
        return rederived
    # No-source internal cross-check summary vs per-scalar records.
    denom = report.get("denominator") or {}
    sc_list = report.get("scalars") or []
    if not isinstance(sc_list, list) or denom.get("declared_scalar_count") != len(sc_list):
        raise ScalarTypeFidelityFailure("No-source summary count disagrees with per-scalar records")
    return dict(report)


def project_to_portal_hub(report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    verified = verify_stf_report(report, source_kwargs=source_kwargs)
    return {
        "surface": "portal_hub",
        "audit_run_id": verified["audit_run_id"],
        "verdict": verified["verdict"],
        "scalar_fidelity_complete_verified": verified["verdict"] == "scalar_fidelity_complete_verified",
        "has_inferred": bool(verified["has_inferred"]),
        "verification_mode": "source_rederived" if source_kwargs is not None else "no_source_downgraded",
        "absence_claimable": False,
        "report_seal": verified["report_seal"],
    }


def project_to_model_gateway(report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    verified = verify_stf_report(report, source_kwargs=source_kwargs)
    return {
        "surface": "model_gateway",
        "audit_run_id": verified["audit_run_id"],
        "verdict": verified["verdict"],
        "declared_scalar_count": verified["denominator"]["declared_scalar_count"],
        "ambiguous_preserved_count": verified["denominator"]["ambiguous_preserved_count"],
        "precision_lossy_count": verified["denominator"]["precision_lossy_count"],
        "verification_mode": "source_rederived" if source_kwargs is not None else "no_source_downgraded",
        "absence_claimable": False,
        "report_seal": verified["report_seal"],
    }


def project_to_policy_compile(report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    verified = verify_stf_report(report, source_kwargs=source_kwargs)
    return {
        "surface": "policy_compile",
        "audit_run_id": verified["audit_run_id"],
        "verdict": verified["verdict"],
        "bounds_safe_exact": verified["verdict"] == "scalar_fidelity_complete_verified",
        "contradiction_count": verified["denominator"]["contradiction_count"],
        "verification_mode": "source_rederived" if source_kwargs is not None else "no_source_downgraded",
        "absence_claimable": False,
        "report_seal": verified["report_seal"],
    }


def export_stf_kg_triples(report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Export verified scalar-type-fidelity triples; forged/re-sealed reports raise."""
    verified = verify_stf_report(report, source_kwargs=source_kwargs)
    no_source = source_kwargs is None
    eff_verdict = "unknown_unverified_no_source" if no_source else verified["verdict"]
    subj = f"urn:harnesses:stf:{verified['audit_run_id']}"
    denom = verified["denominator"]
    triples: list[dict[str, str]] = [
        {"subject": subj, "predicate": "stf_verdict", "object": eff_verdict},
        {"subject": subj, "predicate": "stf_absence_claimable", "object": "false"},
        {"subject": subj, "predicate": "stf_verification_mode", "object": "no_source_downgraded" if no_source else "source_rederived"},
        {"subject": subj, "predicate": "stf_declared_scalar_count", "object": str(denom["declared_scalar_count"])},
        {"subject": subj, "predicate": "stf_unambiguously_typed_count", "object": str(denom["unambiguously_typed_count"])},
        {"subject": subj, "predicate": "stf_ambiguous_preserved_count", "object": str(denom["ambiguous_preserved_count"])},
        {"subject": subj, "predicate": "stf_schema_inferred_labelled_count", "object": str(denom["schema_inferred_labelled_count"])},
        {"subject": subj, "predicate": "stf_precision_lossy_count", "object": str(denom["precision_lossy_count"])},
        {"subject": subj, "predicate": "stf_unknown_type_count", "object": str(denom["unknown_type_count"])},
        {"subject": subj, "predicate": "stf_contradiction_count", "object": str(denom["contradiction_count"])},
        {"subject": subj, "predicate": "stf_report_seal", "object": str(verified["report_seal"])},
    ]
    return {
        "schema": KG_SCHEMA,
        "audit_run_id": verified["audit_run_id"],
        "verdict": eff_verdict,
        "absence_claimable": False,
        "triples": triples,
    }
