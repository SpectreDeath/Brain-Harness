"""Dasel #4: Explicit format binding (no ambient default, label vs shape).

Pure-stdlib offline evaluator that enforces explicit structured-format binding,
reconciles declared format vs how determined vs actual parsed shape, blocks
ambient/config-file defaults (e.g. ``~/dasel.yaml`` ``default_format``), and
carries format provenance strictly downstream. Zero Go binaries, zero
third-party parsers, zero ``eval``/``exec``, and YAML/HCL/KDL stay de-scoped as
``unknown_unsupported_format`` (never regex-parsed, never defaulted to JSON):

- **Explicit binding required**: every document binds ``declared_format`` and
  ``determination`` (``explicit`` | ``extension`` | ``sniffed`` |
  ``ambient_default`` | ``unknown``). Ambient/defaulted format is named as such
  and NEVER upgraded to ``explicit``. Config-file default present (e.g.
  ``dasel.yaml``) flags ``config_default_contradiction_risk``; bounded default
  format is strictly ``None`` (no implicit fallback).
- **Shape check (label vs shape)**: parses content under ``declared_format``
  using stdlib parsers (JSON, XML, CSV, INI, TOML) and cross-checks: XML
  declaration vs root tag, CSV consistent column widths, JSON-valid-as-YAML-
  subset detection, and sniffed-shape vs declared-format/extension match.
  Label-vs-shape contradiction flags ``blocked_format_binding_violation`` /
  ``partial_format_binding`` — shape always governs.
- **No silent alias/default fallback**: exact lowercase canonical stdlib names
  only (``json``, ``xml``, ``csv``, ``ini``, ``toml``). ``yaml``, ``hcl``,
  ``kdl`` and alias/case/punctuation variants (``JSON5``, ``ndjson``,
  ``text-json``, ``yml``, ``application/json``, ``JSON``) stay
  ``unknown_unsupported_format`` — never silently parsed as JSON/default.
- **Downstream provenance**: every downstream derived record must carry
  matching ``document_id``, ``source_digest``, ``declared_format``,
  ``determination``, and ``format_binding_seal``. Missing or mismatched
  provenance reads ``unknown_missing_provenance`` (never assumes source format).
- **13-inventory reconciliation**: document, source-digest, declared-format,
  determination, extension, sniff-evidence, shape-check, parsed-node,
  contradiction, unknown/unsupported-format, config-default, downstream-
  provenance, and stale-binding inventories. Enforces:
  - ``declared_documents == explicit_bound + extension_bound + sniffed + ambient_defaulted + unknown_unsupported``
  - ``shape_checked_total == clean_shape_checks + contradictory_shape_checks``
  - Empty contradiction/unknown set reads ``unknown_incomplete`` unless
    ``zero_contradictions_expected: true`` and ``zero_unknowns_expected: true``
    with reconciled denominator.
- **Shared guard & closed-set polarity**: gates ``format_binding_complete_verified``
  through ``_compose.record_binding_guard`` with closed-set polarity via
  ``_compose.polarity_guard`` and identifier/home-path/IPv6/hostname/secret
  redaction via ``_compose.secret_shape_guard``.
- **Unkeyed tamper-evident seals**: verifier and KG export re-derive verdicts
  and counts from source records and reject forged/re-sealed disagreements
  (never raw ``KeyError`` on missing seal).
- ``absence_claimable: False`` on every verdict, record, projection, and KG
  triple.

Zero third-party dependencies. Never executes input data.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import math
import re
from typing import Any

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
    _parse_document,
    _strict_type_name,
    audit_xml_constructs,
    compute_text_digest,
)

# ---------------------------------------------------------------------------
# Schemas, constants, closed enums
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.efb_policy/1"
INVENTORY_SCHEMA = "compose_core.efb_inventory/1"
DOCUMENT_SCHEMA = "compose_core.efb_document/1"
SOURCE_DIGEST_SCHEMA = "compose_core.efb_source_digest/1"
DECLARED_FORMAT_SCHEMA = "compose_core.efb_declared_format/1"
DETERMINATION_SCHEMA = "compose_core.efb_determination/1"
EXTENSION_SCHEMA = "compose_core.efb_extension/1"
SNIFF_EVIDENCE_SCHEMA = "compose_core.efb_sniff_evidence/1"
SHAPE_CHECK_SCHEMA = "compose_core.efb_shape_check/1"
PARSED_NODE_SCHEMA = "compose_core.efb_parsed_node/1"
CONTRADICTION_SCHEMA = "compose_core.efb_contradiction/1"
UNKNOWN_FORMAT_SCHEMA = "compose_core.efb_unknown_format/1"
CONFIG_DEFAULT_SCHEMA = "compose_core.efb_config_default/1"
DOWNSTREAM_PROVENANCE_SCHEMA = "compose_core.efb_downstream_provenance/1"
STALE_BINDING_SCHEMA = "compose_core.efb_stale_binding/1"
REPORT_SCHEMA = "compose_core.efb_report/1"
KG_SCHEMA = "compose_core.efb_kg_triples/1"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "dasel_go_binary",
    "yaml_hcl_kdl_parsers",
    "live_format_ingest_runtime",
)

DETERMINATION_KINDS: frozenset[str] = frozenset(
    {"explicit", "extension", "sniffed", "ambient_default", "unknown"}
)
CANONICAL_EXT_TO_FORMAT: dict[str, str] = {
    ".json": "json",
    ".xml": "xml",
    ".csv": "csv",
    ".ini": "ini",
    ".toml": "toml",
}
DESCOPED_EXT_TO_FORMAT: dict[str, str] = {
    ".yaml": "yaml",
    ".yml": "yaml",
    ".hcl": "hcl",
    ".kdl": "kdl",
}

BOUNDED_DEFAULT_FORMAT: str | None = None  # Never silently default to JSON!

_FAVOURABLE_CLAIM_TOKENS: frozenset[str] = frozenset(
    {
        "complete",
        "completeverified",
        "formatbindingcompleteverified",
        "clean",
        "explicit",
        "faithful",
        "consistent",
        "verified",
        "bound",
        "nocontradiction",
        "nounknown",
        "safe",
    }
)

_EFB_EXTRA_AFFIRMED_TERMS: tuple[str, ...] = (
    "format", "formats", "binding", "bindings", "bound", "explicit", "explicitly",
    "extension", "sniffed", "sniff", "shape", "check", "checked", "parsed",
    "document", "documents", "digest", "provenance", "downstream", "node",
    "nodes", "reconciled", "zero", "complete", "faithful", "clean",
    "consistent", "json", "toml", "csv", "xml", "ini", "contradiction",
    "contradictions", "unknown", "ambient", "default", "stale", "value", "values",
)

_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")
_XML_DECL_RE = re.compile(r"^\s*<\?xml\b([^?]*)\?>", re.IGNORECASE)
_XML_ATTR_RE = re.compile(r"""(\w+)\s*=\s*["']([^"']*)["']""")
_MAX_BOUND_INT = 1_000_000

_POLICY_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "min_document_count",
        "max_records",
        "require_all_inventories",
        "require_seals",
        "require_explicit_binding",
        "require_shape_check",
        "require_downstream_provenance",
        "allow_ambient_default",
        "allow_extension_guess",
        "allow_silent_json_fallback",
        "allow_config_default_override",
        "allow_regex_non_stdlib_parse",
        "allow_absence_claim",
        "trust_supplied_counts",
    }
)

_DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "min_document_count": 1,
    "max_records": 1000,
    "require_all_inventories": True,
    "require_seals": True,
    "require_explicit_binding": True,
    "require_shape_check": True,
    "require_downstream_provenance": True,
    "allow_ambient_default": False,
    "allow_extension_guess": False,
    "allow_silent_json_fallback": False,
    "allow_config_default_override": False,
    "allow_regex_non_stdlib_parse": False,
    "allow_absence_claim": False,
    "trust_supplied_counts": False,
}

# Exact 13 inventories tailored to Dasel #4.
_INV_PAIRS: tuple[tuple[str, str], ...] = (
    ("expected_document_ids", "declared_document_count"),
    ("expected_source_digest_ids", "declared_source_digest_count"),
    ("expected_declared_format_ids", "declared_format_record_count"),
    ("expected_determination_ids", "declared_determination_count"),
    ("expected_extension_ids", "declared_extension_count"),
    ("expected_sniff_evidence_ids", "declared_sniff_evidence_count"),
    ("expected_shape_check_ids", "declared_shape_check_count"),
    ("expected_parsed_node_ids", "declared_parsed_node_count"),
    ("expected_contradiction_ids", "declared_contradiction_count"),
    ("expected_unknown_format_ids", "declared_unknown_format_count"),
    ("expected_config_default_ids", "declared_config_default_count"),
    ("expected_downstream_provenance_ids", "declared_downstream_provenance_count"),
    ("expected_stale_binding_ids", "declared_stale_binding_count"),
)

_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "binding_run_id",
        "inventory_label",
        "recorded_at_utc",
        "zero_contradictions_expected",
        "zero_unknowns_expected",
        "inventory_seal",
    }
    | {k for pair in _INV_PAIRS for k in pair}
)

_DOC_ALLOWED_KEYS = frozenset(
    {
        "schema", "document_id", "binding_run_id", "label", "filename",
        "declared_format", "determination", "source_text", "source_digest",
        "expected_digest", "expected_xml_root", "claimed_label",
        "rationale_text", "recorded_at_utc", "expected_present", "document_seal",
    }
)
_SRC_DIG_ALLOWED_KEYS = frozenset(
    {"schema", "digest_id", "binding_run_id", "document_id", "source_digest", "observed_digest", "recorded_at_utc", "expected_present", "digest_seal"}
)
_FMT_ALLOWED_KEYS = frozenset(
    {"schema", "format_record_id", "binding_run_id", "document_id", "format_name", "is_stdlib", "recorded_at_utc", "expected_present", "format_record_seal"}
)
_DET_ALLOWED_KEYS = frozenset(
    {"schema", "determination_id", "binding_run_id", "document_id", "determination", "declared_format", "source_flag", "recorded_at_utc", "expected_present", "determination_seal"}
)
_EXT_ALLOWED_KEYS = frozenset(
    {"schema", "extension_id", "binding_run_id", "document_id", "extension", "implied_format", "matches_declared", "recorded_at_utc", "expected_present", "extension_seal"}
)
_SNIFF_ALLOWED_KEYS = frozenset(
    {"schema", "sniff_id", "binding_run_id", "document_id", "sniffed_format", "evidence_summary", "recorded_at_utc", "expected_present", "sniff_seal"}
)
_SHAPE_ALLOWED_KEYS = frozenset(
    {"schema", "shape_check_id", "binding_run_id", "document_id", "declared_format", "status", "detail", "recorded_at_utc", "expected_present", "shape_check_seal"}
)
_NODE_ALLOWED_KEYS = frozenset(
    {"schema", "node_id", "binding_run_id", "document_id", "path", "value_type", "recorded_at_utc", "expected_present", "node_seal"}
)
_CONTRA_ALLOWED_KEYS = frozenset(
    {"schema", "contradiction_id", "binding_run_id", "document_id", "kind", "detail", "recorded_at_utc", "expected_present", "contradiction_seal"}
)
_UNK_FMT_ALLOWED_KEYS = frozenset(
    {"schema", "unknown_format_id", "binding_run_id", "document_id", "raw_format", "reason", "recorded_at_utc", "expected_present", "unknown_format_seal"}
)
_CFG_DEF_ALLOWED_KEYS = frozenset(
    {"schema", "config_default_id", "binding_run_id", "config_path", "default_format", "active", "recorded_at_utc", "expected_present", "config_default_seal"}
)
_DOWN_PROV_ALLOWED_KEYS = frozenset(
    {
        "schema", "provenance_id", "binding_run_id", "document_id", "downstream_surface",
        "source_digest", "declared_format", "determination", "format_binding_seal",
        "has_provenance", "recorded_at_utc", "expected_present", "provenance_seal",
    }
)
_STALE_ALLOWED_KEYS = frozenset(
    {"schema", "stale_id", "binding_run_id", "document_id", "source_digest", "observed_digest", "reason_text", "recorded_at_utc", "expected_present", "stale_seal"}
)


class ExplicitFormatBindingFailure(ValueError):
    """Fail-closed exception for malformed format bindings, policy violations, or forged seals."""


# ---------------------------------------------------------------------------
# Strict helpers & seals
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_prefixed(prefix: str, payload: Mapping[str, Any], exclude: frozenset[str]) -> str:
    body = {k: v for k, v in payload.items() if k not in exclude}
    return f"{prefix}:{hashlib.sha256(_canonical_json(body).encode('utf-8')).hexdigest()}"


def compute_document_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("efbdoc", rec, frozenset({"document_seal"}))


def compute_source_digest_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("efbdg", rec, frozenset({"digest_seal"}))


def compute_declared_format_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("efbfm", rec, frozenset({"format_record_seal"}))


def compute_determination_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("efbdt", rec, frozenset({"determination_seal"}))


def compute_extension_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("efbex", rec, frozenset({"extension_seal"}))


def compute_sniff_evidence_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("efbsn", rec, frozenset({"sniff_seal"}))


def compute_shape_check_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("efbsh", rec, frozenset({"shape_check_seal"}))


def compute_parsed_node_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("efbnd", rec, frozenset({"node_seal"}))


def compute_contradiction_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("efbcn", rec, frozenset({"contradiction_seal"}))


def compute_unknown_format_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("efbun", rec, frozenset({"unknown_format_seal"}))


def compute_config_default_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("efbcf", rec, frozenset({"config_default_seal"}))


def compute_downstream_provenance_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("efbdp", rec, frozenset({"provenance_seal"}))


def compute_stale_binding_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("efbst", rec, frozenset({"stale_seal"}))


def compute_inventory_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("efbinv", rec, frozenset({"inventory_seal"}))


def compute_report_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("efbrpt", rec, frozenset({"report_seal"}))


def compute_format_binding_seal(*, document_id: str, source_digest: str, declared_format: str | None, determination: str) -> str:
    body = {
        "document_id": document_id,
        "source_digest": source_digest,
        "declared_format": declared_format,
        "determination": determination,
    }
    return f"efbbnd:{hashlib.sha256(_canonical_json(body).encode('utf-8')).hexdigest()}"


def _require_mapping(val: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(val, Mapping):
        raise ExplicitFormatBindingFailure(f"{field} must be a mapping")
    return val


def _require_str(val: Any, field: str, *, max_len: int = 256, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise ExplicitFormatBindingFailure(f"{field} must be a strict str")
    if not allow_empty and not val.strip():
        raise ExplicitFormatBindingFailure(f"{field} must be non-empty")
    if len(val) > max_len:
        raise ExplicitFormatBindingFailure(f"{field} exceeds max length {max_len}")
    return val


def _opt_str(val: Any, field: str, *, max_len: int = 256) -> str | None:
    if val is None:
        return None
    return _require_str(val, field, max_len=max_len)


def _require_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise ExplicitFormatBindingFailure(f"{field} must be a strict bool (string-bools/ints rejected)")
    return val


def _require_int(val: Any, field: str, *, lo: int = 0, hi: int = _MAX_BOUND_INT) -> int:
    if type(val) is not int:
        raise ExplicitFormatBindingFailure(f"{field} must be a strict int (bool/float/str rejected)")
    if val < lo or val > hi:
        raise ExplicitFormatBindingFailure(f"{field}={val} outside [{lo}, {hi}]")
    return val


def _check_finite_numbers(obj: Any, field: str = "root") -> None:
    if type(obj) is float and not math.isfinite(obj):
        raise ExplicitFormatBindingFailure(f"{field} contains non-finite float")
    if type(obj) is int and abs(obj) > 10**18:
        raise ExplicitFormatBindingFailure(f"{field} integer exceeds safe bound")
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if type(k) is not str:
                raise ExplicitFormatBindingFailure(f"{field} contains non-string key")
            _check_finite_numbers(v, f"{field}.{k}")
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            _check_finite_numbers(item, f"{field}[{idx}]")


def _check_allowed_keys(mapping: Mapping[str, Any], allowed: frozenset[str], field: str) -> None:
    unknown = sorted(set(mapping.keys()) - allowed)
    if unknown:
        raise ExplicitFormatBindingFailure(f"Unknown key(s) in {field}: {unknown}")


def _parse_iso_utc(raw: str, field: str) -> datetime:
    s = _require_str(raw, field, max_len=64).strip()
    if not _ISO_UTC_RE.match(s):
        raise ExplicitFormatBindingFailure(f"{field} is not strict ISO-8601 UTC: {raw!r}")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise ExplicitFormatBindingFailure(f"{field} invalid timestamp: {raw!r}") from exc
    return dt.astimezone(timezone.utc)


def _norm_surface_key(text: str) -> str:
    """Meaning-preserving normalizer for labels/rationale (case, punctuation, ws, curly quotes)."""
    t = _pg_normalize_surface(text)
    return re.sub(r"[^a-z0-9]+", "", t)


def _is_favourable_claim(label: str | None) -> bool:
    if label is None:
        return False
    norm = _norm_surface_key(label)
    if norm in _FAVOURABLE_CLAIM_TOKENS:
        return True
    pol = analyze_closed_polarity(
        label,
        role="generic",
        extra_allowed_terms=_EFB_EXTRA_AFFIRMED_TERMS,
        strict_affirmed=True,
    )
    if pol.polarity == "affirmed":
        return any(tok in norm for tok in ("complete", "clean", "explicit", "faithful", "verified", "bound", "consistent", "nocontradiction"))
    return False


_PLAIN_ASCII_SLUG_RE = re.compile(r"^[A-Za-z0-9._:/+\-]+$")


def _scan_text(text: str, field: str) -> None:
    hits = _shared_scan_secret_shapes(text)
    if hits:
        raise ExplicitFormatBindingFailure(f"Secret shape detected in {field}: {hits}")
    s = text.strip()
    if (
        field in ("binding_run_id", "declared_scope", "inventory.inventory_label", "declared_label")
        and _PLAIN_ASCII_SLUG_RE.match(s)
        and ("_" in s or "-" in s or "." in s or "/" in s)
        and not any(ord(ch) > 127 for ch in s)
        and "%" not in s
        and "\\x" not in s
        and "\\u" not in s
    ):
        return
    _, _, unk_enc = decode_obfuscated_variants(text)
    if unk_enc:
        raise ExplicitFormatBindingFailure(f"Obfuscated/unknown encoding detected in {field}")


def _validate_policy(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    if raw is None:
        return dict(_DEFAULT_POLICY)
    m = _require_mapping(raw, "policy")
    _check_allowed_keys(m, _POLICY_ALLOWED_KEYS, "policy")
    _check_finite_numbers(m, "policy")
    if "schema" in m and m["schema"] is not None and m["schema"] != POLICY_SCHEMA:
        raise ExplicitFormatBindingFailure(f"policy.schema must be {POLICY_SCHEMA}")
    eff = dict(_DEFAULT_POLICY)
    for k in ("min_document_count", "max_records"):
        if k in m and m[k] is not None:
            hi = 10000 if k == "max_records" else _MAX_BOUND_INT
            eff[k] = _require_int(m[k], f"policy.{k}", lo=1, hi=hi)
    # Non-weakening boolean floors (null falls back to bounded defaults, never weaker!).
    for must_true in (
        "require_all_inventories",
        "require_seals",
        "require_explicit_binding",
        "require_shape_check",
        "require_downstream_provenance",
    ):
        if must_true in m and m[must_true] is not None:
            v = _require_bool(m[must_true], f"policy.{must_true}")
            if not v:
                raise ExplicitFormatBindingFailure(f"policy.{must_true} cannot be weakened to False")
    for must_false in (
        "allow_ambient_default",
        "allow_extension_guess",
        "allow_silent_json_fallback",
        "allow_config_default_override",
        "allow_regex_non_stdlib_parse",
        "allow_absence_claim",
        "trust_supplied_counts",
    ):
        if must_false in m and m[must_false] is not None:
            v = _require_bool(m[must_false], f"policy.{must_false}")
            if v:
                raise ExplicitFormatBindingFailure(f"policy.{must_false} cannot be weakened to True")
    return eff


# ---------------------------------------------------------------------------
# Format extension, sniffing, and shape-check engine (pure stdlib, NO fallback)
# ---------------------------------------------------------------------------


def extract_filename_extension(filename: str | None) -> str:
    """Return lower-case file extension (e.g. '.json') or '' if extensionless."""
    if not filename or type(filename) is not str:
        return ""
    base = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if "." not in base or base.startswith(".") and base.count(".") == 1:
        return ""
    return "." + base.rsplit(".", 1)[-1].lower()


def _imply_format_from_extension(ext: str) -> tuple[str | None, str]:
    """Return ``(implied_format, status)`` where status is 'stdlib'|'descoped'|'none'|'unknown'."""
    if not ext:
        return None, "none"
    if ext in CANONICAL_EXT_TO_FORMAT:
        return CANONICAL_EXT_TO_FORMAT[ext], "stdlib"
    if ext in DESCOPED_EXT_TO_FORMAT:
        return DESCOPED_EXT_TO_FORMAT[ext], "descoped"
    return None, "unknown"


def _sniff_content_shape(source_text: str) -> tuple[str | None, str]:
    """Deterministic stdlib sniff evidence — NEVER used to silently pick a parser!

    Used solely to detect label-vs-shape contradictions (e.g. declared ``yaml``
    containing JSON subset, declared ``json`` containing XML/CSV/INI).
    """
    s = source_text.strip()
    if not s:
        return None, "empty_content"
    # 1) Strict JSON check (also detects JSON-that-is-valid-YAML-subset).
    if s[0] in "{[":
        _, _, err, _ = _parse_document("json", source_text)
        if err is None:
            return "json", "strict_json_object_or_array"
    # 2) XML check.
    if s.startswith("<?xml") or (s.startswith("<") and s.endswith(">")):
        _, _, err, _ = _parse_document("xml", source_text)
        if err is None:
            return "xml", "xml_declaration_or_root_element"
    # 3) TOML check (must parse strictly and contain '=' lines).
    if "=" in s and not s.startswith("["):
        _, _, err, _ = _parse_document("toml", source_text)
        if err is None:
            return "toml", "toml_key_value_syntax"
    # 4) INI check ([section] header + key=value).
    if s.startswith("[") and "=" in s:
        _, _, err, _ = _parse_document("ini", source_text)
        if err is None:
            return "ini", "ini_section_header_syntax"
    # 5) CSV heuristic (multi-line comma-separated with consistent column count >= 2).
    lines = [ln for ln in source_text.splitlines() if ln.strip()]
    if len(lines) >= 2 and "," in lines[0]:
        try:
            rows = list(csv.reader(io.StringIO(source_text)))
            if len(rows) >= 2 and len(rows[0]) >= 2:
                return "csv", f"csv_header_rows={len(rows)}"
        except csv.Error:
            pass
    # 6) YAML-like key: value indicator (never parsed!).
    if re.search(r"^[A-Za-z_][A-Za-z0-9_\-]*\s*:\s*", s, re.MULTILINE):
        return "yaml_like", "yaml_mapping_indicator_unparsed"
    return None, "unrecognized_content_shape"


def _check_xml_declaration_and_root(source_text: str, *, expected_root: str | None) -> list[tuple[str, str]]:
    """Inspect XML declaration encoding/version and root tag name."""
    issues: list[tuple[str, str]] = []
    m = _XML_DECL_RE.match(source_text)
    if m:
        attrs = {k.lower(): v for k, v in _XML_ATTR_RE.findall(m.group(1))}
        enc = attrs.get("encoding", "").lower()
        if enc and enc not in ("utf-8", "utf8"):
            issues.append(("xml_declaration_encoding_mismatch", f"xml declaration encoding={enc!r} differs from utf-8"))
        ver = attrs.get("version", "")
        if ver and ver not in ("1.0", "1.1"):
            issues.append(("xml_declaration_version_invalid", f"xml declaration version={ver!r}"))
    # Find root tag via stdlib ElementTree safely.
    try:
        import xml.etree.ElementTree as ET

        root = ET.fromstring(source_text)
        actual_root = root.tag.split("}", 1)[-1]
        if expected_root is not None and actual_root != expected_root:
            issues.append(("xml_root_tag_mismatch", f"expected_root={expected_root!r} actual_root={actual_root!r}"))
    except ET.ParseError as exc:
        issues.append(("xml_parse_error", str(exc)[:120]))
    return issues


def _check_csv_column_consistency(source_text: str) -> list[tuple[str, str]]:
    """Verify every non-empty CSV row has the same column count as the header."""
    issues: list[tuple[str, str]] = []
    try:
        rows = [r for r in csv.reader(io.StringIO(source_text)) if any(cell != "" for cell in r)]
    except csv.Error as exc:
        return [("csv_parse_error", str(exc)[:120])]
    if not rows:
        return [("csv_empty_rows", "no non-empty CSV rows")]
    header_len = len(rows[0])
    bad_rows = [(i + 1, len(r)) for i, r in enumerate(rows[1:], start=1) if len(r) != header_len]
    if bad_rows:
        issues.append(("csv_inconsistent_columns", f"header_cols={header_len} mismatched_rows={bad_rows[:5]}"))
    return issues


def _enumerate_parsed_paths(data: Any, prefix: str = "$", *, max_nodes: int = 256) -> list[tuple[str, str]]:
    """Deterministically enumerate ``(path, strict_type_name)`` nodes from parsed stdlib data."""
    out: list[tuple[str, str]] = []

    def _walk(obj: Any, path: str) -> None:
        if len(out) >= max_nodes:
            return
        if isinstance(obj, Mapping):
            out.append((path, "object"))
            for k in sorted(obj.keys(), key=str):
                _walk(obj[k], f"{path}.{k}")
        elif isinstance(obj, list):
            out.append((path, "array"))
            for idx, item in enumerate(obj):
                _walk(item, f"{path}[{idx}]")
        else:
            out.append((path, _strict_type_name(obj)))

    _walk(data, prefix)
    return out


# ---------------------------------------------------------------------------
# Record builders
# ---------------------------------------------------------------------------


def build_document_record(
    *,
    document_id: str,
    binding_run_id: str,
    label: str,
    filename: str | None,
    declared_format: str | None,
    determination: str,
    source_text: str,
    source_digest: str | None = None,
    expected_digest: str | None = None,
    expected_xml_root: str | None = None,
    claimed_label: str | None = None,
    rationale_text: str = "Document format binding verified and explicitly declared.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    src = _require_str(source_text, "source_text", max_len=200_000, allow_empty=True)
    dig = source_digest if source_digest is not None else compute_text_digest(src)
    exp = expected_digest if expected_digest is not None else dig
    rec: dict[str, Any] = {
        "schema": DOCUMENT_SCHEMA,
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "binding_run_id": _require_str(binding_run_id, "binding_run_id", max_len=128),
        "label": _require_str(label, "label", max_len=128),
        "filename": _opt_str(filename, "filename", max_len=256),
        "declared_format": _opt_str(declared_format, "declared_format", max_len=64),
        "determination": _require_str(determination, "determination", max_len=64),
        "source_text": src,
        "source_digest": _require_str(dig, "source_digest", max_len=128),
        "expected_digest": _require_str(exp, "expected_digest", max_len=128),
        "expected_xml_root": _opt_str(expected_xml_root, "expected_xml_root", max_len=128),
        "claimed_label": _opt_str(claimed_label, "claimed_label", max_len=128),
        "rationale_text": _require_str(rationale_text, "rationale_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["document_seal"] = compute_document_seal(rec)
    return rec


def build_source_digest_record(
    *,
    digest_id: str,
    binding_run_id: str,
    document_id: str,
    source_digest: str,
    observed_digest: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": SOURCE_DIGEST_SCHEMA,
        "digest_id": _require_str(digest_id, "digest_id", max_len=128),
        "binding_run_id": _require_str(binding_run_id, "binding_run_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "source_digest": _require_str(source_digest, "source_digest", max_len=128),
        "observed_digest": _require_str(observed_digest, "observed_digest", max_len=128),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["digest_seal"] = compute_source_digest_seal(rec)
    return rec


def build_declared_format_record(
    *,
    format_record_id: str,
    binding_run_id: str,
    document_id: str,
    format_name: str | None,
    is_stdlib: bool,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": DECLARED_FORMAT_SCHEMA,
        "format_record_id": _require_str(format_record_id, "format_record_id", max_len=128),
        "binding_run_id": _require_str(binding_run_id, "binding_run_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "format_name": _opt_str(format_name, "format_name", max_len=64),
        "is_stdlib": _require_bool(is_stdlib, "is_stdlib"),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["format_record_seal"] = compute_declared_format_seal(rec)
    return rec


def build_determination_record(
    *,
    determination_id: str,
    binding_run_id: str,
    document_id: str,
    determination: str,
    declared_format: str | None,
    source_flag: str | None = None,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": DETERMINATION_SCHEMA,
        "determination_id": _require_str(determination_id, "determination_id", max_len=128),
        "binding_run_id": _require_str(binding_run_id, "binding_run_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "determination": _require_str(determination, "determination", max_len=64),
        "declared_format": _opt_str(declared_format, "declared_format", max_len=64),
        "source_flag": _opt_str(source_flag, "source_flag", max_len=64),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["determination_seal"] = compute_determination_seal(rec)
    return rec


def build_extension_record(
    *,
    extension_id: str,
    binding_run_id: str,
    document_id: str,
    extension: str,
    implied_format: str | None,
    matches_declared: bool,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": EXTENSION_SCHEMA,
        "extension_id": _require_str(extension_id, "extension_id", max_len=128),
        "binding_run_id": _require_str(binding_run_id, "binding_run_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "extension": _require_str(extension, "extension", max_len=64, allow_empty=True),
        "implied_format": _opt_str(implied_format, "implied_format", max_len=64),
        "matches_declared": _require_bool(matches_declared, "matches_declared"),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["extension_seal"] = compute_extension_seal(rec)
    return rec


def build_sniff_evidence_record(
    *,
    sniff_id: str,
    binding_run_id: str,
    document_id: str,
    sniffed_format: str | None,
    evidence_summary: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": SNIFF_EVIDENCE_SCHEMA,
        "sniff_id": _require_str(sniff_id, "sniff_id", max_len=128),
        "binding_run_id": _require_str(binding_run_id, "binding_run_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "sniffed_format": _opt_str(sniffed_format, "sniffed_format", max_len=64),
        "evidence_summary": _require_str(evidence_summary, "evidence_summary", max_len=256),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["sniff_seal"] = compute_sniff_evidence_seal(rec)
    return rec


def build_shape_check_record(
    *,
    shape_check_id: str,
    binding_run_id: str,
    document_id: str,
    declared_format: str | None,
    status: str,
    detail: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": SHAPE_CHECK_SCHEMA,
        "shape_check_id": _require_str(shape_check_id, "shape_check_id", max_len=128),
        "binding_run_id": _require_str(binding_run_id, "binding_run_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "declared_format": _opt_str(declared_format, "declared_format", max_len=64),
        "status": _require_str(status, "status", max_len=32),
        "detail": _require_str(detail, "detail", max_len=256),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["shape_check_seal"] = compute_shape_check_seal(rec)
    return rec


def build_parsed_node_record(
    *,
    node_id: str,
    binding_run_id: str,
    document_id: str,
    path: str,
    value_type: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": PARSED_NODE_SCHEMA,
        "node_id": _require_str(node_id, "node_id", max_len=128),
        "binding_run_id": _require_str(binding_run_id, "binding_run_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "path": _require_str(path, "path", max_len=256),
        "value_type": _require_str(value_type, "value_type", max_len=32),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["node_seal"] = compute_parsed_node_seal(rec)
    return rec


def build_contradiction_record(
    *,
    contradiction_id: str,
    binding_run_id: str,
    document_id: str,
    kind: str,
    detail: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": CONTRADICTION_SCHEMA,
        "contradiction_id": _require_str(contradiction_id, "contradiction_id", max_len=128),
        "binding_run_id": _require_str(binding_run_id, "binding_run_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "kind": _require_str(kind, "kind", max_len=64),
        "detail": _require_str(detail, "detail", max_len=256),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["contradiction_seal"] = compute_contradiction_seal(rec)
    return rec


def build_unknown_format_record(
    *,
    unknown_format_id: str,
    binding_run_id: str,
    document_id: str,
    raw_format: str | None,
    reason: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": UNKNOWN_FORMAT_SCHEMA,
        "unknown_format_id": _require_str(unknown_format_id, "unknown_format_id", max_len=128),
        "binding_run_id": _require_str(binding_run_id, "binding_run_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "raw_format": _opt_str(raw_format, "raw_format", max_len=64),
        "reason": _require_str(reason, "reason", max_len=256),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["unknown_format_seal"] = compute_unknown_format_seal(rec)
    return rec


def build_config_default_record(
    *,
    config_default_id: str,
    binding_run_id: str,
    config_path: str,
    default_format: str,
    active: bool,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": CONFIG_DEFAULT_SCHEMA,
        "config_default_id": _require_str(config_default_id, "config_default_id", max_len=128),
        "binding_run_id": _require_str(binding_run_id, "binding_run_id", max_len=128),
        "config_path": _require_str(config_path, "config_path", max_len=256),
        "default_format": _require_str(default_format, "default_format", max_len=64),
        "active": _require_bool(active, "active"),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["config_default_seal"] = compute_config_default_seal(rec)
    return rec


def build_downstream_provenance_record(
    *,
    provenance_id: str,
    binding_run_id: str,
    document_id: str,
    downstream_surface: str,
    source_digest: str | None,
    declared_format: str | None,
    determination: str | None,
    format_binding_seal: str | None,
    has_provenance: bool = True,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": DOWNSTREAM_PROVENANCE_SCHEMA,
        "provenance_id": _require_str(provenance_id, "provenance_id", max_len=128),
        "binding_run_id": _require_str(binding_run_id, "binding_run_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "downstream_surface": _require_str(downstream_surface, "downstream_surface", max_len=64),
        "source_digest": _opt_str(source_digest, "source_digest", max_len=128),
        "declared_format": _opt_str(declared_format, "declared_format", max_len=64),
        "determination": _opt_str(determination, "determination", max_len=64),
        "format_binding_seal": _opt_str(format_binding_seal, "format_binding_seal", max_len=128),
        "has_provenance": _require_bool(has_provenance, "has_provenance"),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["provenance_seal"] = compute_downstream_provenance_seal(rec)
    return rec


def build_stale_binding_record(
    *,
    stale_id: str,
    binding_run_id: str,
    document_id: str,
    source_digest: str,
    observed_digest: str,
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": STALE_BINDING_SCHEMA,
        "stale_id": _require_str(stale_id, "stale_id", max_len=128),
        "binding_run_id": _require_str(binding_run_id, "binding_run_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "source_digest": _require_str(source_digest, "source_digest", max_len=128),
        "observed_digest": _require_str(observed_digest, "observed_digest", max_len=128),
        "reason_text": _require_str(reason_text, "reason_text", max_len=256),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["stale_seal"] = compute_stale_binding_seal(rec)
    return rec


def build_inventory_record(
    *,
    inventory_id: str,
    binding_run_id: str,
    recorded_at_utc: str,
    expected_document_ids: Sequence[str] | None = None,
    expected_source_digest_ids: Sequence[str] | None = None,
    expected_declared_format_ids: Sequence[str] | None = None,
    expected_determination_ids: Sequence[str] | None = None,
    expected_extension_ids: Sequence[str] | None = None,
    expected_sniff_evidence_ids: Sequence[str] | None = None,
    expected_shape_check_ids: Sequence[str] | None = None,
    expected_parsed_node_ids: Sequence[str] | None = None,
    expected_contradiction_ids: Sequence[str] | None = None,
    expected_unknown_format_ids: Sequence[str] | None = None,
    expected_config_default_ids: Sequence[str] | None = None,
    expected_downstream_provenance_ids: Sequence[str] | None = None,
    expected_stale_binding_ids: Sequence[str] | None = None,
    zero_contradictions_expected: bool = False,
    zero_unknowns_expected: bool = False,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_str(inventory_id, "inventory_id", max_len=128),
        "binding_run_id": _require_str(binding_run_id, "binding_run_id", max_len=128),
        "inventory_label": _opt_str(inventory_label, "inventory_label", max_len=128),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "zero_contradictions_expected": _require_bool(zero_contradictions_expected, "zero_contradictions_expected"),
        "zero_unknowns_expected": _require_bool(zero_unknowns_expected, "zero_unknowns_expected"),
    }
    vals = {
        "expected_document_ids": expected_document_ids,
        "expected_source_digest_ids": expected_source_digest_ids,
        "expected_declared_format_ids": expected_declared_format_ids,
        "expected_determination_ids": expected_determination_ids,
        "expected_extension_ids": expected_extension_ids,
        "expected_sniff_evidence_ids": expected_sniff_evidence_ids,
        "expected_shape_check_ids": expected_shape_check_ids,
        "expected_parsed_node_ids": expected_parsed_node_ids,
        "expected_contradiction_ids": expected_contradiction_ids,
        "expected_unknown_format_ids": expected_unknown_format_ids,
        "expected_config_default_ids": expected_config_default_ids,
        "expected_downstream_provenance_ids": expected_downstream_provenance_ids,
        "expected_stale_binding_ids": expected_stale_binding_ids,
    }
    for list_k, cnt_k in _INV_PAIRS:
        v = vals[list_k]
        if v is not None:
            clean = [_require_str(x, f"inventory.{list_k}[]", max_len=128) for x in v]
            rec[list_k] = clean
            rec[cnt_k] = len(set(clean))
    rec["inventory_seal"] = compute_inventory_seal(rec)
    return rec


# ---------------------------------------------------------------------------
# Core evaluator
# ---------------------------------------------------------------------------


def _ingest_collection(
    raw_items: Sequence[Mapping[str, Any]] | None,
    *,
    name: str,
    schema: str,
    allowed_keys: frozenset[str],
    id_key: str,
    seal_key: str,
    seal_fn: Any,
    binding_run_id: str,
    max_records: int,
    as_of_dt: datetime,
    refusals: list[str],
    contradictions: list[str],
    reasons: list[str],
) -> tuple[dict[str, dict[str, Any]], int]:
    if raw_items is None:
        return {}, 0
    if not isinstance(raw_items, (list, tuple)):
        raise ExplicitFormatBindingFailure(f"{name} must be a list")
    if len(raw_items) > max_records:
        raise ExplicitFormatBindingFailure(f"{name} length {len(raw_items)} exceeds max_records={max_records}")
    out: dict[str, dict[str, Any]] = {}
    dup_count = 0
    for idx, item in enumerate(raw_items):
        m = _require_mapping(item, f"{name}[{idx}]")
        _check_allowed_keys(m, allowed_keys, f"{name}[{idx}]")
        _check_finite_numbers(m, f"{name}[{idx}]")
        if m.get("schema") != schema:
            raise ExplicitFormatBindingFailure(f"{name}[{idx}].schema must be {schema}")
        if m.get("binding_run_id") != binding_run_id:
            refusals.append("cross_run_replay_refused")
            contradictions.append(f"cross_run_binding:{name}[{idx}]")
        rid = _require_str(m.get(id_key), f"{name}[{idx}].{id_key}", max_len=128)
        ts = _parse_iso_utc(m.get("recorded_at_utc"), f"{name}[{idx}].recorded_at_utc")
        if ts > as_of_dt:
            reasons.append("future_dated_record")
            refusals.append("future_dated_record_refused")
        if seal_key not in m or m[seal_key] is None:
            raise ExplicitFormatBindingFailure(f"Missing seal {seal_key} in {name}[{idx}]")
        expected_seal = seal_fn(m)
        if m[seal_key] != expected_seal:
            raise ExplicitFormatBindingFailure(f"Seal mismatch in {name}[{idx}] ({rid})")
        _require_bool(m.get("expected_present", True), f"{name}[{idx}].expected_present")
        if rid in out:
            dup_count += 1
            refusals.append("duplicate_record_id_refused")
            contradictions.append(f"duplicate_id:{name}:{rid}")
            continue
        out[rid] = dict(m)
    return out, dup_count


def evaluate_explicit_format_binding(
    *,
    binding_run_id: str,
    inventory: Mapping[str, Any] | None,
    documents: Sequence[Mapping[str, Any]] | None,
    source_digests: Sequence[Mapping[str, Any]] | None = None,
    declared_formats: Sequence[Mapping[str, Any]] | None = None,
    determinations: Sequence[Mapping[str, Any]] | None = None,
    extensions: Sequence[Mapping[str, Any]] | None = None,
    sniff_evidence: Sequence[Mapping[str, Any]] | None = None,
    shape_checks: Sequence[Mapping[str, Any]] | None = None,
    parsed_nodes: Sequence[Mapping[str, Any]] | None = None,
    contradictions_records: Sequence[Mapping[str, Any]] | None = None,
    unknown_formats: Sequence[Mapping[str, Any]] | None = None,
    config_defaults: Sequence[Mapping[str, Any]] | None = None,
    downstream_provenance: Sequence[Mapping[str, Any]] | None = None,
    stale_bindings: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    as_of_utc: str,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    absence_claimed: bool = False,
) -> dict[str, Any]:
    """Strictly evaluate explicit format bindings across all 13 inventories and shape checks."""
    rid = _require_str(binding_run_id, "binding_run_id", max_len=128)
    _scan_text(rid, "binding_run_id")
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc")
    eff_policy = _validate_policy(policy)
    abs_claimed = _require_bool(absence_claimed, "absence_claimed")

    safe_declared_label, lbl_redacted = _shared_redact_identifier_label(declared_label)
    lbl_str = _opt_str(declared_label, "declared_label", max_len=128)
    scope_str = _opt_str(declared_scope, "declared_scope", max_len=64)

    refusals: list[str] = []
    contradictions: list[str] = []
    reasons: list[str] = []
    caveats: list[str] = []

    if lbl_redacted:
        refusals.append("identifier_label_refused")
        contradictions.append("identifier_label_redacted:declared_label")
    if lbl_str is not None:
        _scan_text(lbl_str, "declared_label")
    if scope_str is not None:
        _scan_text(scope_str, "declared_scope")
    if abs_claimed:
        refusals.append("absence_claim_refused")
        contradictions.append("absence_claimable_is_always_false")

    # Validate inventory record (all 13 inventories)
    inv_map: dict[str, Any] | None = None
    zero_contra_exp = False
    zero_unk_exp = False
    label_only_inv = False
    missing_inv_count = 0

    if inventory is None:
        missing_inv_count += 1
        reasons.append("missing_inventory")
    else:
        inv_raw = _require_mapping(inventory, "inventory")
        _check_allowed_keys(inv_raw, _INVENTORY_KEYS, "inventory")
        _check_finite_numbers(inv_raw, "inventory")
        if inv_raw.get("schema") != INVENTORY_SCHEMA:
            raise ExplicitFormatBindingFailure(f"inventory.schema must be {INVENTORY_SCHEMA}")
        if "inventory_seal" not in inv_raw or inv_raw["inventory_seal"] is None:
            raise ExplicitFormatBindingFailure("Missing inventory_seal in inventory")
        if inv_raw["inventory_seal"] != compute_inventory_seal(inv_raw):
            raise ExplicitFormatBindingFailure("Seal mismatch in inventory")
        if inv_raw.get("binding_run_id") != rid:
            refusals.append("cross_run_replay_refused")
            contradictions.append("cross_run_binding:inventory")
        _parse_iso_utc(inv_raw.get("recorded_at_utc"), "inventory.recorded_at_utc")
        inv_map = dict(inv_raw)
        if inv_map.get("inventory_label") is not None:
            ilbl = _require_str(inv_map["inventory_label"], "inventory.inventory_label", max_len=128)
            _scan_text(ilbl, "inventory.inventory_label")
            _, ilbl_red = _shared_redact_identifier_label(ilbl)
            if ilbl_red:
                inv_map["inventory_label"] = "[REDACTED_IDENTIFIER_LABEL]"
                refusals.append("identifier_label_refused")
                contradictions.append("identifier_label_redacted:inventory_label")
        zero_contra_exp = _require_bool(inv_map.get("zero_contradictions_expected", False), "inventory.zero_contradictions_expected")
        zero_unk_exp = _require_bool(inv_map.get("zero_unknowns_expected", False), "inventory.zero_unknowns_expected")
        for list_k, cnt_k in _INV_PAIRS:
            lst = inv_map.get(list_k)
            cnt = inv_map.get(cnt_k)
            if lst is None or cnt is None:
                label_only_inv = True
                reasons.append("label_only_inventory_unverified")
                caveats.append(f"inventory_missing:{list_k}")
                continue
            if not isinstance(lst, (list, tuple)):
                raise ExplicitFormatBindingFailure(f"inventory.{list_k} must be a list")
            cnt_i = _require_int(cnt, f"inventory.{cnt_k}", lo=0)
            clean_ids = [_require_str(x, f"inventory.{list_k}[]", max_len=128) for x in lst]
            if len(clean_ids) != len(set(clean_ids)):
                refusals.append("duplicate_inventory_id_refused")
                contradictions.append(f"duplicate_inventory:{list_k}")
            if len(set(clean_ids)) != cnt_i:
                refusals.append("inventory_count_mismatch_refused")
                contradictions.append(f"inventory_count_mismatch:{list_k}")

    # Reference inventory weakening check
    if reference_inventory is not None:
        ref_inv = _require_mapping(reference_inventory, "reference_inventory")
        _check_allowed_keys(ref_inv, _INVENTORY_KEYS, "reference_inventory")
        if inv_map is not None:
            for list_k, _ in _INV_PAIRS:
                r_ids = set(ref_inv.get(list_k) or [])
                a_ids = set(inv_map.get(list_k) or [])
                if a_ids < r_ids:
                    refusals.append("inventory_weakening_refused")
                    contradictions.append(f"inventory_weakened:{list_k}")

    max_rec = eff_policy["max_records"]
    doc_map, d1 = _ingest_collection(documents, name="documents", schema=DOCUMENT_SCHEMA, allowed_keys=_DOC_ALLOWED_KEYS, id_key="document_id", seal_key="document_seal", seal_fn=compute_document_seal, binding_run_id=rid, max_records=max_rec, as_of_dt=as_of_dt, refusals=refusals, contradictions=contradictions, reasons=reasons)
    sdg_map, d2 = _ingest_collection(source_digests, name="source_digests", schema=SOURCE_DIGEST_SCHEMA, allowed_keys=_SRC_DIG_ALLOWED_KEYS, id_key="digest_id", seal_key="digest_seal", seal_fn=compute_source_digest_seal, binding_run_id=rid, max_records=max_rec, as_of_dt=as_of_dt, refusals=refusals, contradictions=contradictions, reasons=reasons)
    fmt_map, d3 = _ingest_collection(declared_formats, name="declared_formats", schema=DECLARED_FORMAT_SCHEMA, allowed_keys=_FMT_ALLOWED_KEYS, id_key="format_record_id", seal_key="format_record_seal", seal_fn=compute_declared_format_seal, binding_run_id=rid, max_records=max_rec, as_of_dt=as_of_dt, refusals=refusals, contradictions=contradictions, reasons=reasons)
    det_map, d4 = _ingest_collection(determinations, name="determinations", schema=DETERMINATION_SCHEMA, allowed_keys=_DET_ALLOWED_KEYS, id_key="determination_id", seal_key="determination_seal", seal_fn=compute_determination_seal, binding_run_id=rid, max_records=max_rec, as_of_dt=as_of_dt, refusals=refusals, contradictions=contradictions, reasons=reasons)
    ext_map, d5 = _ingest_collection(extensions, name="extensions", schema=EXTENSION_SCHEMA, allowed_keys=_EXT_ALLOWED_KEYS, id_key="extension_id", seal_key="extension_seal", seal_fn=compute_extension_seal, binding_run_id=rid, max_records=max_rec, as_of_dt=as_of_dt, refusals=refusals, contradictions=contradictions, reasons=reasons)
    snf_map, d6 = _ingest_collection(sniff_evidence, name="sniff_evidence", schema=SNIFF_EVIDENCE_SCHEMA, allowed_keys=_SNIFF_ALLOWED_KEYS, id_key="sniff_id", seal_key="sniff_seal", seal_fn=compute_sniff_evidence_seal, binding_run_id=rid, max_records=max_rec, as_of_dt=as_of_dt, refusals=refusals, contradictions=contradictions, reasons=reasons)
    shp_map, d7 = _ingest_collection(shape_checks, name="shape_checks", schema=SHAPE_CHECK_SCHEMA, allowed_keys=_SHAPE_ALLOWED_KEYS, id_key="shape_check_id", seal_key="shape_check_seal", seal_fn=compute_shape_check_seal, binding_run_id=rid, max_records=max_rec, as_of_dt=as_of_dt, refusals=refusals, contradictions=contradictions, reasons=reasons)
    nod_map, d8 = _ingest_collection(parsed_nodes, name="parsed_nodes", schema=PARSED_NODE_SCHEMA, allowed_keys=_NODE_ALLOWED_KEYS, id_key="node_id", seal_key="node_seal", seal_fn=compute_parsed_node_seal, binding_run_id=rid, max_records=max_rec, as_of_dt=as_of_dt, refusals=refusals, contradictions=contradictions, reasons=reasons)
    cnt_map, d9 = _ingest_collection(contradictions_records, name="contradictions_records", schema=CONTRADICTION_SCHEMA, allowed_keys=_CONTRA_ALLOWED_KEYS, id_key="contradiction_id", seal_key="contradiction_seal", seal_fn=compute_contradiction_seal, binding_run_id=rid, max_records=max_rec, as_of_dt=as_of_dt, refusals=refusals, contradictions=contradictions, reasons=reasons)
    unk_map, d10 = _ingest_collection(unknown_formats, name="unknown_formats", schema=UNKNOWN_FORMAT_SCHEMA, allowed_keys=_UNK_FMT_ALLOWED_KEYS, id_key="unknown_format_id", seal_key="unknown_format_seal", seal_fn=compute_unknown_format_seal, binding_run_id=rid, max_records=max_rec, as_of_dt=as_of_dt, refusals=refusals, contradictions=contradictions, reasons=reasons)
    cfg_map, d11 = _ingest_collection(config_defaults, name="config_defaults", schema=CONFIG_DEFAULT_SCHEMA, allowed_keys=_CFG_DEF_ALLOWED_KEYS, id_key="config_default_id", seal_key="config_default_seal", seal_fn=compute_config_default_seal, binding_run_id=rid, max_records=max_rec, as_of_dt=as_of_dt, refusals=refusals, contradictions=contradictions, reasons=reasons)
    dpv_map, d12 = _ingest_collection(downstream_provenance, name="downstream_provenance", schema=DOWNSTREAM_PROVENANCE_SCHEMA, allowed_keys=_DOWN_PROV_ALLOWED_KEYS, id_key="provenance_id", seal_key="provenance_seal", seal_fn=compute_downstream_provenance_seal, binding_run_id=rid, max_records=max_rec, as_of_dt=as_of_dt, refusals=refusals, contradictions=contradictions, reasons=reasons)
    stl_map, d13 = _ingest_collection(stale_bindings, name="stale_bindings", schema=STALE_BINDING_SCHEMA, allowed_keys=_STALE_ALLOWED_KEYS, id_key="stale_id", seal_key="stale_seal", seal_fn=compute_stale_binding_seal, binding_run_id=rid, max_records=max_rec, as_of_dt=as_of_dt, refusals=refusals, contradictions=contradictions, reasons=reasons)
    duplicate_record_count = d1 + d2 + d3 + d4 + d5 + d6 + d7 + d8 + d9 + d10 + d11 + d12 + d13

    # Active config-file defaults (e.g. ~/dasel.yaml default_format) => contradiction risk!
    active_config_defaults: list[str] = []
    for cid in sorted(cfg_map):
        cm = cfg_map[cid]
        if cm["active"]:
            active_config_defaults.append(cid)
            reasons.append("config_default_contradiction_risk")
            caveats.append(f"config_default_active:{cid}:{cm['default_format']}")

    # Duplicate content/label detection under surface-form normalization
    seen_doc_sigs: set[tuple[str, str]] = set()
    for did in sorted(doc_map):
        dm = doc_map[did]
        sig = (_norm_surface_key(dm["label"]), dm["source_digest"])
        if sig in seen_doc_sigs:
            refusals.append("duplicate_document_under_transform_refused")
            contradictions.append(f"duplicate_document_transform:{did}")
        seen_doc_sigs.add(sig)

    # Index auxiliary records by document_id
    sdg_by_doc: dict[str, list[dict[str, Any]]] = {}
    for rec in sdg_map.values():
        sdg_by_doc.setdefault(rec["document_id"], []).append(rec)
    dpv_by_doc: dict[str, list[dict[str, Any]]] = {}
    for rec in dpv_map.values():
        dpv_by_doc.setdefault(rec["document_id"], []).append(rec)
    det_by_doc: dict[str, list[dict[str, Any]]] = {}
    for rec in det_map.values():
        det_by_doc.setdefault(rec["document_id"], []).append(rec)
    fmt_by_doc: dict[str, list[dict[str, Any]]] = {}
    for rec in fmt_map.values():
        fmt_by_doc.setdefault(rec["document_id"], []).append(rec)
    ext_by_doc: dict[str, list[dict[str, Any]]] = {}
    for rec in ext_map.values():
        ext_by_doc.setdefault(rec["document_id"], []).append(rec)
    shp_by_doc: dict[str, list[dict[str, Any]]] = {}
    for rec in shp_map.values():
        shp_by_doc.setdefault(rec["document_id"], []).append(rec)
    snf_by_doc: dict[str, list[dict[str, Any]]] = {}
    for rec in snf_map.values():
        snf_by_doc.setdefault(rec["document_id"], []).append(rec)

    # Per-document deterministic evaluation (every document classified into EXACTLY ONE bucket!)
    explicit_docs: set[str] = set()
    extension_docs: set[str] = set()
    sniffed_docs: set[str] = set()
    ambient_docs: set[str] = set()
    unknown_docs: set[str] = set()

    clean_shape_docs: set[str] = set()
    contradictory_shape_docs: set[str] = set()
    stale_docs: set[str] = set()
    missing_prov_docs: set[str] = set()
    ambiguous_polarity_count = 0
    doc_fav_claimed = False
    total_xml_constructs_present = 0
    total_xml_constructs_represented = 0
    total_xml_dropped_count = 0
    total_xml_redacted_construct_count = 0
    doc_audits: list[dict[str, Any]] = []

    for did in sorted(doc_map):
        dm = doc_map[did]
        src_text = dm["source_text"]
        computed_dig = compute_text_digest(src_text)
        declared_dig = dm["source_digest"]
        expected_dig = dm["expected_digest"]
        dec_fmt = dm.get("declared_format")
        det_kind = dm["determination"]
        filename = dm.get("filename")
        ext = extract_filename_extension(filename)
        ext_fmt, ext_status = _imply_format_from_extension(ext)

        _scan_text(dm["label"], f"documents[{did}].label")
        _scan_text(dm["rationale_text"], f"documents[{did}].rationale_text")
        if _pg_is_degenerate_text(dm["label"]):
            refusals.append("degenerate_document_label_refused")
            contradictions.append(f"degenerate_label:{did}")

        # Check closed-set polarity on rationale_text
        r_pol = analyze_closed_polarity(
            dm["rationale_text"],
            role="generic",
            extra_allowed_terms=_EFB_EXTRA_AFFIRMED_TERMS + (did, dm["label"]),
            strict_affirmed=True,
        )
        if r_pol.polarity == "negated":
            refusals.append("negated_document_rationale_refused")
            contradictions.append(f"negated_rationale:{did}")
        elif r_pol.polarity != "affirmed":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_document_polarity")
            caveats.append(f"doc_polarity:{did}:{r_pol.shape}")

        if dm.get("claimed_label") is not None:
            _scan_text(dm["claimed_label"], f"documents[{did}].claimed_label")
            if _is_favourable_claim(dm["claimed_label"]):
                doc_fav_claimed = True

        # Digest integrity & staleness check
        if not _DIGEST_RE.match(declared_dig) or not _DIGEST_RE.match(expected_dig):
            refusals.append("invalid_digest_refused")
            contradictions.append(f"invalid_digest:{did}")
        if computed_dig != declared_dig:
            refusals.append("source_digest_mismatch_refused")
            contradictions.append(f"source_digest_mismatch:{did}")
        if declared_dig != expected_dig:
            stale_docs.add(did)
            reasons.append("stale_format_binding")
            caveats.append(f"stale_binding:{did}")

        for sd in sdg_by_doc.get(did, []):
            if sd["source_digest"] != computed_dig or sd["observed_digest"] != computed_dig:
                stale_docs.add(did)
                reasons.append("stale_format_binding")

        # Strict determination classification (EVERY doc exactly once!)
        doc_issues: list[str] = []
        if det_kind not in DETERMINATION_KINDS:
            unknown_docs.add(did)
            doc_issues.append(f"undeclared_determination:{det_kind}")
            refusals.append("undeclared_determination_refused")
            contradictions.append(f"undeclared_determination:{did}:{det_kind}")
        elif dec_fmt is None or dec_fmt not in STDLIB_FORMATS:
            unknown_docs.add(did)
            if dec_fmt in NON_STDLIB_DESCOPED_FORMATS:
                doc_issues.append(f"non_stdlib_format_descoped:{dec_fmt}")
                reasons.append("non_stdlib_format_descoped")
            else:
                doc_issues.append(f"unsupported_or_alias_format:{dec_fmt}")
                reasons.append("unsupported_or_alias_format")
        elif det_kind == "explicit":
            explicit_docs.add(did)
        elif det_kind == "extension":
            extension_docs.add(did)
            reasons.append("extension_determined_format")
        elif det_kind == "sniffed":
            sniffed_docs.add(did)
            reasons.append("sniffed_format")
        elif det_kind == "ambient_default":
            ambient_docs.add(did)
            reasons.append("ambient_default_format")
        else:
            unknown_docs.add(did)
            reasons.append("unknown_determination")

        # Extension check (extensionless or mismatched extension!)
        if not ext and det_kind == "extension":
            doc_issues.append("extension_determination_without_extension")
            contradictions.append(f"extensionless_extension_claim:{did}")
            refusals.append("extension_mismatch_refused")
        elif ext and ext_status == "stdlib" and dec_fmt in STDLIB_FORMATS and ext_fmt != dec_fmt:
            doc_issues.append(f"extension_format_mismatch:ext={ext_fmt}:declared={dec_fmt}")
            contradictions.append(f"extension_mismatch:{did}:{ext}!={dec_fmt}")
            refusals.append("extension_mismatch_refused")
        elif ext and ext_status == "descoped" and dec_fmt in STDLIB_FORMATS:
            doc_issues.append(f"extension_descoped_mismatch:ext={ext_fmt}:declared={dec_fmt}")
            contradictions.append(f"extension_mismatch:{did}:{ext}!={dec_fmt}")
            refusals.append("extension_mismatch_refused")
        elif not ext and det_kind == "unknown":
            reasons.append("extensionless_unbound_input")

        # Sniff & shape check (label vs shape — shape governs!)
        sniffed_fmt, sniff_note = _sniff_content_shape(src_text)
        shape_status = "unknown"
        parsed_data: Any = None
        xml_meta_doc: dict[str, Any] = {
            "constructs_present": 0,
            "constructs_represented": 0,
            "dropped_count": 0,
            "dropped_constructs": [],
            "redacted_construct_count": 0,
            "reconciled": True,
        }
        if dec_fmt == "yaml" and sniffed_fmt == "json":
            doc_issues.append("declared_yaml_contains_json_subset")
            contradictions.append(f"label_vs_shape:{did}:declared_yaml_valid_json_subset")
            shape_status = "contradictory"
        elif dec_fmt in STDLIB_FORMATS:
            parsed_data, dup_keys, parse_err, p_meta = _parse_document(dec_fmt, src_text)
            if dec_fmt == "xml":
                xml_audit = audit_xml_constructs(src_text)
                xml_meta_doc = {
                    "constructs_present": int(xml_audit["constructs_present"]),
                    "constructs_represented": int(xml_audit["constructs_represented"]),
                    "dropped_count": int(xml_audit["dropped_count"]),
                    "dropped_constructs": list(xml_audit["dropped_constructs"]),
                    "redacted_construct_count": int(xml_audit["redacted_construct_count"]),
                    "reconciled": bool(xml_audit["reconciled"]),
                }
                total_xml_constructs_present += xml_meta_doc["constructs_present"]
                total_xml_constructs_represented += xml_meta_doc["constructs_represented"]
                total_xml_dropped_count += xml_meta_doc["dropped_count"]
                total_xml_redacted_construct_count += xml_meta_doc["redacted_construct_count"]
                if xml_meta_doc["dropped_count"] > 0:
                    reasons.append("xml_constructs_dropped_lossy")
                    for dc in xml_meta_doc["dropped_constructs"]:
                        caveats.append(f"xml_dropped:{did}:{dc.get('kind')}@{dc.get('line')}:{dc.get('col')}")
                if xml_meta_doc["redacted_construct_count"] > 0:
                    refusals.append("secret_shape_detected_refused")
                    for sck in sorted(set(xml_audit.get("secret_construct_kinds", []))):
                        contradictions.append(f"secret_shape:xml_construct:{did}:{sck}")
            elif isinstance(p_meta, Mapping) and int(p_meta.get("dropped_count", 0)) > 0:
                total_xml_dropped_count += int(p_meta["dropped_count"])
                reasons.append("xml_constructs_dropped_lossy")
            if parse_err is not None:
                doc_issues.append(f"parse_failed:{parse_err}")
                contradictions.append(f"label_vs_shape:{did}:parse_failed_under_{dec_fmt}")
                shape_status = "contradictory"
            else:
                if dup_keys:
                    doc_issues.append(f"duplicate_keys_detected:{len(dup_keys)}")
                    contradictions.append(f"duplicate_keys:{did}:{len(dup_keys)}")
                    shape_status = "contradictory"
                if dec_fmt == "xml":
                    for knd, dtl in _check_xml_declaration_and_root(src_text, expected_root=dm.get("expected_xml_root")):
                        doc_issues.append(f"{knd}:{dtl}")
                        contradictions.append(f"xml_shape:{did}:{knd}")
                        shape_status = "contradictory"
                elif dec_fmt == "csv":
                    for knd, dtl in _check_csv_column_consistency(src_text):
                        doc_issues.append(f"{knd}:{dtl}")
                        contradictions.append(f"csv_shape:{did}:{knd}")
                        shape_status = "contradictory"
                if sniffed_fmt in STDLIB_FORMATS and sniffed_fmt != dec_fmt:
                    doc_issues.append(f"sniffed_mismatch:sniffed={sniffed_fmt}:declared={dec_fmt}")
                    contradictions.append(f"label_vs_shape:{did}:sniffed_{sniffed_fmt}_vs_declared_{dec_fmt}")
                    shape_status = "contradictory"
                if shape_status != "contradictory":
                    shape_status = "clean"
        else:
            shape_status = "unknown"

        if shape_status == "clean" and not doc_issues:
            clean_shape_docs.add(did)
        elif shape_status == "contradictory":
            contradictory_shape_docs.add(did)

        # Cross-check declared_formats, determinations, extensions, sniff_evidence, shape_checks records
        for fr in fmt_by_doc.get(did, []):
            if fr["format_name"] != dec_fmt:
                refusals.append("declared_format_record_mismatch_refused")
                contradictions.append(f"format_record_mismatch:{did}")
        for dr in det_by_doc.get(did, []):
            if dr["determination"] != det_kind or dr["declared_format"] != dec_fmt:
                refusals.append("determination_record_mismatch_refused")
                contradictions.append(f"determination_record_mismatch:{did}")
            # Ambient default can NEVER be upgraded to explicit!
            if det_kind == "ambient_default" and dr["determination"] == "explicit":
                refusals.append("ambient_upgraded_to_explicit_refused")
                contradictions.append(f"ambient_upgraded:{did}")
        for er in ext_by_doc.get(did, []):
            if er["extension"] != ext or er["implied_format"] != ext_fmt:
                refusals.append("extension_record_mismatch_refused")
                contradictions.append(f"extension_record_mismatch:{did}")
        for sr in snf_by_doc.get(did, []):
            if sr["sniffed_format"] != sniffed_fmt:
                refusals.append("sniff_record_mismatch_refused")
                contradictions.append(f"sniff_record_mismatch:{did}")
            if sr["evidence_summary"] != sniff_note:
                refusals.append("sniff_evidence_summary_mismatch_refused")
                contradictions.append(f"sniff_evidence_summary_mismatch:{did}")
        for shr in shp_by_doc.get(did, []):
            if shr["status"] == "clean" and shape_status != "clean":
                refusals.append("shape_check_label_contradiction_refused")
                contradictions.append(f"shape_check_claimed_clean:{did}")
            _scan_text(shr["detail"], f"shape_checks[{shr['shape_check_id']}].detail")
            if _pg_is_degenerate_text(shr["detail"]):
                refusals.append("degenerate_shape_check_detail_refused")
                contradictions.append(f"degenerate_shape_check_detail:{shr['shape_check_id']}")
            else:
                sh_pol = analyze_closed_polarity(
                    shr["detail"],
                    role="generic",
                    extra_allowed_terms=_EFB_EXTRA_AFFIRMED_TERMS + ("under",),
                    strict_affirmed=True,
                )
                if sh_pol.polarity == "negated":
                    refusals.append("negated_shape_check_detail_refused")
                    contradictions.append(f"negated_shape_check_detail:{shr['shape_check_id']}")
                elif sh_pol.polarity != "affirmed":
                    ambiguous_polarity_count += 1
                    reasons.append("ambiguous_shape_check_detail_polarity")
                    caveats.append(f"shape_detail_polarity:{shr['shape_check_id']}:{sh_pol.shape}")

        # Downstream format provenance check
        binding_seal = compute_format_binding_seal(
            document_id=did,
            source_digest=declared_dig,
            declared_format=dec_fmt,
            determination=det_kind,
        )
        dp_recs = dpv_by_doc.get(did, [])
        if not dp_recs:
            missing_prov_docs.add(did)
            reasons.append("missing_downstream_format_provenance")
        else:
            for dpr in dp_recs:
                if (
                    not dpr["has_provenance"]
                    or dpr["source_digest"] != declared_dig
                    or dpr["declared_format"] != dec_fmt
                    or dpr["determination"] != det_kind
                    or dpr["format_binding_seal"] != binding_seal
                ):
                    missing_prov_docs.add(did)
                    reasons.append("downstream_format_provenance_mismatch")
                    caveats.append(f"downstream_prov_mismatch:{dpr['provenance_id']}")

        doc_audits.append(
            {
                "document_id": did,
                "declared_format": dec_fmt,
                "determination": det_kind,
                "extension": ext,
                "implied_extension_format": ext_fmt,
                "sniffed_format": sniffed_fmt,
                "sniff_note": sniff_note,
                "shape_status": shape_status,
                "source_digest": declared_dig,
                "expected_digest": expected_dig,
                "format_binding_seal": binding_seal,
                "parsed_node_count": len(_enumerate_parsed_paths(parsed_data)) if parsed_data is not None else 0,
                "xml_constructs_present": xml_meta_doc["constructs_present"],
                "xml_constructs_represented": xml_meta_doc["constructs_represented"],
                "xml_dropped_count": xml_meta_doc["dropped_count"],
                "xml_dropped_constructs": xml_meta_doc["dropped_constructs"],
                "xml_constructs_reconciled": xml_meta_doc["reconciled"],
                "xml_redacted_construct_count": xml_meta_doc["redacted_construct_count"],
                "issues": sorted(set(doc_issues)),
                "absence_claimable": False,
            }
        )

    # Reconciliation checks: declared_documents == explicit + extension + sniffed + ambient_default + unknown
    bucket_sum = len(explicit_docs) + len(extension_docs) + len(sniffed_docs) + len(ambient_docs) + len(unknown_docs)
    partition_reconciled = (len(doc_map) == bucket_sum) and (
        len(explicit_docs | extension_docs | sniffed_docs | ambient_docs | unknown_docs) == len(doc_map)
    )
    shape_checked_total = len(clean_shape_docs) + len(contradictory_shape_docs)

    # Verify all 13 declared inventories vs actual deduped IDs
    actual_sets: dict[str, set[str]] = {
        "expected_document_ids": set(doc_map.keys()),
        "expected_source_digest_ids": set(sdg_map.keys()),
        "expected_declared_format_ids": set(fmt_map.keys()),
        "expected_determination_ids": set(det_map.keys()),
        "expected_extension_ids": set(ext_map.keys()),
        "expected_sniff_evidence_ids": set(snf_map.keys()),
        "expected_shape_check_ids": set(shp_map.keys()),
        "expected_parsed_node_ids": set(nod_map.keys()),
        "expected_contradiction_ids": set(cnt_map.keys()),
        "expected_unknown_format_ids": set(unk_map.keys()),
        "expected_config_default_ids": set(cfg_map.keys()),
        "expected_downstream_provenance_ids": set(dpv_map.keys()),
        "expected_stale_binding_ids": set(stl_map.keys()),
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

    # Empty contradiction / unknown set => unknown unless declared zero AND reconciled!
    if len(cnt_map) == 0 and not contradictory_shape_docs and not zero_contra_exp:
        reasons.append("empty_contradictions_unverified")
    if len(unk_map) == 0 and not unknown_docs and not zero_unk_exp:
        reasons.append("empty_unknowns_unverified")

    # Cross-check declared contradiction/unknown records cover detected contradictions/unknowns
    contra_doc_ids = {r["document_id"] for r in cnt_map.values()}
    if contradictory_shape_docs - contra_doc_ids:
        reasons.append("unrecorded_contradiction_detected")
    unk_doc_ids = {r["document_id"] for r in unk_map.values()}
    if unknown_docs - unk_doc_ids:
        reasons.append("unrecorded_unknown_format_detected")

    # Subset presented as whole/fleet scope check
    if scope_str is not None and is_fleet_whole_scope(scope_str) and (
        unknown_docs or ambient_docs or contradictory_shape_docs or missing_prov_docs or stale_docs
    ):
        refusals.append("subset_presented_as_whole_refused")
        contradictions.append(f"whole_scope_claim_with_gaps:{scope_str}")

    if len(doc_map) < eff_policy["min_document_count"]:
        reasons.append("below_min_document_count_floor")

    # Favourable label vs shape (shape ALWAYS governs!)
    has_non_clean = bool(
        refusals
        or contradictory_shape_docs
        or unknown_docs
        or ambient_docs
        or extension_docs
        or sniffed_docs
        or active_config_defaults
        or stale_docs
        or missing_prov_docs
        or missing_inv_count
        or label_only_inv
        or not partition_reconciled
        or ambiguous_polarity_count
        or total_xml_dropped_count > 0
    )
    global_fav = _is_favourable_claim(lbl_str) or doc_fav_claimed
    if global_fav and has_non_clean:
        refusals.append("favourable_label_contradicted_refused")
        contradictions.append("favourable_label_contradicted_by_format_shape")
    elif global_fav:
        refusals.append("favourable_label_uncontradicted_refused")
        contradictions.append("favourable_label_cannot_stand_uncontradicted")

    # Derive verdict strictly from shape (never trusting labels!)
    if refusals:
        verdict = "blocked_format_binding_violation"
    elif ambiguous_polarity_count > 0:
        verdict = "unknown_polarity"
    elif not doc_map or inv_map is None or label_only_inv or missing_inv_count > 0 or not partition_reconciled:
        verdict = "unknown_incomplete"
    elif "empty_contradictions_unverified" in reasons or "empty_unknowns_unverified" in reasons:
        verdict = "unknown_incomplete"
    elif contradictory_shape_docs:
        verdict = "blocked_format_binding_violation"
    elif stale_docs:
        verdict = "unknown_stale_binding"
    elif unknown_docs and not explicit_docs:
        verdict = "unknown_unsupported_format"
    elif (ambient_docs or active_config_defaults) and not (explicit_docs and (unknown_docs or extension_docs or sniffed_docs)):
        verdict = "unknown_ambient_default"
    elif missing_prov_docs and not (unknown_docs or extension_docs or sniffed_docs or ambient_docs):
        verdict = "unknown_missing_provenance"
    elif unknown_docs or ambient_docs or extension_docs or sniffed_docs or missing_prov_docs or active_config_defaults or total_xml_dropped_count > 0:
        verdict = "partial_format_binding"
    else:
        verdict = "format_binding_complete_verified"

    # Universal shared record-binding guard gate for format_binding_complete_verified!
    if verdict == "format_binding_complete_verified" and lbl_str is not None:
        if _pg_is_degenerate_text(lbl_str):
            refusals.append("degenerate_declared_label_refused")
            contradictions.append("degenerate_declared_label")
            verdict = "blocked_format_binding_violation"
        else:
            lbl_pol = analyze_closed_polarity(
                lbl_str,
                role="generic",
                extra_allowed_terms=_EFB_EXTRA_AFFIRMED_TERMS,
                strict_affirmed=True,
            )
            if lbl_pol.polarity == "negated":
                refusals.append("negated_declared_label_refused")
                contradictions.append("negated_declared_label")
                verdict = "blocked_format_binding_violation"
            elif lbl_pol.polarity != "affirmed":
                ambiguous_polarity_count += 1
                reasons.append("ambiguous_declared_label_polarity")
                verdict = "unknown_polarity"

    if verdict == "format_binding_complete_verified":
        contract = _RBG_CONTRACTS.get("explicit_format_binding")
        guard_records = {
            "documents": list(doc_map.values()),
            "declared_formats": list(fmt_map.values()),
            "determinations": list(det_map.values()),
            "downstream_provenance": list(dpv_map.values()),
            "sniff_evidence": list(snf_map.values()),
            "shape_checks": list(shp_map.values()),
        }
        rb_res = (
            _rbg_verify(contract, guard_records, inventory=inv_map, as_of_utc=as_of_utc)
            if contract is not None
            else None
        )
        verdict, rb_findings = _rbg_guard_complete(
            surface="explicit_format_binding",
            candidate_verdict=verdict,
            complete_verdicts=frozenset({"format_binding_complete_verified"}),
            binding_result=rb_res,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_polarity",
            blocked_verdict="blocked_format_binding_violation",
        )
        for rf in rb_findings:
            reasons.append(f"rbg:{rf.reason}")
            if rf.severity == "block":
                refusals.append(f"rbg_{rf.reason}_refused")
                contradictions.append(f"rbg:{rf.collection}.{rf.record_id}.{rf.field}:{rf.reason}")

    denom = {
        "declared_document_count": len(doc_map),
        "explicit_bound_count": len(explicit_docs),
        "extension_bound_count": len(extension_docs),
        "sniffed_count": len(sniffed_docs),
        "ambient_defaulted_count": len(ambient_docs),
        "unknown_unsupported_count": len(unknown_docs),
        "partition_reconciled": partition_reconciled,
        "shape_checked_total": shape_checked_total,
        "clean_shape_check_count": len(clean_shape_docs),
        "contradictory_shape_check_count": len(contradictory_shape_docs),
        "parsed_node_record_count": len(nod_map),
        "contradiction_record_count": len(cnt_map),
        "unknown_format_record_count": len(unk_map),
        "config_default_count": len(cfg_map),
        "active_config_default_count": len(active_config_defaults),
        "downstream_provenance_count": len(dpv_map),
        "missing_provenance_count": len(missing_prov_docs),
        "stale_binding_count": len(stale_docs),
        "duplicate_record_count": duplicate_record_count,
        "missing_inventory_count": missing_inv_count,
        "xml_constructs_present": total_xml_constructs_present,
        "xml_constructs_represented": total_xml_constructs_represented,
        "xml_dropped_count": total_xml_dropped_count,
        "xml_redacted_construct_count": total_xml_redacted_construct_count,
        "xml_constructs_reconciled": (total_xml_constructs_present == total_xml_constructs_represented + total_xml_dropped_count),
    }

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "binding_run_id": rid,
        "as_of_utc": as_of_utc,
        "verdict": verdict,
        "complete": verdict == "format_binding_complete_verified",
        "bounded_default_format": BOUNDED_DEFAULT_FORMAT,
        "config_default_present": bool(active_config_defaults),
        "offline_records_only": True,
        "live_probe_executed": False,
        "absence_claimable": False,
        "declared_label": safe_declared_label,
        "declared_scope": scope_str,
        "label_redacted": lbl_redacted,
        "policy": eff_policy,
        "denominator": denom,
        "documents": doc_audits,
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


def verify_efb_report(
    report: Mapping[str, Any],
    *,
    source_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal and (when source_kwargs given) re-derive verdicts/counts strictly."""
    if not isinstance(report, Mapping):
        raise ExplicitFormatBindingFailure("report must be a mapping")
    if "report_seal" not in report or report["report_seal"] is None:
        raise ExplicitFormatBindingFailure("Missing report_seal in report")
    if report["report_seal"] != compute_report_seal(report):
        raise ExplicitFormatBindingFailure("Seal mismatch in report")
    if report.get("absence_claimable") is not False:
        raise ExplicitFormatBindingFailure("absence_claimable must be strictly False")
    if source_kwargs is not None:
        rederived = evaluate_explicit_format_binding(**source_kwargs)
        if rederived["report_seal"] != report["report_seal"] or rederived["verdict"] != report["verdict"]:
            raise ExplicitFormatBindingFailure(
                f"Source re-derivation disagrees: supplied={report['verdict']} rederived={rederived['verdict']}"
            )
        return rederived
    # No-source internal cross-check summary vs per-document records.
    denom = report.get("denominator") or {}
    docs = report.get("documents") or []
    if not isinstance(docs, list) or denom.get("declared_document_count") != len(docs):
        raise ExplicitFormatBindingFailure("No-source summary count disagrees with per-document records")
    return dict(report)


