"""Dasel #1: Cross-format conversion loss ledger (never 'seamless').

Pure-stdlib offline evaluator that audits structured-format conversion claims
across JSON, XML, CSV, INI, TOML, YAML, HCL, and KDL without adopting any Go
binary, third-party parser, or regex fallback:

- **Format honesty**: YAML, HCL, and KDL have no Python stdlib parser and stay
  explicitly ``unknown_unsupported_format`` / de-scoped (never regex-parsed,
  never silently defaulted to JSON). TOML is read-only in stdlib (no writer).
- **Whole-record binding**: routes every ``conversion_complete_verified``
  decision through ``_compose.record_binding_guard`` (identity, refs, closed-
  set polarity, state/timestamps, and inventory denominator).
- **11-inventory reconciliation**: documents, source_formats, target_formats,
  converter_versions, nodes, loss_classes, dropped, transformed,
  unrepresentable, round_trip_diffs, and failed_documents. Every document is
  counted exactly once; failed documents remain in the denominator; node
  accounting enforces ``nodes_in == nodes_out + dropped + transformed``.
- **No 'seamless' / 'lossless' label override**: favourable labels contradicted
  by any recorded loss, drop, transformation, unrepresentable value, round-trip
  diff, or failed document are refused.
- **Unrepresentable values**: nested map -> INI, non-map INI root, non-string
  XML leaf, null -> TOML, datetime precision loss, and TOML write targets block
  or stay explicitly declared — never silently stringified/coerced.
- **Round-trip proof**: round-trip equality is never inferred from one-way
  conversion success; digests (and inline JSON payloads when supplied) are
  compared semantically with differences enumerated.
- **Unkeyed tamper-evident seals**: declared SHA-256 checksums re-derived from
  source records; forged/re-sealed disagreements raise
  ``ConversionLossLedgerFailure`` or export ``unknown`` (never raw ``KeyError``).
- ``absence_claimable: False`` on every verdict, record, projection, and KG
  triple.

Zero third-party dependencies. Never executes input data.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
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
    ONTOLOGY_SURFACE_CONTRACTS as _RBG_CONTRACTS,
    guard_complete_verdict as _rbg_guard_complete,
    verify_record_bindings as _rbg_verify,
)
from .scope_tokens import is_fleet_whole_scope
from .secret_shape_guard import (
    redact_identifier_label as _shared_redact_identifier_label,
    scan_secret_shapes as _shared_scan_secret_shapes,
)

# ---------------------------------------------------------------------------
# Schemas, constants, closed enums
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.cll_policy/1"
INVENTORY_SCHEMA = "compose_core.cll_inventory/1"
FORMAT_SCHEMA = "compose_core.cll_format/1"
CONVERTER_VERSION_SCHEMA = "compose_core.cll_converter_version/1"
DOCUMENT_SCHEMA = "compose_core.cll_document/1"
NODE_SCHEMA = "compose_core.cll_node/1"
LOSS_SCHEMA = "compose_core.cll_loss_record/1"
DROPPED_SCHEMA = "compose_core.cll_dropped_node/1"
TRANSFORMED_SCHEMA = "compose_core.cll_transformed_node/1"
UNREPRESENTABLE_SCHEMA = "compose_core.cll_unrepresentable/1"
ROUND_TRIP_DIFF_SCHEMA = "compose_core.cll_round_trip_diff/1"
FAILED_DOC_SCHEMA = "compose_core.cll_failed_document/1"
REPORT_SCHEMA = "compose_core.cll_report/1"
KG_SCHEMA = "compose_core.cll_kg_triples/1"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "dasel_go_binary",
    "yaml_hcl_kdl_parsers",
    "live_format_conversion_runtime",
)

STDLIB_READ_FORMATS: frozenset[str] = frozenset({"json", "xml", "csv", "ini", "toml"})
STDLIB_WRITE_FORMATS: frozenset[str] = frozenset({"json", "xml", "csv", "ini"})
NON_STDLIB_DESCOPED_FORMATS: frozenset[str] = frozenset({"yaml", "hcl", "kdl"})
ALL_KNOWN_FORMATS: frozenset[str] = STDLIB_READ_FORMATS | NON_STDLIB_DESCOPED_FORMATS

LOSS_CLASSES: tuple[str, ...] = (
    "comment",
    "order",
    "anchor",
    "attribute",
    "type",
    "precision",
    "duplicate-key",
    "empty-vs-null",
)
LOSS_CLASS_SET: frozenset[str] = frozenset(LOSS_CLASSES)

UNREPRESENTABLE_KINDS: frozenset[str] = frozenset(
    {
        "nested_map_to_ini",
        "ini_non_map_root",
        "non_string_xml_leaf",
        "null_to_toml",
        "datetime_precision",
        "toml_write_unsupported",
        "anchor_alias_target",
        "duplicate_key_collision",
        "unsupported_type",
    }
)
UNREPRESENTABLE_DISPOSITIONS: frozenset[str] = frozenset(
    {"blocked", "declared_loss", "silent_coercion"}
)
DOC_STATUSES: frozenset[str] = frozenset({"converted", "failed", "partial", "blocked"})
NODE_DISPOSITIONS: frozenset[str] = frozenset({"preserved", "dropped", "transformed", "unrepresentable"})
ROUND_TRIP_STATUSES: frozenset[str] = frozenset({"equal", "diff_detected", "not_run", "failed"})

_FAVOURABLE_CLAIM_TOKENS: frozenset[str] = frozenset(
    {
        "seamless",
        "lossless",
        "faithful",
        "perfect",
        "zeroloss",
        "noloss",
        "exactcopy",
        "identical",
        "completeverified",
        "conversioncompleteverified",
    }
)

_CLL_EXTRA_AFFIRMED_TERMS: tuple[str, ...] = (
    "conversion", "converted", "format", "formats", "node", "nodes",
    "faithful", "lossless", "equal", "equality", "zero", "expected",
    "unmodified", "semantically", "structurally", "converter", "round-trip",
    "roundtrip", "document", "documents", "json", "xml", "csv", "ini", "toml",
    "accounted", "attribute", "attributes", "comment", "comments", "anchor",
    "anchors", "precision", "empty", "null", "reconcile", "reconciled",
)

_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")
_MAX_BOUND_INT = 1_000_000

_POLICY_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "min_document_count",
        "max_records",
        "require_all_inventories",
        "require_round_trip_when_claimed",
        "require_node_reconciliation",
        "require_seals",
        "allow_seamless_label_override",
        "allow_silent_coercion",
        "allow_regex_non_stdlib_parse",
        "skip_loss_accounting",
        "trust_supplied_counts",
    }
)

_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "audit_id",
        "inventory_label",
        "recorded_at_utc",
        "expected_document_ids",
        "expected_source_format_ids",
        "expected_target_format_ids",
        "expected_converter_version_ids",
        "expected_node_ids",
        "expected_loss_class_ids",
        "expected_dropped_ids",
        "expected_transformed_ids",
        "expected_unrepresentable_ids",
        "expected_round_trip_diff_ids",
        "expected_failed_document_ids",
        "declared_document_count",
        "declared_source_format_count",
        "declared_target_format_count",
        "declared_converter_version_count",
        "declared_node_count",
        "declared_loss_count",
        "declared_dropped_count",
        "declared_transformed_count",
        "declared_unrepresentable_count",
        "declared_round_trip_diff_count",
        "declared_failed_document_count",
        "expected_loss_classes_covered",
        "zero_loss_expected",
        "inventory_seal",
    }
)

_INV_PAIRS: tuple[tuple[str, str], ...] = (
    ("expected_document_ids", "declared_document_count"),
    ("expected_source_format_ids", "declared_source_format_count"),
    ("expected_target_format_ids", "declared_target_format_count"),
    ("expected_converter_version_ids", "declared_converter_version_count"),
    ("expected_node_ids", "declared_node_count"),
    ("expected_loss_class_ids", "declared_loss_count"),
    ("expected_dropped_ids", "declared_dropped_count"),
    ("expected_transformed_ids", "declared_transformed_count"),
    ("expected_unrepresentable_ids", "declared_unrepresentable_count"),
    ("expected_round_trip_diff_ids", "declared_round_trip_diff_count"),
    ("expected_failed_document_ids", "declared_failed_document_count"),
)

_DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "min_document_count": 1,
    "max_records": 1000,
    "require_all_inventories": True,
    "require_round_trip_when_claimed": True,
    "require_node_reconciliation": True,
    "require_seals": True,
    "allow_seamless_label_override": False,
    "allow_silent_coercion": False,
    "allow_regex_non_stdlib_parse": False,
    "skip_loss_accounting": False,
    "trust_supplied_counts": False,
}

_FORMAT_ALLOWED_KEYS = frozenset(
    {"schema", "format_id", "audit_id", "format_name", "side", "parser_kind", "recorded_at_utc", "expected_present", "format_seal"}
)
_VERSION_ALLOWED_KEYS = frozenset(
    {"schema", "version_id", "audit_id", "converter_name", "version", "recorded_at_utc", "expected_present", "version_seal"}
)
_DOC_ALLOWED_KEYS = frozenset(
    {
        "schema",
        "document_id",
        "audit_id",
        "label",
        "source_format_id",
        "target_format_id",
        "converter_version_id",
        "source_format",
        "target_format",
        "converter_version",
        "source_digest",
        "target_digest",
        "round_trip_claimed",
        "round_trip_status",
        "round_trip_digest",
        "source_payload",
        "target_payload",
        "round_trip_payload",
        "nodes_in",
        "nodes_out",
        "dropped_count",
        "transformed_count",
        "doc_status",
        "claimed_label",
        "rationale_text",
        "recorded_at_utc",
        "expected_present",
        "document_seal",
    }
)
_NODE_ALLOWED_KEYS = frozenset(
    {
        "schema",
        "node_id",
        "audit_id",
        "document_id",
        "path",
        "source_digest",
        "node_type",
        "disposition",
        "recorded_at_utc",
        "expected_present",
        "node_seal",
    }
)
_LOSS_ALLOWED_KEYS = frozenset(
    {
        "schema",
        "loss_id",
        "audit_id",
        "document_id",
        "node_id",
        "loss_class",
        "path",
        "declared_note",
        "recorded_at_utc",
        "expected_present",
        "loss_seal",
    }
)
_DROPPED_ALLOWED_KEYS = frozenset(
    {
        "schema",
        "dropped_id",
        "audit_id",
        "document_id",
        "node_id",
        "path",
        "loss_class",
        "reason_text",
        "recorded_at_utc",
        "expected_present",
        "dropped_seal",
    }
)
_TRANSFORMED_ALLOWED_KEYS = frozenset(
    {
        "schema",
        "transformed_id",
        "audit_id",
        "document_id",
        "node_id",
        "path",
        "from_type",
        "to_type",
        "loss_class",
        "reason_text",
        "recorded_at_utc",
        "expected_present",
        "transformed_seal",
    }
)
_UNREP_ALLOWED_KEYS = frozenset(
    {
        "schema",
        "unrepresentable_id",
        "audit_id",
        "document_id",
        "node_id",
        "path",
        "kind",
        "target_format",
        "disposition",
        "silent_coercion",
        "reason_text",
        "recorded_at_utc",
        "expected_present",
        "unrepresentable_seal",
    }
)
_RTD_ALLOWED_KEYS = frozenset(
    {
        "schema",
        "diff_id",
        "audit_id",
        "document_id",
        "path",
        "loss_class",
        "before_kind",
        "after_kind",
        "reason_text",
        "recorded_at_utc",
        "expected_present",
        "diff_seal",
    }
)
_FAILED_ALLOWED_KEYS = frozenset(
    {
        "schema",
        "failed_id",
        "audit_id",
        "document_id",
        "stage",
        "error_kind",
        "reason_text",
        "recorded_at_utc",
        "expected_present",
        "failed_seal",
    }
)


class ConversionLossLedgerFailure(ValueError):
    """Fail-closed exception for malformed inputs, policy violations, or forged seals."""


# ---------------------------------------------------------------------------
# Strict helpers & seals
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_prefixed(prefix: str, payload: Mapping[str, Any], exclude: frozenset[str]) -> str:
    body = {k: v for k, v in payload.items() if k not in exclude}
    digest = hashlib.sha256(_canonical_json(body).encode("utf-8")).hexdigest()
    return f"{prefix}:{digest}"


def compute_format_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("cllfmt", rec, frozenset({"format_seal"}))


def compute_version_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("cllver", rec, frozenset({"version_seal"}))


def compute_document_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("clldoc", rec, frozenset({"document_seal"}))


def compute_node_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("cllnod", rec, frozenset({"node_seal"}))


def compute_loss_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("clllos", rec, frozenset({"loss_seal"}))


def compute_dropped_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("clldrp", rec, frozenset({"dropped_seal"}))


def compute_transformed_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("clltrn", rec, frozenset({"transformed_seal"}))


def compute_unrepresentable_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("cllunr", rec, frozenset({"unrepresentable_seal"}))


def compute_round_trip_diff_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("cllrtd", rec, frozenset({"diff_seal"}))


def compute_failed_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("cllfld", rec, frozenset({"failed_seal"}))


def compute_inventory_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("cllinv", rec, frozenset({"inventory_seal"}))


def compute_report_seal(report: Mapping[str, Any]) -> str:
    return _sha256_prefixed("cllrpt", report, frozenset({"report_seal"}))


def _check_allowed_keys(mapping: Mapping[str, Any], allowed: frozenset[str], label: str) -> None:
    extra = sorted(k for k in mapping.keys() if k not in allowed)
    if extra:
        raise ConversionLossLedgerFailure(f"Unknown key(s) in {label}: {extra}")


def _require_mapping(raw: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise ConversionLossLedgerFailure(f"{label} must be a mapping")
    return raw


def _require_bool(raw: Any, label: str) -> bool:
    if type(raw) is not bool:
        raise ConversionLossLedgerFailure(f"{label} must be a strict bool")
    return raw


def _require_nonneg_int(raw: Any, label: str, *, allow_zero: bool = True, max_val: int = _MAX_BOUND_INT) -> int:
    if type(raw) is not int:
        raise ConversionLossLedgerFailure(f"{label} must be a strict int (got {type(raw).__name__})")
    if isinstance(raw, bool):
        raise ConversionLossLedgerFailure(f"{label} cannot be a bool")
    if raw < (0 if allow_zero else 1):
        raise ConversionLossLedgerFailure(f"{label} out of range (must be >= {0 if allow_zero else 1})")
    if raw > max_val:
        raise ConversionLossLedgerFailure(f"{label} exceeds bounded maximum {max_val}")
    return raw


def _require_str(raw: Any, label: str, *, allow_empty: bool = False, max_len: int = 1024) -> str:
    if type(raw) is not str:
        raise ConversionLossLedgerFailure(f"{label} must be a strict str")
    if not allow_empty and not raw.strip():
        raise ConversionLossLedgerFailure(f"{label} must be non-empty")
    if len(raw) > max_len:
        raise ConversionLossLedgerFailure(f"{label} exceeds max length {max_len}")
    return raw


def _opt_str(raw: Any, label: str, *, max_len: int = 1024) -> str | None:
    if raw is None:
        return None
    return _require_str(raw, label, allow_empty=False, max_len=max_len)


def _check_finite_numbers(obj: Any, label: str) -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            raise ConversionLossLedgerFailure(f"{label} contains non-finite float")
    elif isinstance(obj, int):
        if abs(obj) > 10**18:
            raise ConversionLossLedgerFailure(f"{label} contains huge unbounded integer")
    elif isinstance(obj, Mapping):
        for k, v in obj.items():
            _check_finite_numbers(v, f"{label}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _check_finite_numbers(v, f"{label}[{i}]")


def parse_iso_utc(raw: Any, label: str) -> datetime:
    s = _require_str(raw, label, max_len=64).strip()
    if not _ISO_UTC_RE.match(s):
        raise ConversionLossLedgerFailure(f"{label} must be strict ISO-8601 UTC")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise ConversionLossLedgerFailure(f"{label} invalid timestamp: {exc}") from exc
    return dt.astimezone(timezone.utc)


def _norm_key(raw: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", raw.lower())


def _norm_format(raw: str) -> str:
    s = _pg_normalize_surface(raw)
    s = re.sub(r"[^a-z0-9]+", "", s)
    aliases = {
        "yml": "yaml",
        "htm": "xml",
        "xhtml": "xml",
        "tsv": "csv",
        "cfg": "ini",
        "conf": "ini",
    }
    return aliases.get(s, s)


def _norm_loss_class(raw: str) -> str:
    s = _pg_normalize_surface(raw)
    s = s.replace("_", "-").replace(" ", "-")
    s = re.sub(r"-+", "-", s).strip("-")
    aliases = {
        "comments": "comment",
        "key-order": "order",
        "ordering": "order",
        "anchors": "anchor",
        "alias": "anchor",
        "aliases": "anchor",
        "attributes": "attribute",
        "attr": "attribute",
        "types": "type",
        "typing": "type",
        "datetime-precision": "precision",
        "decimal-precision": "precision",
        "duplicate-keys": "duplicate-key",
        "dup-key": "duplicate-key",
        "empty-null": "empty-vs-null",
    }
    return aliases.get(s, s)


def _is_favourable_claim(label: str | None) -> bool:
    if not label:
        return False
    compact = _norm_key(label)
    if compact in _FAVOURABLE_CLAIM_TOKENS:
        return True
    for tok in ("seamless", "lossless", "zeroloss", "noloss", "faithful", "perfect"):
        if tok in compact:
            return True
    return False


def _validate_policy(raw: Mapping[str, Any] | None, label: str = "policy") -> dict[str, Any]:
    if raw is None:
        return dict(_DEFAULT_POLICY)
    pol = _require_mapping(raw, label)
    _check_allowed_keys(pol, _POLICY_ALLOWED_KEYS, label)
    _check_finite_numbers(pol, label)
    out = dict(_DEFAULT_POLICY)
    if "schema" in pol:
        if _require_str(pol["schema"], f"{label}.schema") != POLICY_SCHEMA:
            raise ConversionLossLedgerFailure(f"{label}.schema must be {POLICY_SCHEMA}")
    if "min_document_count" in pol:
        out["min_document_count"] = _require_nonneg_int(pol["min_document_count"], f"{label}.min_document_count", allow_zero=False)
    if "max_records" in pol:
        out["max_records"] = _require_nonneg_int(pol["max_records"], f"{label}.max_records", allow_zero=False)
    for bkey in (
        "require_all_inventories",
        "require_round_trip_when_claimed",
        "require_node_reconciliation",
        "require_seals",
        "allow_seamless_label_override",
        "allow_silent_coercion",
        "allow_regex_non_stdlib_parse",
        "skip_loss_accounting",
        "trust_supplied_counts",
    ):
        if bkey in pol:
            out[bkey] = _require_bool(pol[bkey], f"{label}.{bkey}")
    # Enforce hard policy floors (weakening/skip/trust keys block).
    if not out["require_all_inventories"]:
        raise ConversionLossLedgerFailure(f"{label}.require_all_inventories cannot be weakened to False")
    if not out["require_round_trip_when_claimed"]:
        raise ConversionLossLedgerFailure(f"{label}.require_round_trip_when_claimed cannot be weakened to False")
    if not out["require_node_reconciliation"]:
        raise ConversionLossLedgerFailure(f"{label}.require_node_reconciliation cannot be weakened to False")
    if not out["require_seals"]:
        raise ConversionLossLedgerFailure(f"{label}.require_seals cannot be weakened to False")
    if out["allow_seamless_label_override"]:
        raise ConversionLossLedgerFailure(f"{label}.allow_seamless_label_override cannot be enabled")
    if out["allow_silent_coercion"]:
        raise ConversionLossLedgerFailure(f"{label}.allow_silent_coercion cannot be enabled")
    if out["allow_regex_non_stdlib_parse"]:
        raise ConversionLossLedgerFailure(f"{label}.allow_regex_non_stdlib_parse cannot be enabled")
    if out["skip_loss_accounting"]:
        raise ConversionLossLedgerFailure(f"{label}.skip_loss_accounting cannot be enabled")
    if out["trust_supplied_counts"]:
        raise ConversionLossLedgerFailure(f"{label}.trust_supplied_counts cannot be enabled")
    return out


# ---------------------------------------------------------------------------
# Record builders (deterministic, sealed)
# ---------------------------------------------------------------------------


def build_format_record(
    *,
    format_id: str,
    audit_id: str,
    format_name: str,
    side: str,
    recorded_at_utc: str,
    parser_kind: str = "stdlib",
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": FORMAT_SCHEMA,
        "format_id": _require_str(format_id, "format_id", max_len=128),
        "audit_id": _require_str(audit_id, "audit_id", max_len=128),
        "format_name": _require_str(format_name, "format_name", max_len=64),
        "side": _require_str(side, "side", max_len=16),
        "parser_kind": _require_str(parser_kind, "parser_kind", max_len=32),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["format_seal"] = compute_format_seal(rec)
    return rec


def build_converter_version_record(
    *,
    version_id: str,
    audit_id: str,
    converter_name: str,
    version: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": CONVERTER_VERSION_SCHEMA,
        "version_id": _require_str(version_id, "version_id", max_len=128),
        "audit_id": _require_str(audit_id, "audit_id", max_len=128),
        "converter_name": _require_str(converter_name, "converter_name", max_len=128),
        "version": _require_str(version, "version", max_len=64),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["version_seal"] = compute_version_seal(rec)
    return rec


def build_document_record(
    *,
    document_id: str,
    audit_id: str,
    label: str,
    source_format_id: str,
    target_format_id: str,
    converter_version_id: str,
    source_format: str,
    target_format: str,
    converter_version: str,
    source_digest: str,
    target_digest: str | None = None,
    round_trip_claimed: bool = False,
    round_trip_status: str = "not_run",
    round_trip_digest: str | None = None,
    source_payload: Mapping[str, Any] | None = None,
    target_payload: Mapping[str, Any] | None = None,
    round_trip_payload: Mapping[str, Any] | None = None,
    nodes_in: int = 0,
    nodes_out: int = 0,
    dropped_count: int = 0,
    transformed_count: int = 0,
    doc_status: str = "converted",
    claimed_label: str | None = None,
    rationale_text: str = "Conversion verified and reconciled for declared format.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "schema": DOCUMENT_SCHEMA,
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "audit_id": _require_str(audit_id, "audit_id", max_len=128),
        "label": _require_str(label, "label", max_len=128),
        "source_format_id": _require_str(source_format_id, "source_format_id", max_len=128),
        "target_format_id": _require_str(target_format_id, "target_format_id", max_len=128),
        "converter_version_id": _require_str(converter_version_id, "converter_version_id", max_len=128),
        "source_format": _require_str(source_format, "source_format", max_len=64),
        "target_format": _require_str(target_format, "target_format", max_len=64),
        "converter_version": _require_str(converter_version, "converter_version", max_len=64),
        "source_digest": _require_str(source_digest, "source_digest", max_len=128),
        "target_digest": target_digest,
        "round_trip_claimed": _require_bool(round_trip_claimed, "round_trip_claimed"),
        "round_trip_status": _require_str(round_trip_status, "round_trip_status", max_len=32),
        "round_trip_digest": round_trip_digest,
        "source_payload": dict(source_payload) if source_payload is not None else None,
        "target_payload": dict(target_payload) if target_payload is not None else None,
        "round_trip_payload": dict(round_trip_payload) if round_trip_payload is not None else None,
        "nodes_in": _require_nonneg_int(nodes_in, "nodes_in"),
        "nodes_out": _require_nonneg_int(nodes_out, "nodes_out"),
        "dropped_count": _require_nonneg_int(dropped_count, "dropped_count"),
        "transformed_count": _require_nonneg_int(transformed_count, "transformed_count"),
        "doc_status": _require_str(doc_status, "doc_status", max_len=32),
        "claimed_label": claimed_label,
        "rationale_text": _require_str(rationale_text, "rationale_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["document_seal"] = compute_document_seal(rec)
    return rec


def build_node_record(
    *,
    node_id: str,
    audit_id: str,
    document_id: str,
    path: str,
    source_digest: str,
    node_type: str,
    disposition: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": NODE_SCHEMA,
        "node_id": _require_str(node_id, "node_id", max_len=128),
        "audit_id": _require_str(audit_id, "audit_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "path": _require_str(path, "path", max_len=256),
        "source_digest": _require_str(source_digest, "source_digest", max_len=128),
        "node_type": _require_str(node_type, "node_type", max_len=64),
        "disposition": _require_str(disposition, "disposition", max_len=32),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["node_seal"] = compute_node_seal(rec)
    return rec


def build_loss_record(
    *,
    loss_id: str,
    audit_id: str,
    document_id: str,
    loss_class: str,
    path: str,
    recorded_at_utc: str,
    node_id: str | None = None,
    declared_note: str = "Loss class declared for conversion record.",
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": LOSS_SCHEMA,
        "loss_id": _require_str(loss_id, "loss_id", max_len=128),
        "audit_id": _require_str(audit_id, "audit_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "node_id": node_id,
        "loss_class": _require_str(loss_class, "loss_class", max_len=64),
        "path": _require_str(path, "path", max_len=256),
        "declared_note": _require_str(declared_note, "declared_note", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["loss_seal"] = compute_loss_seal(rec)
    return rec


def build_dropped_record(
    *,
    dropped_id: str,
    audit_id: str,
    document_id: str,
    node_id: str,
    path: str,
    loss_class: str,
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": DROPPED_SCHEMA,
        "dropped_id": _require_str(dropped_id, "dropped_id", max_len=128),
        "audit_id": _require_str(audit_id, "audit_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "node_id": _require_str(node_id, "node_id", max_len=128),
        "path": _require_str(path, "path", max_len=256),
        "loss_class": _require_str(loss_class, "loss_class", max_len=64),
        "reason_text": _require_str(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["dropped_seal"] = compute_dropped_seal(rec)
    return rec


def build_transformed_record(
    *,
    transformed_id: str,
    audit_id: str,
    document_id: str,
    node_id: str,
    path: str,
    from_type: str,
    to_type: str,
    loss_class: str,
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": TRANSFORMED_SCHEMA,
        "transformed_id": _require_str(transformed_id, "transformed_id", max_len=128),
        "audit_id": _require_str(audit_id, "audit_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "node_id": _require_str(node_id, "node_id", max_len=128),
        "path": _require_str(path, "path", max_len=256),
        "from_type": _require_str(from_type, "from_type", max_len=64),
        "to_type": _require_str(to_type, "to_type", max_len=64),
        "loss_class": _require_str(loss_class, "loss_class", max_len=64),
        "reason_text": _require_str(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["transformed_seal"] = compute_transformed_seal(rec)
    return rec


def build_unrepresentable_record(
    *,
    unrepresentable_id: str,
    audit_id: str,
    document_id: str,
    path: str,
    kind: str,
    target_format: str,
    disposition: str,
    reason_text: str,
    recorded_at_utc: str,
    node_id: str | None = None,
    silent_coercion: bool = False,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": UNREPRESENTABLE_SCHEMA,
        "unrepresentable_id": _require_str(unrepresentable_id, "unrepresentable_id", max_len=128),
        "audit_id": _require_str(audit_id, "audit_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "node_id": node_id,
        "path": _require_str(path, "path", max_len=256),
        "kind": _require_str(kind, "kind", max_len=64),
        "target_format": _require_str(target_format, "target_format", max_len=64),
        "disposition": _require_str(disposition, "disposition", max_len=32),
        "silent_coercion": _require_bool(silent_coercion, "silent_coercion"),
        "reason_text": _require_str(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["unrepresentable_seal"] = compute_unrepresentable_seal(rec)
    return rec


def build_round_trip_diff_record(
    *,
    diff_id: str,
    audit_id: str,
    document_id: str,
    path: str,
    loss_class: str,
    before_kind: str,
    after_kind: str,
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": ROUND_TRIP_DIFF_SCHEMA,
        "diff_id": _require_str(diff_id, "diff_id", max_len=128),
        "audit_id": _require_str(audit_id, "audit_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "path": _require_str(path, "path", max_len=256),
        "loss_class": _require_str(loss_class, "loss_class", max_len=64),
        "before_kind": _require_str(before_kind, "before_kind", max_len=64),
        "after_kind": _require_str(after_kind, "after_kind", max_len=64),
        "reason_text": _require_str(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["diff_seal"] = compute_round_trip_diff_seal(rec)
    return rec


def build_failed_document_record(
    *,
    failed_id: str,
    audit_id: str,
    document_id: str,
    stage: str,
    error_kind: str,
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": FAILED_DOC_SCHEMA,
        "failed_id": _require_str(failed_id, "failed_id", max_len=128),
        "audit_id": _require_str(audit_id, "audit_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "stage": _require_str(stage, "stage", max_len=64),
        "error_kind": _require_str(error_kind, "error_kind", max_len=64),
        "reason_text": _require_str(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["failed_seal"] = compute_failed_seal(rec)
    return rec


def build_inventory_record(
    *,
    inventory_id: str,
    audit_id: str,
    recorded_at_utc: str,
    expected_document_ids: Sequence[str],
    expected_source_format_ids: Sequence[str],
    expected_target_format_ids: Sequence[str],
    expected_converter_version_ids: Sequence[str],
    expected_node_ids: Sequence[str],
    expected_loss_class_ids: Sequence[str],
    expected_dropped_ids: Sequence[str],
    expected_transformed_ids: Sequence[str],
    expected_unrepresentable_ids: Sequence[str],
    expected_round_trip_diff_ids: Sequence[str],
    expected_failed_document_ids: Sequence[str],
    expected_loss_classes_covered: Sequence[str] = LOSS_CLASSES,
    zero_loss_expected: bool = False,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_str(inventory_id, "inventory_id", max_len=128),
        "audit_id": _require_str(audit_id, "audit_id", max_len=128),
        "inventory_label": inventory_label,
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_document_ids": sorted(set(expected_document_ids)),
        "expected_source_format_ids": sorted(set(expected_source_format_ids)),
        "expected_target_format_ids": sorted(set(expected_target_format_ids)),
        "expected_converter_version_ids": sorted(set(expected_converter_version_ids)),
        "expected_node_ids": sorted(set(expected_node_ids)),
        "expected_loss_class_ids": sorted(set(expected_loss_class_ids)),
        "expected_dropped_ids": sorted(set(expected_dropped_ids)),
        "expected_transformed_ids": sorted(set(expected_transformed_ids)),
        "expected_unrepresentable_ids": sorted(set(expected_unrepresentable_ids)),
        "expected_round_trip_diff_ids": sorted(set(expected_round_trip_diff_ids)),
        "expected_failed_document_ids": sorted(set(expected_failed_document_ids)),
        "declared_document_count": len(set(expected_document_ids)),
        "declared_source_format_count": len(set(expected_source_format_ids)),
        "declared_target_format_count": len(set(expected_target_format_ids)),
        "declared_converter_version_count": len(set(expected_converter_version_ids)),
        "declared_node_count": len(set(expected_node_ids)),
        "declared_loss_count": len(set(expected_loss_class_ids)),
        "declared_dropped_count": len(set(expected_dropped_ids)),
        "declared_transformed_count": len(set(expected_transformed_ids)),
        "declared_unrepresentable_count": len(set(expected_unrepresentable_ids)),
        "declared_round_trip_diff_count": len(set(expected_round_trip_diff_ids)),
        "declared_failed_document_count": len(set(expected_failed_document_ids)),
        "expected_loss_classes_covered": sorted(set(expected_loss_classes_covered)),
        "zero_loss_expected": _require_bool(zero_loss_expected, "zero_loss_expected"),
    }
    rec["inventory_seal"] = compute_inventory_seal(rec)
    return rec


# ---------------------------------------------------------------------------
# Semantic payload diff (for inline round-trip checks)
# ---------------------------------------------------------------------------


def _semantic_diffs(a: Any, b: Any, path: str = "$") -> list[dict[str, str]]:
    """Compare two parsed JSON-like values semantically and enumerate differences."""
    diffs: list[dict[str, str]] = []
    if type(a) is not type(b):
        diffs.append({"path": path, "before_type": type(a).__name__, "after_type": type(b).__name__})
        return diffs
    if isinstance(a, Mapping):
        a_keys = set(a.keys())
        b_keys = set(b.keys())
        for k in sorted(a_keys - b_keys):
            diffs.append({"path": f"{path}.{k}", "before_type": type(a[k]).__name__, "after_type": "missing"})
        for k in sorted(b_keys - a_keys):
            diffs.append({"path": f"{path}.{k}", "before_type": "missing", "after_type": type(b[k]).__name__})
        for k in sorted(a_keys & b_keys):
            diffs.extend(_semantic_diffs(a[k], b[k], f"{path}.{k}"))
    elif isinstance(a, list):
        if len(a) != len(b):
            diffs.append({"path": f"{path}.length", "before_type": str(len(a)), "after_type": str(len(b))})
        for i in range(min(len(a), len(b))):
            diffs.extend(_semantic_diffs(a[i], b[i], f"{path}[{i}]"))
    else:
        if a != b:
            diffs.append({"path": path, "before_type": type(a).__name__, "after_type": type(b).__name__})
    return diffs


def _payload_has_nested_map(obj: Any) -> bool:
    if isinstance(obj, Mapping):
        return any(isinstance(v, (Mapping, list)) for v in obj.values())
    return not isinstance(obj, Mapping)


def _payload_has_non_string_xml_leaf(obj: Any) -> bool:
    if isinstance(obj, Mapping):
        return any(_payload_has_non_string_xml_leaf(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_payload_has_non_string_xml_leaf(v) for v in obj)
    return not isinstance(obj, str)


def _payload_has_null(obj: Any) -> bool:
    if obj is None:
        return True
    if isinstance(obj, Mapping):
        return any(_payload_has_null(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_payload_has_null(v) for v in obj)
    return False


def _strict_type_name(val: Any) -> str:
    if val is None:
        return "null"
    if type(val) is bool:
        return "bool"
    if type(val) is int:
        return "int"
    if type(val) is float:
        return "float"
    if type(val) is str:
        return "str"
    if isinstance(val, Mapping):
        return "object"
    if isinstance(val, list):
        return "array"
    return type(val).__name__


_NODE_TYPE_ALIASES: dict[str, str] = {
    "str": "str", "string": "str",
    "int": "int", "integer": "int",
    "float": "float", "number": "float",
    "bool": "bool", "boolean": "bool",
    "null": "null", "none": "null",
    "dict": "object", "map": "object", "object": "object",
    "list": "array", "array": "array",
}


def _payload_digest(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(obj).encode("utf-8")).hexdigest()


def _collect_json_paths(obj: Any, path: str = "$") -> dict[str, tuple[str, Any]]:
    """Return ``{json_path: (strict_type_name, value)}`` for every node in ``obj``."""
    out: dict[str, tuple[str, Any]] = {path: (_strict_type_name(obj), obj)}
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            out.update(_collect_json_paths(v, f"{path}.{k}"))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(_collect_json_paths(v, f"{path}[{i}]"))
    return out


# ---------------------------------------------------------------------------
# Core evaluator
# ---------------------------------------------------------------------------


def evaluate_conversion_loss_ledger(
    *,
    audit_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    source_formats: Sequence[Mapping[str, Any]] | None = None,
    target_formats: Sequence[Mapping[str, Any]] | None = None,
    converter_versions: Sequence[Mapping[str, Any]] | None = None,
    documents: Sequence[Mapping[str, Any]] | None = None,
    nodes: Sequence[Mapping[str, Any]] | None = None,
    loss_records: Sequence[Mapping[str, Any]] | None = None,
    dropped_nodes: Sequence[Mapping[str, Any]] | None = None,
    transformed_nodes: Sequence[Mapping[str, Any]] | None = None,
    unrepresentable_records: Sequence[Mapping[str, Any]] | None = None,
    round_trip_diffs: Sequence[Mapping[str, Any]] | None = None,
    failed_documents: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    no_loss_claimed: bool = False,
) -> dict[str, Any]:
    """Evaluate a cross-format conversion loss ledger and return a sealed report."""
    eff_policy = _validate_policy(policy, "policy")
    if reference_policy is not None:
        ref_pol = _validate_policy(reference_policy, "reference_policy")
        if eff_policy["min_document_count"] < ref_pol["min_document_count"]:
            raise ConversionLossLedgerFailure("policy.min_document_count weaker than reference_policy")
        if eff_policy["max_records"] > ref_pol["max_records"]:
            raise ConversionLossLedgerFailure("policy.max_records weaker than reference_policy")

    aid = _opt_str(audit_id, "audit_id", max_len=128) or "unknown-audit"
    no_loss_flag = _require_bool(no_loss_claimed, "no_loss_claimed")
    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []

    def _scan_text(txt: str, label: str) -> None:
        hits = _shared_scan_secret_shapes(txt)
        if hits:
            refusals.append("secret_shape_detected_refused")
            contradictions.append(f"secret_shape:{label}:{','.join(hits)}")

    if declared_label is not None:
        lbl_str = _require_str(declared_label, "declared_label", max_len=256)
        _scan_text(lbl_str, "declared_label")
        safe_lbl, lbl_redacted = _shared_redact_identifier_label(lbl_str)
        if lbl_redacted:
            lbl_str = safe_lbl
            refusals.append("identifier_label_refused")
            contradictions.append("identifier_label_redacted:declared_label")
        else:
            _, _, lbl_unk = decode_obfuscated_variants(lbl_str)
            if lbl_unk:
                reasons.append("obfuscated_declared_label")
                caveats.append("obfuscated_declared_label")
    else:
        lbl_str = None

    if declared_scope is not None:
        scope_str = _require_str(declared_scope, "declared_scope", max_len=256)
        _scan_text(scope_str, "declared_scope")
        safe_scope, scope_redacted = _shared_redact_identifier_label(scope_str)
        if scope_redacted:
            scope_str = safe_scope
            refusals.append("identifier_label_refused")
            contradictions.append("identifier_label_redacted:declared_scope")
            whole_scope_claimed = False
        else:
            whole_scope_claimed = is_fleet_whole_scope(scope_str)
    else:
        scope_str = None
        whole_scope_claimed = False

    if whole_scope_claimed and reference_inventory is None:
        reasons.append("whole_scope_missing_reference_inventory")
        caveats.append("whole_scope_without_reference_inventory")

    # Validate sequence wrappers cleanly (None -> empty, wrong type -> fail closed).
    def _as_seq(raw: Any, label: str) -> list[Mapping[str, Any]]:
        if raw is None:
            return []
        if not isinstance(raw, (list, tuple)):
            raise ConversionLossLedgerFailure(f"{label} must be a list/tuple or None")
        if len(raw) > eff_policy["max_records"]:
            raise ConversionLossLedgerFailure(f"{label} exceeds policy.max_records ({eff_policy['max_records']})")
        out_seq: list[Mapping[str, Any]] = []
        for idx, item in enumerate(raw):
            m = _require_mapping(item, f"{label}[{idx}]")
            _check_finite_numbers(m, f"{label}[{idx}]")
            out_seq.append(m)
        return out_seq

    src_fmt_raw = _as_seq(source_formats, "source_formats")
    tgt_fmt_raw = _as_seq(target_formats, "target_formats")
    ver_raw = _as_seq(converter_versions, "converter_versions")
    doc_raw = _as_seq(documents, "documents")
    node_raw = _as_seq(nodes, "nodes")
    loss_raw = _as_seq(loss_records, "loss_records")
    drop_raw = _as_seq(dropped_nodes, "dropped_nodes")
    trn_raw = _as_seq(transformed_nodes, "transformed_nodes")
    unr_raw = _as_seq(unrepresentable_records, "unrepresentable_records")
    rtd_raw = _as_seq(round_trip_diffs, "round_trip_diffs")
    fld_raw = _as_seq(failed_documents, "failed_documents")

    missing_inv_count = 0
    unsealed_count = 0
    duplicate_count = 0
    unsupported_format_count = 0
    ambiguous_polarity_count = 0
    blocked_unrep_count = 0
    lossy_item_count = 0
    zero_loss_expected = False
    label_only_inv = False

    def _check_seal(rec: Mapping[str, Any], seal_field: str, seal_fn: Any, label: str) -> bool:
        nonlocal unsealed_count
        s = rec.get(seal_field)
        if s is None:
            unsealed_count += 1
            reasons.append("missing_record_seal")
            caveats.append(f"unsealed:{label}")
            return False
        if type(s) is not str or not s.strip():
            refusals.append("forged_record_seal_refused")
            contradictions.append(f"malformed_seal:{label}")
            return False
        expected = seal_fn(rec)
        if s != expected:
            refusals.append("forged_record_seal_refused")
            contradictions.append(f"forged_seal:{label}")
            return False
        return True

    def _check_owner(rec: Mapping[str, Any], label: str) -> bool:
        rec_aid = rec.get("audit_id")
        if type(rec_aid) is not str or rec_aid != aid:
            refusals.append("cross_audit_replay_refused")
            contradictions.append(f"cross_audit_owner:{label}")
            return False
        return True

    def _check_ts(rec: Mapping[str, Any], label: str) -> datetime | None:
        nonlocal missing_inv_count
        raw_ts = rec.get("recorded_at_utc")
        if raw_ts is None:
            missing_inv_count += 1
            reasons.append("missing_timestamp")
            return None
        dt = parse_iso_utc(raw_ts, label)
        if as_of_dt is not None and dt > as_of_dt:
            reasons.append("stale_or_future_timestamp")
            caveats.append(f"future_ts:{label}")
        return dt

    # Validate inventory
    inv_map: dict[str, Any] | None = None
    if inventory is None:
        missing_inv_count += 1
        reasons.append("missing_inventory")
    else:
        inv_raw = _require_mapping(inventory, "inventory")
        _check_allowed_keys(inv_raw, _INVENTORY_KEYS, "inventory")
        _check_finite_numbers(inv_raw, "inventory")
        if inv_raw.get("schema") != INVENTORY_SCHEMA:
            raise ConversionLossLedgerFailure(f"inventory.schema must be {INVENTORY_SCHEMA}")
        inv_map = dict(inv_raw)
        _check_seal(inv_map, "inventory_seal", compute_inventory_seal, "inventory")
        _check_owner(inv_map, "inventory")
        if inv_map.get("inventory_label") is not None:
            _scan_text(_require_str(inv_map["inventory_label"], "inventory.inventory_label"), "inventory_label")
        zero_loss_expected = _require_bool(inv_map.get("zero_loss_expected", False), "inventory.zero_loss_expected")
        # Check all 11 inventory lists & counts
        for list_k, cnt_k in _INV_PAIRS:
            lst = inv_map.get(list_k)
            cnt = inv_map.get(cnt_k)
            if lst is None or cnt is None:
                label_only_inv = True
                reasons.append("label_only_inventory_unverified")
                caveats.append(f"inventory_missing:{list_k}")
                continue
            if not isinstance(lst, (list, tuple)):
                raise ConversionLossLedgerFailure(f"inventory.{list_k} must be a list")
            cnt_i = _require_nonneg_int(cnt, f"inventory.{cnt_k}")
            clean_ids = [_require_str(x, f"inventory.{list_k}[]", max_len=128) for x in lst]
            if len(clean_ids) != len(set(clean_ids)):
                duplicate_count += 1
                refusals.append("duplicate_inventory_id_refused")
                contradictions.append(f"duplicate_inventory:{list_k}")
            if len(set(clean_ids)) != cnt_i:
                refusals.append("inventory_count_mismatch_refused")
                contradictions.append(f"inventory_count_mismatch:{list_k}")
        # Weakening check: expected_loss_classes_covered must cover ALL 8 LOSS_CLASSES.
        cov_cls = inv_map.get("expected_loss_classes_covered")
        if cov_cls is None or not isinstance(cov_cls, (list, tuple)):
            missing_inv_count += 1
            reasons.append("missing_loss_class_coverage")
        else:
            norm_cov = {_norm_loss_class(_require_str(x, "inventory.expected_loss_classes_covered[]")) for x in cov_cls}
            if not LOSS_CLASS_SET.issubset(norm_cov):
                refusals.append("inventory_loss_class_weakening_refused")
                contradictions.append(f"missing_loss_classes:{sorted(LOSS_CLASS_SET - norm_cov)}")

    # Reference inventory weakening check (whole-set vs subset)
    ref_inv_map: dict[str, Any] | None = None
    if reference_inventory is not None:
        ref_inv_raw = _require_mapping(reference_inventory, "reference_inventory")
        _check_allowed_keys(ref_inv_raw, _INVENTORY_KEYS, "reference_inventory")
        ref_inv_map = dict(ref_inv_raw)
        if inv_map is not None:
            for list_k, _ in _INV_PAIRS:
                r_ids = set(ref_inv_map.get(list_k) or [])
                a_ids = set(inv_map.get(list_k) or [])
                if a_ids < r_ids:
                    refusals.append("inventory_weakening_refused")
                    contradictions.append(f"author_inventory_smaller_than_reference:{list_k}")

    # Load and validate formats and converter versions
    def _load_formats(raw_list: list[Mapping[str, Any]], expected_side: str, label: str) -> dict[str, dict[str, Any]]:
        nonlocal duplicate_count, unsupported_format_count
        out: dict[str, dict[str, Any]] = {}
        for idx, m in enumerate(raw_list):
            _check_allowed_keys(m, _FORMAT_ALLOWED_KEYS, f"{label}[{idx}]")
            if m.get("schema") != FORMAT_SCHEMA:
                raise ConversionLossLedgerFailure(f"{label}[{idx}].schema must be {FORMAT_SCHEMA}")
            fid = _require_str(m.get("format_id"), f"{label}[{idx}].format_id", max_len=128)
            _scan_text(fid, f"{label}.{fid}")
            _check_seal(m, "format_seal", compute_format_seal, f"{label}:{fid}")
            _check_owner(m, f"{label}:{fid}")
            _check_ts(m, f"{label}[{idx}].recorded_at_utc")
            _require_bool(m.get("expected_present"), f"{label}[{idx}].expected_present")
            if fid in out:
                duplicate_count += 1
                refusals.append("duplicate_format_refused")
                contradictions.append(f"duplicate_format:{label}:{fid}")
                continue
            fname = _norm_format(_require_str(m.get("format_name"), f"{label}[{idx}].format_name", max_len=64))
            side = _pg_normalize_surface(_require_str(m.get("side"), f"{label}[{idx}].side", max_len=16))
            if side != expected_side:
                refusals.append("format_side_swap_refused")
                contradictions.append(f"format_side_mismatch:{fid}")
            if fname in NON_STDLIB_DESCOPED_FORMATS:
                unsupported_format_count += 1
                reasons.append("unsupported_non_stdlib_format")
                caveats.append(f"non_stdlib_format:{fname}:{fid}")
            elif fname not in STDLIB_READ_FORMATS:
                unsupported_format_count += 1
                reasons.append("undeclared_format")
                caveats.append(f"undeclared_format:{fid}")
            elif expected_side == "target" and fname not in STDLIB_WRITE_FORMATS:
                blocked_unrep_local = True
                _ = blocked_unrep_local
                reasons.append("toml_write_unsupported")
                caveats.append(f"toml_write_target:{fid}")
            out[fid] = {**m, "_norm_format": fname}
        return out

    src_fmt_map = _load_formats(src_fmt_raw, "source", "source_formats")
    tgt_fmt_map = _load_formats(tgt_fmt_raw, "target", "target_formats")

    ver_map: dict[str, dict[str, Any]] = {}
    for idx, m in enumerate(ver_raw):
        _check_allowed_keys(m, _VERSION_ALLOWED_KEYS, f"converter_versions[{idx}]")
        if m.get("schema") != CONVERTER_VERSION_SCHEMA:
            raise ConversionLossLedgerFailure(f"converter_versions[{idx}].schema must be {CONVERTER_VERSION_SCHEMA}")
        vid = _require_str(m.get("version_id"), f"converter_versions[{idx}].version_id", max_len=128)
        _check_seal(m, "version_seal", compute_version_seal, f"version:{vid}")
        _check_owner(m, f"version:{vid}")
        _check_ts(m, f"converter_versions[{idx}].recorded_at_utc")
        _require_bool(m.get("expected_present"), f"converter_versions[{idx}].expected_present")
        if vid in ver_map:
            duplicate_count += 1
            refusals.append("duplicate_converter_version_refused")
            contradictions.append(f"duplicate_version:{vid}")
            continue
        ver_map[vid] = dict(m)

    # Documents
    doc_map: dict[str, dict[str, Any]] = {}
    doc_audits: list[dict[str, Any]] = []
    for idx, m in enumerate(doc_raw):
        _check_allowed_keys(m, _DOC_ALLOWED_KEYS, f"documents[{idx}]")
        if m.get("schema") != DOCUMENT_SCHEMA:
            raise ConversionLossLedgerFailure(f"documents[{idx}].schema must be {DOCUMENT_SCHEMA}")
        did = _require_str(m.get("document_id"), f"documents[{idx}].document_id", max_len=128)
        _scan_text(did, f"document:{did}")
        _check_seal(m, "document_seal", compute_document_seal, f"document:{did}")
        _check_owner(m, f"document:{did}")
        _check_ts(m, f"documents[{idx}].recorded_at_utc")
        _require_bool(m.get("expected_present"), f"documents[{idx}].expected_present")
        if did in doc_map:
            duplicate_count += 1
            refusals.append("duplicate_document_refused")
            contradictions.append(f"duplicate_document:{did}")
            continue
        lbl = _require_str(m.get("label"), f"documents[{idx}].label", max_len=128)
        _scan_text(lbl, f"document_label:{did}")
        sf_id = _require_str(m.get("source_format_id"), f"documents[{idx}].source_format_id", max_len=128)
        tf_id = _require_str(m.get("target_format_id"), f"documents[{idx}].target_format_id", max_len=128)
        cv_id = _require_str(m.get("converter_version_id"), f"documents[{idx}].converter_version_id", max_len=128)
        sf_norm = _norm_format(_require_str(m.get("source_format"), f"documents[{idx}].source_format", max_len=64))
        tf_norm = _norm_format(_require_str(m.get("target_format"), f"documents[{idx}].target_format", max_len=64))
        cv_str = _require_str(m.get("converter_version"), f"documents[{idx}].converter_version", max_len=64)
        src_dig = _require_str(m.get("source_digest"), f"documents[{idx}].source_digest", max_len=128)
        if not _DIGEST_RE.match(src_dig):
            refusals.append("invalid_source_digest_refused")
            contradictions.append(f"invalid_source_digest:{did}")
        tgt_dig = _opt_str(m.get("target_digest"), f"documents[{idx}].target_digest", max_len=128)
        if tgt_dig is not None and not _DIGEST_RE.match(tgt_dig):
            refusals.append("invalid_target_digest_refused")
            contradictions.append(f"invalid_target_digest:{did}")
        rt_claimed = _require_bool(m.get("round_trip_claimed"), f"documents[{idx}].round_trip_claimed")
        rt_status = _pg_normalize_surface(_require_str(m.get("round_trip_status"), f"documents[{idx}].round_trip_status", max_len=32))
        if rt_status not in ROUND_TRIP_STATUSES:
            refusals.append("out_of_inventory_round_trip_status_refused")
            contradictions.append(f"invalid_rt_status:{did}")
        rt_dig = _opt_str(m.get("round_trip_digest"), f"documents[{idx}].round_trip_digest", max_len=128)
        if rt_dig is not None and not _DIGEST_RE.match(rt_dig):
            refusals.append("invalid_round_trip_digest_refused")
            contradictions.append(f"invalid_rt_digest:{did}")
        n_in = _require_nonneg_int(m.get("nodes_in"), f"documents[{idx}].nodes_in")
        n_out = _require_nonneg_int(m.get("nodes_out"), f"documents[{idx}].nodes_out")
        d_cnt = _require_nonneg_int(m.get("dropped_count"), f"documents[{idx}].dropped_count")
        t_cnt = _require_nonneg_int(m.get("transformed_count"), f"documents[{idx}].transformed_count")
        dst = _pg_normalize_surface(_require_str(m.get("doc_status"), f"documents[{idx}].doc_status", max_len=32))
        if dst not in DOC_STATUSES:
            refusals.append("out_of_inventory_doc_status_refused")
            contradictions.append(f"invalid_doc_status:{did}")
        clbl = _opt_str(m.get("claimed_label"), f"documents[{idx}].claimed_label", max_len=128)
        if clbl:
            _scan_text(clbl, f"claimed_label:{did}")
            safe_clbl, clbl_red = _shared_redact_identifier_label(clbl)
            if clbl_red:
                clbl = safe_clbl
                refusals.append("identifier_label_refused")
                contradictions.append(f"identifier_label_redacted:claimed_label:{did}")
        rtxt = _require_str(m.get("rationale_text"), f"documents[{idx}].rationale_text", max_len=512)
        _scan_text(rtxt, f"rationale_text:{did}")
        if _pg_is_degenerate_text(rtxt):
            refusals.append("degenerate_rationale_refused")
            contradictions.append(f"degenerate_rationale:{did}")

        # Format/version cross-reference binding
        if sf_id not in src_fmt_map:
            missing_inv_count += 1
            reasons.append("ghost_source_format_ref")
            caveats.append(f"ghost_src_fmt:{did}:{sf_id}")
        elif src_fmt_map[sf_id]["_norm_format"] != sf_norm:
            refusals.append("substituted_format_refused")
            contradictions.append(f"src_format_mismatch:{did}")
        if tf_id not in tgt_fmt_map:
            missing_inv_count += 1
            reasons.append("ghost_target_format_ref")
            caveats.append(f"ghost_tgt_fmt:{did}:{tf_id}")
        elif tgt_fmt_map[tf_id]["_norm_format"] != tf_norm:
            refusals.append("substituted_format_refused")
            contradictions.append(f"tgt_format_mismatch:{did}")
        if cv_id not in ver_map:
            missing_inv_count += 1
            reasons.append("ghost_converter_version_ref")
            caveats.append(f"ghost_ver:{did}:{cv_id}")
        elif ver_map[cv_id]["version"] != cv_str:
            refusals.append("substituted_converter_version_refused")
            contradictions.append(f"version_mismatch:{did}")

        if sf_norm in NON_STDLIB_DESCOPED_FORMATS or tf_norm in NON_STDLIB_DESCOPED_FORMATS:
            unsupported_format_count += 1
            reasons.append("unsupported_non_stdlib_format")
        if tf_norm == "toml" and dst == "converted":
            blocked_unrep_count += 1
            reasons.append("toml_write_unsupported")
            caveats.append(f"toml_write_unrepresentable:{did}")

        # Polarity check on rationale_text (closed set; only strict_affirmed passes clean).
        r_pol = analyze_closed_polarity(
            rtxt,
            role="generic",
            extra_allowed_terms=_CLL_EXTRA_AFFIRMED_TERMS + (did, lbl),
            strict_affirmed=(dst == "converted"),
        )
        if dst == "converted":
            if r_pol.polarity == "negated":
                refusals.append("negated_conversion_rationale_refused")
                contradictions.append(f"negated_rationale:{did}")
            elif r_pol.polarity == "degenerate":
                refusals.append("degenerate_rationale_refused")
                contradictions.append(f"degenerate_rationale:{did}")
            elif r_pol.polarity != "affirmed":
                ambiguous_polarity_count += 1
                reasons.append("ambiguous_conversion_polarity")
                caveats.append(f"rationale_polarity:{did}:{r_pol.shape}")

        # Node reconciliation: nodes_in == nodes_out + dropped + transformed
        if n_in != (n_out + d_cnt + t_cnt):
            reasons.append("unaccounted_nodes")
            caveats.append(f"node_mismatch:{did}:in={n_in},out={n_out},drop={d_cnt},trn={t_cnt}")

        # Inline payload unrepresentability & binding checks (shape governs over labels!)
        src_p = m.get("source_payload")
        tgt_p = m.get("target_payload")
        rt_p = m.get("round_trip_payload")
        if src_p is not None:
            if _payload_digest(src_p) != src_dig:
                refusals.append("source_payload_digest_mismatch_refused")
                contradictions.append(f"source_payload_digest_mismatch:{did}")
            if tf_norm == "ini" and _payload_has_nested_map(src_p):
                blocked_unrep_count += 1
                reasons.append("unrepresentable_nested_map_to_ini")
                caveats.append(f"nested_map_to_ini:{did}")
            if tf_norm == "xml" and _payload_has_non_string_xml_leaf(src_p) and d_cnt == 0 and t_cnt == 0:
                blocked_unrep_count += 1
                reasons.append("unrepresentable_non_string_xml_leaf")
                caveats.append(f"non_string_xml_leaf:{did}")
            if tf_norm == "toml" and _payload_has_null(src_p):
                blocked_unrep_count += 1
                reasons.append("unrepresentable_null_to_toml")
                caveats.append(f"null_to_toml:{did}")
        if tgt_p is not None:
            tgt_p_dig = _payload_digest(tgt_p)
            if tgt_dig is not None and tgt_p_dig != tgt_dig:
                refusals.append("target_payload_digest_mismatch_refused")
                contradictions.append(f"target_payload_digest_mismatch:{did}")
            elif tgt_dig is None:
                reasons.append("target_payload_missing_digest")
                caveats.append(f"target_payload_unbound_digest:{did}")
            if tf_norm == "ini" and _payload_has_nested_map(tgt_p):
                blocked_unrep_count += 1
                reasons.append("unrepresentable_nested_map_to_ini")
                caveats.append(f"target_nested_map_to_ini:{did}")
            if tf_norm == "xml" and _payload_has_non_string_xml_leaf(tgt_p) and d_cnt == 0 and t_cnt == 0:
                blocked_unrep_count += 1
                reasons.append("unrepresentable_non_string_xml_leaf")
                caveats.append(f"target_non_string_xml_leaf:{did}")
            if tf_norm == "toml" and _payload_has_null(tgt_p):
                blocked_unrep_count += 1
                reasons.append("unrepresentable_null_to_toml")
                caveats.append(f"target_null_to_toml:{did}")
            if src_p is not None:
                tgt_diffs = _semantic_diffs(src_p, tgt_p)
                if tgt_diffs and dst == "converted" and d_cnt == 0 and t_cnt == 0:
                    refusals.append("target_payload_diff_unaccounted_refused")
                    contradictions.append(f"target_payload_diff:{did}:{tgt_diffs[0]['path']}")

        # Round-trip checks
        inline_rt_diffs: list[dict[str, str]] = []
        if rt_claimed:
            if rt_status == "not_run" or rt_dig is None:
                reasons.append("round_trip_claimed_without_proof")
                caveats.append(f"rt_unproven:{did}")
            elif rt_status == "equal" and rt_dig != src_dig:
                refusals.append("round_trip_digest_contradiction_refused")
                contradictions.append(f"rt_equal_digest_mismatch:{did}")
            elif src_p is not None and rt_p is not None:
                inline_rt_diffs = _semantic_diffs(src_p, rt_p)
                if inline_rt_diffs and rt_status == "equal":
                    refusals.append("round_trip_semantic_contradiction_refused")
                    contradictions.append(f"rt_equal_semantic_diff:{did}")
        elif rt_status == "equal" and tgt_dig is not None and rt_dig is None:
            refusals.append("round_trip_inferred_from_one_way_refused")
            contradictions.append(f"rt_from_one_way:{did}")

        doc_map[did] = {
            **m,
            "_sf_norm": sf_norm,
            "_tf_norm": tf_norm,
            "_doc_status": dst,
            "_rt_status": rt_status,
            "_inline_rt_diffs": inline_rt_diffs,
        }
        doc_audits.append(
            {
                "document_id": did,
                "source_format": sf_norm,
                "target_format": tf_norm,
                "converter_version": cv_str,
                "doc_status": dst,
                "nodes_in": n_in,
                "nodes_out": n_out,
                "dropped_count": d_cnt,
                "transformed_count": t_cnt,
                "nodes_reconciled": n_in == (n_out + d_cnt + t_cnt),
                "round_trip_claimed": rt_claimed,
                "round_trip_status": rt_status,
                "inline_rt_diff_count": len(inline_rt_diffs),
            }
        )

    # Remaining collections
    def _load_simple(
        raw_list: list[Mapping[str, Any]],
        allowed_keys: frozenset[str],
        schema: str,
        id_field: str,
        seal_field: str,
        seal_fn: Any,
        label: str,
    ) -> dict[str, dict[str, Any]]:
        nonlocal duplicate_count, missing_inv_count
        out: dict[str, dict[str, Any]] = {}
        for idx, m in enumerate(raw_list):
            _check_allowed_keys(m, allowed_keys, f"{label}[{idx}]")
            if m.get("schema") != schema:
                raise ConversionLossLedgerFailure(f"{label}[{idx}].schema must be {schema}")
            rid = _require_str(m.get(id_field), f"{label}[{idx}].{id_field}", max_len=128)
            _scan_text(rid, f"{label}:{rid}")
            _check_seal(m, seal_field, seal_fn, f"{label}:{rid}")
            _check_owner(m, f"{label}:{rid}")
            _check_ts(m, f"{label}[{idx}].recorded_at_utc")
            _require_bool(m.get("expected_present"), f"{label}[{idx}].expected_present")
            if rid in out:
                duplicate_count += 1
                refusals.append(f"duplicate_{label}_refused")
                contradictions.append(f"duplicate:{label}:{rid}")
                continue
            doc_id = _require_str(m.get("document_id"), f"{label}[{idx}].document_id", max_len=128)
            if doc_id not in doc_map:
                missing_inv_count += 1
                reasons.append("ghost_document_ref")
                caveats.append(f"ghost_doc:{label}:{rid}:{doc_id}")
            out[rid] = dict(m)
        return out

    node_map = _load_simple(node_raw, _NODE_ALLOWED_KEYS, NODE_SCHEMA, "node_id", "node_seal", compute_node_seal, "nodes")
    for nid, nrec in node_map.items():
        disp = _pg_normalize_surface(_require_str(nrec.get("disposition"), f"nodes.{nid}.disposition"))
        if disp not in NODE_DISPOSITIONS:
            refusals.append("out_of_inventory_node_disposition_refused")
            contradictions.append(f"invalid_node_disposition:{nid}")
        dobj = doc_map.get(nrec["document_id"])
        if dobj is not None and nrec.get("source_digest") != dobj.get("source_digest"):
            refusals.append("substituted_node_digest_refused")
            contradictions.append(f"node_digest_mismatch:{nid}")

    loss_map = _load_simple(loss_raw, _LOSS_ALLOWED_KEYS, LOSS_SCHEMA, "loss_id", "loss_seal", compute_loss_seal, "loss_records")
    loss_classes_seen: dict[str, int] = {cls: 0 for cls in LOSS_CLASSES}
    for lid, lrec in loss_map.items():
        lcls = _norm_loss_class(_require_str(lrec.get("loss_class"), f"loss_records.{lid}.loss_class"))
        if lcls not in LOSS_CLASS_SET:
            refusals.append("out_of_inventory_loss_class_refused")
            contradictions.append(f"invalid_loss_class:{lid}")
        else:
            loss_classes_seen[lcls] += 1
        lossy_item_count += 1

    drop_map = _load_simple(drop_raw, _DROPPED_ALLOWED_KEYS, DROPPED_SCHEMA, "dropped_id", "dropped_seal", compute_dropped_seal, "dropped_nodes")
    for drid, drec in drop_map.items():
        lcls = _norm_loss_class(_require_str(drec.get("loss_class"), f"dropped_nodes.{drid}.loss_class"))
        if lcls not in LOSS_CLASS_SET:
            refusals.append("out_of_inventory_loss_class_refused")
            contradictions.append(f"invalid_dropped_loss_class:{drid}")
        _scan_text(_require_str(drec.get("reason_text"), f"dropped_nodes.{drid}.reason_text"), f"dropped:{drid}")
        lossy_item_count += 1

    trn_map = _load_simple(trn_raw, _TRANSFORMED_ALLOWED_KEYS, TRANSFORMED_SCHEMA, "transformed_id", "transformed_seal", compute_transformed_seal, "transformed_nodes")
    for trid, trec in trn_map.items():
        lcls = _norm_loss_class(_require_str(trec.get("loss_class"), f"transformed_nodes.{trid}.loss_class"))
        if lcls not in LOSS_CLASS_SET:
            refusals.append("out_of_inventory_loss_class_refused")
            contradictions.append(f"invalid_transformed_loss_class:{trid}")
        _scan_text(_require_str(trec.get("reason_text"), f"transformed_nodes.{trid}.reason_text"), f"transformed:{trid}")
        lossy_item_count += 1

    unr_map = _load_simple(unr_raw, _UNREP_ALLOWED_KEYS, UNREPRESENTABLE_SCHEMA, "unrepresentable_id", "unrepresentable_seal", compute_unrepresentable_seal, "unrepresentable_records")
    for urid, urec in unr_map.items():
        ukind = _pg_normalize_surface(_require_str(urec.get("kind"), f"unrepresentable.{urid}.kind"))
        udisp = _pg_normalize_surface(_require_str(urec.get("disposition"), f"unrepresentable.{urid}.disposition"))
        silent = _require_bool(urec.get("silent_coercion"), f"unrepresentable.{urid}.silent_coercion")
        if ukind not in UNREPRESENTABLE_KINDS:
            refusals.append("out_of_inventory_unrepresentable_kind_refused")
            contradictions.append(f"invalid_unrep_kind:{urid}")
        if udisp not in UNREPRESENTABLE_DISPOSITIONS:
            refusals.append("out_of_inventory_unrepresentable_disposition_refused")
            contradictions.append(f"invalid_unrep_disposition:{urid}")
        if silent or udisp == "silent_coercion":
            refusals.append("silent_coercion_refused")
            contradictions.append(f"silent_coercion:{urid}")
        if udisp == "blocked":
            blocked_unrep_count += 1
        elif udisp == "declared_loss":
            lossy_item_count += 1
        _scan_text(_require_str(urec.get("reason_text"), f"unrepresentable.{urid}.reason_text"), f"unrep:{urid}")

    rtd_map = _load_simple(rtd_raw, _RTD_ALLOWED_KEYS, ROUND_TRIP_DIFF_SCHEMA, "diff_id", "diff_seal", compute_round_trip_diff_seal, "round_trip_diffs")
    for diff_id, rrec in rtd_map.items():
        lcls = _norm_loss_class(_require_str(rrec.get("loss_class"), f"round_trip_diffs.{diff_id}.loss_class"))
        if lcls not in LOSS_CLASS_SET:
            refusals.append("out_of_inventory_loss_class_refused")
            contradictions.append(f"invalid_rt_diff_loss_class:{diff_id}")
        lossy_item_count += 1
        _scan_text(_require_str(rrec.get("reason_text"), f"round_trip_diffs.{diff_id}.reason_text"), f"rt_diff:{diff_id}")

    fld_map = _load_simple(fld_raw, _FAILED_ALLOWED_KEYS, FAILED_DOC_SCHEMA, "failed_id", "failed_seal", compute_failed_seal, "failed_documents")
    for fid, frec in fld_map.items():
        _scan_text(_require_str(frec.get("reason_text"), f"failed_documents.{fid}.reason_text"), f"failed:{fid}")

    # Reconcile all 11 declared inventories vs actual deduped IDs.
    actual_sets: dict[str, set[str]] = {
        "expected_document_ids": set(doc_map.keys()),
        "expected_source_format_ids": set(src_fmt_map.keys()),
        "expected_target_format_ids": set(tgt_fmt_map.keys()),
        "expected_converter_version_ids": set(ver_map.keys()),
        "expected_node_ids": set(node_map.keys()),
        "expected_loss_class_ids": set(loss_map.keys()),
        "expected_dropped_ids": set(drop_map.keys()),
        "expected_transformed_ids": set(trn_map.keys()),
        "expected_unrepresentable_ids": set(unr_map.keys()),
        "expected_round_trip_diff_ids": set(rtd_map.keys()),
        "expected_failed_document_ids": set(fld_map.keys()),
    }
    if inv_map is not None:
        for list_k, _ in _INV_PAIRS:
            exp_raw = inv_map.get(list_k)
            if exp_raw is None:
                continue
            exp_set = set(exp_raw)
            act_set = actual_sets[list_k]
            if act_set != exp_set:
                missing_inv_count += 1
                reasons.append(f"inventory_mismatch:{list_k}")
                caveats.append(f"inv_mismatch:{list_k}:exp={len(exp_set)},act={len(act_set)}")

    # Check global node totals & per-doc declared dropped/transformed counts.
    total_nodes_in = sum(d["nodes_in"] for d in doc_map.values())
    total_nodes_out = sum(d["nodes_out"] for d in doc_map.values())
    total_dropped = sum(d["dropped_count"] for d in doc_map.values())
    total_transformed = sum(d["transformed_count"] for d in doc_map.values())
    nodes_reconciled = total_nodes_in == (total_nodes_out + total_dropped + total_transformed)
    if not nodes_reconciled:
        reasons.append("global_node_reconciliation_failed")
    if len(drop_map) != total_dropped:
        reasons.append("dropped_record_count_mismatch")
    if len(trn_map) != total_transformed:
        reasons.append("transformed_record_count_mismatch")

    # Build per-document payload path maps & loss/drop/transform/unrep indexes for full node binding.
    src_paths_by_doc: dict[str, dict[str, tuple[str, Any]]] = {}
    tgt_paths_by_doc: dict[str, dict[str, tuple[str, Any]]] = {}
    for did, dobj in doc_map.items():
        if dobj.get("source_payload") is not None:
            src_paths_by_doc[did] = _collect_json_paths(dobj["source_payload"])
        if dobj.get("target_payload") is not None:
            tgt_paths_by_doc[did] = _collect_json_paths(dobj["target_payload"])

    drop_node_ids = {r.get("node_id") for r in drop_map.values() if r.get("node_id")}
    drop_doc_paths = {(r.get("document_id"), r.get("path")) for r in drop_map.values()}
    loss_node_ids = {r.get("node_id") for r in loss_map.values() if r.get("node_id")}
    loss_doc_paths = {(r.get("document_id"), r.get("path")) for r in loss_map.values()}
    trn_node_ids = {r.get("node_id") for r in trn_map.values() if r.get("node_id")}
    trn_doc_paths = {(r.get("document_id"), r.get("path")) for r in trn_map.values()}
    unr_node_ids = {r.get("node_id") for r in unr_map.values() if r.get("node_id")}
    unr_doc_paths = {(r.get("document_id"), r.get("path")) for r in unr_map.values()}

    doc_node_disps: dict[str, dict[str, int]] = {
        did: {"preserved": 0, "dropped": 0, "transformed": 0, "unrepresentable": 0}
        for did in doc_map
    }
    for nid, nrec in node_map.items():
        did = nrec["document_id"]
        npath = _require_str(nrec.get("path"), f"nodes.{nid}.path", max_len=256)
        ntype_raw = _pg_normalize_surface(_require_str(nrec.get("node_type"), f"nodes.{nid}.node_type", max_len=64))
        ntype_canon = _NODE_TYPE_ALIASES.get(ntype_raw)
        disp = _pg_normalize_surface(_require_str(nrec.get("disposition"), f"nodes.{nid}.disposition"))
        if disp in doc_node_disps.get(did, {}):
            doc_node_disps[did][disp] += 1
        if ntype_canon is None:
            refusals.append("out_of_inventory_node_type_refused")
            contradictions.append(f"invalid_node_type:{nid}")
        # Bind path & strict type against source_payload when present
        if did in src_paths_by_doc:
            if npath not in src_paths_by_doc[did]:
                refusals.append("node_path_not_in_source_refused")
                contradictions.append(f"node_path_unbound_source:{nid}")
            elif ntype_canon is not None:
                actual_src_t, _ = src_paths_by_doc[did][npath]
                if ntype_canon != actual_src_t:
                    refusals.append("node_type_mismatch_refused")
                    contradictions.append(f"node_type_mismatch_source:{nid}")
        # Bind preserved node path/type/value against target_payload when present
        if did in tgt_paths_by_doc and disp == "preserved":
            if npath not in tgt_paths_by_doc[did]:
                refusals.append("preserved_node_missing_in_target_refused")
                contradictions.append(f"node_path_unbound_target:{nid}")
            else:
                actual_tgt_t, actual_tgt_v = tgt_paths_by_doc[did][npath]
                if ntype_canon is not None and ntype_canon != actual_tgt_t:
                    refusals.append("node_type_mismatch_target_refused")
                    contradictions.append(f"node_type_mismatch_target:{nid}")
                if did in src_paths_by_doc and npath in src_paths_by_doc[did]:
                    actual_src_t, actual_src_v = src_paths_by_doc[did][npath]
                    if actual_src_t != actual_tgt_t or actual_src_v != actual_tgt_v:
                        refusals.append("preserved_node_value_mutated_refused")
                        contradictions.append(f"node_value_mutated:{nid}")
        # Disposition <-> loss/drop/transform/unrepresentable record binding
        if disp == "dropped":
            has_drop = nid in drop_node_ids or (did, npath) in drop_doc_paths
            has_loss = nid in loss_node_ids or (did, npath) in loss_doc_paths
            if not has_drop or not has_loss:
                reasons.append("dropped_node_missing_loss_record")
                contradictions.append(f"dropped_node_unaccounted:{nid}")
        elif disp == "transformed":
            if nid not in trn_node_ids and (did, npath) not in trn_doc_paths:
                reasons.append("transformed_node_missing_record")
                contradictions.append(f"transformed_node_unaccounted:{nid}")
        elif disp == "unrepresentable":
            if nid not in unr_node_ids and (did, npath) not in unr_doc_paths:
                reasons.append("unrepresentable_node_missing_record")
                contradictions.append(f"unrepresentable_node_unaccounted:{nid}")

    # Per-document node inventory count reconciliation when node records exist for the doc.
    for did, dcounts in doc_node_disps.items():
        total_doc_nodes = sum(dcounts.values())
        if total_doc_nodes == 0:
            continue
        dobj = doc_map[did]
        if total_doc_nodes != dobj["nodes_in"]:
            reasons.append("doc_node_inventory_count_mismatch")
        if dcounts["preserved"] != dobj["nodes_out"]:
            reasons.append("doc_node_preserved_count_mismatch")
        if dcounts["dropped"] != dobj["dropped_count"]:
            reasons.append("doc_node_dropped_count_mismatch")
        if dcounts["transformed"] != dobj["transformed_count"]:
            reasons.append("doc_node_transformed_count_mismatch")

    # Contradictions on round_trip_diffs vs doc round_trip_status == 'equal'
    for rrec in rtd_map.values():
        dobj = doc_map.get(rrec["document_id"])
        if dobj is not None and dobj["_rt_status"] == "equal":
            refusals.append("round_trip_diff_contradicts_equal_refused")
            contradictions.append(f"rt_diff_vs_equal:{rrec['document_id']}")

    # Seamless / lossless / faithful label contradiction check
    has_any_loss = (
        lossy_item_count > 0
        or len(loss_map) > 0
        or len(drop_map) > 0
        or len(trn_map) > 0
        or len(rtd_map) > 0
        or any(d["_inline_rt_diffs"] for d in doc_map.values())
    )
    has_any_failure = len(fld_map) > 0 or any(d["_doc_status"] == "failed" for d in doc_map.values())
    has_any_blocked_doc = any(d["_doc_status"] == "blocked" for d in doc_map.values())
    has_any_partial_doc = any(d["_doc_status"] == "partial" for d in doc_map.values())
    global_fav = _is_favourable_claim(lbl_str) or no_loss_flag
    doc_fav = any(_is_favourable_claim(d.get("claimed_label")) for d in doc_map.values())
    if (global_fav or doc_fav) and (has_any_loss or blocked_unrep_count > 0 or has_any_failure or has_any_blocked_doc):
        refusals.append("seamless_label_contradicted_refused")
        contradictions.append("favourable_label_contradicted_by_recorded_loss_or_failure")
    elif global_fav or doc_fav:
        # Even when zero loss is declared on a faithful complete conversion, a favourable
        # label such as "seamless" or "lossless" must NOT stand uncontradicted.
        contradictions.append("favourable_label_cannot_stand_uncontradicted")
        if zero_loss_expected and missing_inv_count == 0 and not label_only_inv and inv_map is not None:
            refusals.append("seamless_label_refused")

    # Empty loss set on claimed faithful/seamless conversion requires zero_loss_expected + reconciled inventory
    unverified_no_loss = False
    if (global_fav or doc_fav) and not has_any_loss and blocked_unrep_count == 0 and not has_any_failure:
        if not zero_loss_expected or missing_inv_count > 0 or label_only_inv or inv_map is None:
            unverified_no_loss = True
            reasons.append("empty_loss_set_unverified")

    # Minimum document floor
    if len(doc_map) < eff_policy["min_document_count"]:
        reasons.append("below_min_document_count_floor")

    # Verdict derivation (never trusting labels!)
    if refusals:
        verdict = "blocked_conversion_violation"
    elif blocked_unrep_count > 0 or has_any_blocked_doc:
        verdict = "blocked_unrepresentable"
    elif unsupported_format_count > 0:
        verdict = "unknown_unsupported_format"
    elif len(doc_map) == 0:
        verdict = "unknown_empty_documents"
        if "empty_documents" not in reasons:
            reasons.append("empty_documents")
    elif unverified_no_loss:
        verdict = "unknown_unverified_no_loss"
    elif (
        missing_inv_count > 0
        or label_only_inv
        or unsealed_count > 0
        or not nodes_reconciled
        or "whole_scope_missing_reference_inventory" in reasons
        or "below_min_document_count_floor" in reasons
        or "dropped_record_count_mismatch" in reasons
        or "transformed_record_count_mismatch" in reasons
        or "round_trip_claimed_without_proof" in reasons
        or "obfuscated_declared_label" in reasons
        or "stale_or_future_timestamp" in reasons
        or "toml_write_unsupported" in reasons
        or "target_payload_missing_digest" in reasons
        or "dropped_node_missing_loss_record" in reasons
        or "transformed_node_missing_record" in reasons
        or "unrepresentable_node_missing_record" in reasons
        or "doc_node_inventory_count_mismatch" in reasons
        or "doc_node_preserved_count_mismatch" in reasons
        or "doc_node_dropped_count_mismatch" in reasons
        or "doc_node_transformed_count_mismatch" in reasons
        or has_any_failure
        or has_any_partial_doc
    ):
        verdict = "unknown_incomplete"
    elif ambiguous_polarity_count > 0:
        verdict = "unknown_polarity"
    elif has_any_loss:
        verdict = "lossy_declared"
    else:
        # Shared record-binding guard (Item 0) gates conversion_complete_verified!
        _rbg_res = _rbg_verify(
            _RBG_CONTRACTS["conversion_loss_ledger"],
            {
                "inventory": inv_map,
                "source_formats": src_fmt_raw,
                "target_formats": tgt_fmt_raw,
                "converter_versions": ver_raw,
                "documents": doc_raw,
                "nodes": node_raw,
                "loss_records": loss_raw,
            },
            inventory=inv_map,
            as_of_utc=as_of_utc,
        )
        verdict, _rbg_findings = _rbg_guard_complete(
            surface="conversion_loss_ledger",
            candidate_verdict="conversion_complete_verified",
            complete_verdicts=_RBG_CONTRACTS["conversion_loss_ledger"].complete_verdicts,
            binding_result=_rbg_res,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_polarity",
            blocked_verdict="blocked_conversion_violation",
        )
        for _rf in _rbg_findings:
            reasons.append(f"record_binding_{_rf.axis}_{_rf.reason}")
            if _rf.severity == "block":
                refusals.append(f"record_binding_{_rf.reason}")
                contradictions.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")
            else:
                caveats.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")

    # Failed documents always remain in denominator.
    denom = {
        "document_count": len(doc_map),
        "failed_document_count": len(fld_map),
        "source_format_count": len(src_fmt_map),
        "target_format_count": len(tgt_fmt_map),
        "converter_version_count": len(ver_map),
        "node_count": len(node_map),
        "loss_record_count": len(loss_map),
        "dropped_count": len(drop_map),
        "transformed_count": len(trn_map),
        "unrepresentable_count": len(unr_map),
        "round_trip_diff_count": len(rtd_map),
    }
    node_accounting = {
        "nodes_in": total_nodes_in,
        "nodes_out": total_nodes_out,
        "dropped": total_dropped,
        "transformed": total_transformed,
        "reconciled": nodes_reconciled,
    }
    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "audit_id": aid,
        "verdict": verdict,
        "faithful": verdict == "conversion_complete_verified",
        "seamless_claim_valid": False,
        "absence_claimable": False,
        "offline_records_only": True,
        "live_probe_executed": False,
        "declared_label": lbl_str,
        "declared_scope": scope_str,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "de_scoped_formats": sorted(NON_STDLIB_DESCOPED_FORMATS),
        "loss_classes_covered": list(LOSS_CLASSES),
        "loss_counts_by_class": loss_classes_seen,
        "denominator": denom,
        "node_accounting": node_accounting,
        "document_audits": doc_audits,
        "refusals": sorted(set(refusals)),
        "reasons": sorted(set(reasons)),
        "contradictions": sorted(set(contradictions)),
        "caveats": sorted(set(caveats)),
        "policy": eff_policy,
    }
    report["report_seal"] = compute_report_seal(report)
    return report


# ---------------------------------------------------------------------------
# Seal verification, KG export, and 3 surface projections
# ---------------------------------------------------------------------------


def verify_report_seal(
    report: Mapping[str, Any],
    *,
    source_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify report seal integrity and optionally re-derive from source records."""
    rep = _require_mapping(report, "report")
    supplied_seal = rep.get("report_seal")
    if type(supplied_seal) is not str or not supplied_seal.strip():
        raise ConversionLossLedgerFailure("Missing report_seal on conversion loss ledger report")
    expected_seal = compute_report_seal(rep)
    seal_ok = supplied_seal == expected_seal
    source_ok = False
    disagreements: list[str] = []
    if source_kwargs is not None:
        rederived = evaluate_conversion_loss_ledger(**dict(source_kwargs))
        if rederived["verdict"] != rep.get("verdict"):
            disagreements.append("verdict_mismatch")
        if rederived["denominator"] != rep.get("denominator"):
            disagreements.append("denominator_mismatch")
        if rederived["node_accounting"] != rep.get("node_accounting"):
            disagreements.append("node_accounting_mismatch")
        if rederived["loss_counts_by_class"] != rep.get("loss_counts_by_class"):
            disagreements.append("loss_counts_mismatch")
        if rederived["report_seal"] != supplied_seal:
            disagreements.append("report_seal_mismatch")
        source_ok = not disagreements
    return {
        "seal_valid": seal_ok,
        "source_binding_verified": source_ok,
        "disagreements": disagreements,
        "absence_claimable": False,
    }