def project_to_portal_hub(report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    verified = verify_efb_report(report, source_kwargs=source_kwargs)
    return {
        "surface": "portal_hub",
        "binding_run_id": verified["binding_run_id"],
        "verdict": verified["verdict"],
        "format_binding_complete_verified": verified["verdict"] == "format_binding_complete_verified",
        "config_default_present": bool(verified["config_default_present"]),
        "verification_mode": "source_rederived" if source_kwargs is not None else "no_source_downgraded",
        "absence_claimable": False,
        "report_seal": verified["report_seal"],
    }


def project_to_model_gateway(report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    verified = verify_efb_report(report, source_kwargs=source_kwargs)
    allow_ingest = verified["verdict"] == "format_binding_complete_verified" and not verified["config_default_present"]
    return {
        "surface": "model_gateway",
        "binding_run_id": verified["binding_run_id"],
        "verdict": verified["verdict"],
        "allow_format_ingest": allow_ingest,
        "bounded_default_format": None,
        "verification_mode": "source_rederived" if source_kwargs is not None else "no_source_downgraded",
        "absence_claimable": False,
        "report_seal": verified["report_seal"],
    }


def project_to_policy_compile(report: Mapping[str, Any], *, source_kwargs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    verified = verify_efb_report(report, source_kwargs=source_kwargs)
    clean = verified["verdict"] == "format_binding_complete_verified" and not verified["refusals"]
    return {
        "surface": "policy_compile",
        "binding_run_id": verified["binding_run_id"],
        "verdict": verified["verdict"],
        "compile_format_binding_clean": clean,
        "verification_mode": "source_rederived" if source_kwargs is not None else "no_source_downgraded",
        "absence_claimable": False,
        "report_seal": verified["report_seal"],
    }


def export_efb_kg_triples(
    report: Mapping[str, Any],
    *,
    source_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Export verified explicit-format-binding verdicts and counts verbatim to KG triples."""
    verified = verify_efb_report(report, source_kwargs=source_kwargs)
    verdict = verified["verdict"]
    mode = "source_rederived"
    if source_kwargs is None:
        mode = "no_source_unverified"
        if verdict == "format_binding_complete_verified":
            verdict = "unknown_unverified_no_source"

    subj = f"efb:{verified['binding_run_id']}"
    d = verified["denominator"]
    triples: list[dict[str, str]] = [
        {"subject": subj, "predicate": "efb_verdict", "object": str(verdict)},
        {"subject": subj, "predicate": "efb_verification_mode", "object": mode},
        {"subject": subj, "predicate": "efb_declared_document_count", "object": str(d["declared_document_count"])},
        {"subject": subj, "predicate": "efb_explicit_bound_count", "object": str(d["explicit_bound_count"])},
        {"subject": subj, "predicate": "efb_extension_bound_count", "object": str(d["extension_bound_count"])},
        {"subject": subj, "predicate": "efb_sniffed_count", "object": str(d["sniffed_count"])},
        {"subject": subj, "predicate": "efb_ambient_defaulted_count", "object": str(d["ambient_defaulted_count"])},
        {"subject": subj, "predicate": "efb_unknown_unsupported_count", "object": str(d["unknown_unsupported_count"])},
        {"subject": subj, "predicate": "efb_contradictory_shape_check_count", "object": str(d["contradictory_shape_check_count"])},
        {"subject": subj, "predicate": "efb_active_config_default_count", "object": str(d["active_config_default_count"])},
        {"subject": subj, "predicate": "efb_missing_provenance_count", "object": str(d["missing_provenance_count"])},
        {"subject": subj, "predicate": "efb_stale_binding_count", "object": str(d["stale_binding_count"])},
        {"subject": subj, "predicate": "efb_config_default_present", "object": str(bool(verified["config_default_present"])).lower()},
        {"subject": subj, "predicate": "efb_absence_claimable", "object": "false"},
        {"subject": subj, "predicate": "efb_report_seal", "object": str(verified["report_seal"])},
    ]
    return {
        "schema": KG_SCHEMA,
        "port": "kg_triples/1",
        "verification_mode": mode,
        "absence_claimable": False,
        "triple_count": len(triples),
        "triples": triples,
    }