def export_cll_kg_triples(
    report: Mapping[str, Any],
    *,
    source_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project verified conversion loss ledger verdicts/counts verbatim into kg_triples/1."""
    rep = _require_mapping(report, "report")
    aid = str(rep.get("audit_id") or "unknown-audit")
    subj = f"cll:{aid}"
    chk = verify_report_seal(rep, source_kwargs=source_kwargs)

    if source_kwargs is not None:
        if not chk["seal_valid"] or not chk["source_binding_verified"]:
            raise ConversionLossLedgerFailure(
                f"Forged or re-sealed conversion loss ledger report refused: {chk['disagreements'] or ['seal_invalid']}"
            )
        verified_rep = evaluate_conversion_loss_ledger(**dict(source_kwargs))
        verdict = verified_rep["verdict"]
        denom = verified_rep["denominator"]
        nacc = verified_rep["node_accounting"]
        lcounts = verified_rep["loss_counts_by_class"]
        verification_mode = "source_rederived"
    else:
        if not chk["seal_valid"]:
            raise ConversionLossLedgerFailure("Seal verification failed on no-source conversion loss ledger export")
        # No-source cross-check: seal-only record NEVER projects complete/faithful verdict!
        raw_verdict = str(rep.get("verdict") or "unknown_incomplete")
        audits = rep.get("document_audits")
        denom = rep.get("denominator") if isinstance(rep.get("denominator"), Mapping) else {}
        nacc = rep.get("node_accounting") if isinstance(rep.get("node_accounting"), Mapping) else {}
        lcounts = rep.get("loss_counts_by_class") if isinstance(rep.get("loss_counts_by_class"), Mapping) else {}
        if not isinstance(audits, list) or len(audits) != denom.get("document_count"):
            verdict = "unknown_unverified_no_source"
        elif raw_verdict == "conversion_complete_verified":
            verdict = "unknown_unverified_no_source"
        else:
            verdict = raw_verdict
        verification_mode = "seal_only_downgraded"

    triples: list[dict[str, str]] = [
        {"subject": subj, "predicate": "cll_verdict", "object": verdict},
        {"subject": subj, "predicate": "cll_absence_claimable", "object": "false"},
        {"subject": subj, "predicate": "cll_seamless_claim_valid", "object": "false"},
        {"subject": subj, "predicate": "cll_verification_mode", "object": verification_mode},
        {"subject": subj, "predicate": "cll_document_count", "object": str(denom.get("document_count", 0))},
        {"subject": subj, "predicate": "cll_failed_document_count", "object": str(denom.get("failed_document_count", 0))},
        {"subject": subj, "predicate": "cll_loss_record_count", "object": str(denom.get("loss_record_count", 0))},
        {"subject": subj, "predicate": "cll_dropped_count", "object": str(denom.get("dropped_count", 0))},
        {"subject": subj, "predicate": "cll_transformed_count", "object": str(denom.get("transformed_count", 0))},
        {"subject": subj, "predicate": "cll_unrepresentable_count", "object": str(denom.get("unrepresentable_count", 0))},
        {"subject": subj, "predicate": "cll_round_trip_diff_count", "object": str(denom.get("round_trip_diff_count", 0))},
        {"subject": subj, "predicate": "cll_nodes_in", "object": str(nacc.get("nodes_in", 0))},
        {"subject": subj, "predicate": "cll_nodes_out", "object": str(nacc.get("nodes_out", 0))},
    ]
    for cls in LOSS_CLASSES:
        triples.append({"subject": subj, "predicate": f"cll_loss_class_{cls}", "object": str(lcounts.get(cls, 0))})
    return {
        "schema": KG_SCHEMA,
        "port": "kg_triples/1",
        "verification_mode": verification_mode,
        "absence_claimable": False,
        "triple_count": len(triples),
        "triples": triples,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    source_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    chk = verify_report_seal(report, source_kwargs=source_kwargs)
    ok = bool(chk["seal_valid"] and (chk["source_binding_verified"] if source_kwargs is not None else False))
    verdict = str(report.get("verdict") or "unknown_incomplete") if ok else "unknown_unverified"
    return {
        "surface": "portal_hub",
        "audit_id": report.get("audit_id"),
        "verdict": verdict,
        "conversion_complete_verified": bool(ok and verdict == "conversion_complete_verified"),
        "absence_claimable": False,
        "source_binding_verified": chk["source_binding_verified"],
    }


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    source_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    chk = verify_report_seal(report, source_kwargs=source_kwargs)
    ok = bool(chk["seal_valid"] and (chk["source_binding_verified"] if source_kwargs is not None else False))
    verdict = str(report.get("verdict") or "unknown_incomplete") if ok else "unknown_unverified"
    return {
        "surface": "model_gateway",
        "audit_id": report.get("audit_id"),
        "verdict": verdict,
        "allow_faithful_use": bool(ok and verdict == "conversion_complete_verified"),
        "absence_claimable": False,
        "source_binding_verified": chk["source_binding_verified"],
    }


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    source_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    chk = verify_report_seal(report, source_kwargs=source_kwargs)
    ok = bool(chk["seal_valid"] and (chk["source_binding_verified"] if source_kwargs is not None else False))
    verdict = str(report.get("verdict") or "unknown_incomplete") if ok else "unknown_unverified"
    return {
        "surface": "policy_compile",
        "audit_id": report.get("audit_id"),
        "verdict": verdict,
        "compile_conversion_clean": bool(ok and verdict == "conversion_complete_verified"),
        "absence_claimable": False,
        "source_binding_verified": chk["source_binding_verified"],
    }
