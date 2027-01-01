"""Pure-stdlib tiny-specialist table extractor provenance & honesty verifier (Trend3 #8).

Concept mined from tablextract (context-dot-dev/tablextract, MIT, v0.1.1) —
concept only, no code or text copied, product not adopted: a small (~39KB)
decision-tree specialist classifies row/cell roles (header/section/total/
footnote) and assembles records keyed by header offline with a published model
digest. Gap closed here: cell-level provenance. An extraction is a denominator
claim — every table/row/cell accounted, every field traceable to a bound cell —
not a model asserting "extracted".

Offline records/fixtures only — live document fetching, OCR engines, LLM API
extractors, and shell runner surfaces are parked pending a separate bounds
decision and explicitly de-scoped.

Key invariants:
- **Table denominator**: tables/rows/cells enumerated as classified/
  unclassified/unknown/role_contradicted, reconciled both directions against
  per-cell records. Dropped row/cell never yields clean extraction. Empty table
  or zero cells under any scope label = unknown, never vacuously extracted.
  Subset of tables presented as whole document is blocked by shape.
- **Role derivation**: role bound to shape + model digest on the cell
  classification record. Header/total/footnote label contradicted by position
  or shape is named. Unknown role kind = unknown cell, never dropped. Duplicate
  header keys require a bound disambiguation record or are blocked; header key
  alias variants bound to the same column dedupe cleanly, contradictory
  duplicates are named.
- **Cell provenance denominator**: source id + page/span/coordinate per field,
  reconciled field-by-field both directions. Missing provenance caps partial;
  invented coordinate (out of table/document bounds, ghost source, malformed or
  contradictory coord text) blocks. Field value reconciles against bound cell
  value by exact comparison unless the same closed-set normalization rule is
  declared on both sides.
- **Specialist-vs-LLM accounting**: cost, latency, and model digest recorded
  per table. Fallback to LLM is named honestly in the denominator. Specialist
  claim with LLM-shaped record (missing digest, digest mismatch vs declared
  specialist, llm_fallback_used=True, or token_count>0) demotes/blocks. Mixed
  extraction is labelled mixed by derived counts, never by supplied flag.
- **Benchmark honesty**: accuracy claims carry denominator + label provenance.
  Self-labelled/LLM-jury denominators are caveated by shape; absent/zero
  denominator = unknown accuracy, never 0%/100%. Accuracy interval is gated on
  the lower bound as exact integer rationals (no floats). Per-role accuracy is
  reconciled so whole-table accuracy never hides a failing role subset.
- **Secret/identifier masking**: every surface (including reports/exports)
  masks secrets and home-path identifiers via shared ``secret_shape_guard``;
  redaction alone never passes.
- **Policy floors & strict types**: unknown keys block at every level; null
  policy = declared bounded defaults; strict types throughout (no floats,
  bool-as-int, NaN/Infinity, or huge ints).
- **Seals & shared verdict-vs-shape guard**: unkeyed SHA-256 tamper-evident
  checksums (NOT keyed signatures). Every export and projection routes through
  ``_compose.verdict_shape_guard.check_verdict_shape``.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  projection, and KG triple.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import re
from typing import Any
import unicodedata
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

POLICY_SCHEMA = "compose_core.tse_policy/1"
INVENTORY_SCHEMA = "compose_core.tse_inventory/1"
TABLE_SCHEMA = "compose_core.tse_table/1"
CELL_SCHEMA = "compose_core.tse_cell/1"
FIELD_SCHEMA = "compose_core.tse_field/1"
PROVENANCE_SCHEMA = "compose_core.tse_provenance/1"
ACCOUNTING_SCHEMA = "compose_core.tse_accounting/1"
BENCHMARK_SCHEMA = "compose_core.tse_benchmark/1"
REPORT_SCHEMA = "compose_core.tse_report/1"
KG_SCHEMA = "compose_core.tse_kg_triples/1"

POLICY_SEAL_PREFIX = "tsepl:"
INVENTORY_SEAL_PREFIX = "tseinv:"
TABLE_SEAL_PREFIX = "tsetbl:"
CELL_SEAL_PREFIX = "tsecell:"
FIELD_SEAL_PREFIX = "tsefld:"
PROVENANCE_SEAL_PREFIX = "tseprv:"
ACCOUNTING_SEAL_PREFIX = "tseacc:"
BENCHMARK_SEAL_PREFIX = "tsebm:"
REPORT_SEAL_PREFIX = "tserep:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_document_fetcher",
    "live_ocr_engine",
    "live_llm_extractor_api",
    "live_shell_runner",
)

VERDICT_EXTRACTED = "extracted_verified"
VERDICT_MIXED = "mixed_extraction"
VERDICT_PARTIAL = "partial"
VERDICT_UNKNOWN = "unknown"
VERDICT_UNKNOWN_POLARITY = "unknown_polarity"
VERDICT_BLOCKED = "blocked"

ALLOWED_VERDICTS: frozenset[str] = frozenset(
    {
        VERDICT_EXTRACTED,
        VERDICT_MIXED,
        VERDICT_PARTIAL,
        VERDICT_UNKNOWN,
        VERDICT_UNKNOWN_POLARITY,
        VERDICT_BLOCKED,
    }
)
COMPLETE_VERDICTS: frozenset[str] = frozenset({VERDICT_EXTRACTED})
ALLOWED_PHASES: frozenset[str] = frozenset({"reconciled", "mixed", "partial", "unknown", "blocked"})
COMPLETE_PHASES_BY_VERDICT: dict[str, frozenset[str]] = {
    VERDICT_EXTRACTED: frozenset({"reconciled"}),
}

SOURCE_KINDS: frozenset[str] = frozenset(
    {"pdf_native", "html_table", "csv_grid", "xlsx_sheet", "scanned_ocr", "markdown_table", "unknown"}
)
_SOURCE_KIND_ALIASES: dict[str, str] = {
    "pdf": "pdf_native",
    "html": "html_table",
    "csv": "csv_grid",
    "xlsx": "xlsx_sheet",
    "excel": "xlsx_sheet",
    "ocr": "scanned_ocr",
    "markdown": "markdown_table",
    "md": "markdown_table",
}

ROLE_KINDS: frozenset[str] = frozenset({"header", "data", "section", "total", "footnote", "unknown"})
_ROLE_KIND_ALIASES: dict[str, str] = {
    "hdr": "header",
    "head": "header",
    "col_header": "header",
    "body": "data",
    "value": "data",
    "cell": "data",
    "sec": "section",
    "section_header": "section",
    "subheading": "section",
    "sum": "total",
    "subtotal": "total",
    "grand_total": "total",
    "summary": "total",
    "note": "footnote",
    "fn": "footnote",
    "footer": "footnote",
}

NORMALIZATION_RULES: frozenset[str] = frozenset({"none", "trim_ws", "casefold_ws", "currency_strip", "unknown"})

EXTRACTOR_KINDS: frozenset[str] = frozenset({"tiny_specialist", "llm_fallback", "rule_heuristic", "unknown"})
_EXTRACTOR_KIND_ALIASES: dict[str, str] = {
    "specialist": "tiny_specialist",
    "decision_tree": "tiny_specialist",
    "small_specialist": "tiny_specialist",
    "llm": "llm_fallback",
    "fallback_llm": "llm_fallback",
    "model_fallback": "llm_fallback",
    "heuristic": "rule_heuristic",
    "rule": "rule_heuristic",
}

EXTRACTION_MODES: frozenset[str] = frozenset({"specialist_only", "llm_fallback_only", "mixed", "unknown"})
_EXTRACTION_MODE_ALIASES: dict[str, str] = {
    "specialist": "specialist_only",
    "pure_specialist": "specialist_only",
    "llm_only": "llm_fallback_only",
    "fallback_only": "llm_fallback_only",
    "hybrid": "mixed",
}

TABLE_STATUSES: frozenset[str] = frozenset({"extracted", "partial", "dropped", "unknown"})

BENCHMARK_ROLES: frozenset[str] = frozenset({"all", "header", "data", "section", "total", "footnote", "unknown"})
_BENCHMARK_ROLE_ALIASES: dict[str, str] = {
    "whole": "all",
    "whole_table": "all",
    "overall": "all",
    **_ROLE_KIND_ALIASES,
}

LABEL_PROVENANCES: frozenset[str] = frozenset(
    {"human_adjudicated", "gold_external", "self_labelled", "llm_jury", "unknown"}
)
_LABEL_PROV_ALIASES: dict[str, str] = {
    "human": "human_adjudicated",
    "gold": "gold_external",
    "external_gold": "gold_external",
    "self": "self_labelled",
    "self_labeled": "self_labelled",
    "llm_judge": "llm_jury",
    "jury": "llm_jury",
}

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)
_SHA256_RE = re.compile(r"^sha256:([0-9a-f]{64})$", re.IGNORECASE)
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")
_CONCAT_WHOLE_SCOPE_RE = re.compile(
    r"^(?:whole|entire|full|total|all|every|complete|global)"
    r"(?:doc|document|docs|documents|table|tables|run|runs|extract|extraction|fleet|surface|surfaces|scope|universe|inv|inventory)?"
    r"(?:view|scope|set|list|inv|inventory)?$"
)
_COORD_RC0_RE = re.compile(r"^r(\d+)c(\d+)$", re.IGNORECASE)
_COORD_A1_RE = re.compile(r"^([a-z]{1,4})(\d+)$", re.IGNORECASE)
_COORD_R1C1_RE = re.compile(r"^r(\d+)c(\d+)_1$", re.IGNORECASE)

_HARD_MAX_ITEMS = 100_000
_MAX_SAFE_INT = 10**18
_MAX_DEN_HARD = 1_000_000
_DEFAULT_MAX_RECORD_AGE_SECONDS = 86_400 * 7

_TSE_DOMAIN_TOKENS: frozenset[str] = frozenset(
    {
        "table", "tables", "cell", "cells", "row", "rows", "col", "column",
        "columns", "header", "headers", "section", "total", "subtotal", "footnote",
        "data", "field", "fields", "record", "records", "document", "doc", "whole",
        "extraction", "extracted", "extract", "extractor", "specialist", "tiny",
        "llm", "fallback", "mixed", "provenance", "provenanced", "coord",
        "coordinate", "span", "page", "benchmark", "accuracy", "interval",
        "lower", "bound", "digest", "role", "roles", "verified", "reconciled",
        "complete", "clean", "honest", "valid", "exact", "ok", "pass", "passed",
        "offline", "fixture", "surface", "fleet", "scope", "human", "gold",
        "disambiguated", "accounting", "cost", "latency",
    }
)

_TSE_HEDGE_OR_NEG_TOKENS: frozenset[str] = frozenset(
    {
        "not", "no", "never", "none", "un", "non", "without", "absent",
        "effectively", "mostly", "nearly", "almost", "roughly", "approx",
        "approximately", "partially", "partial", "maybe", "perhaps", "likely",
        "unlikely", "supposedly", "allegedly", "assumed", "presumed", "near",
        "barely", "marginally", "quasi", "pseudo", "virtually", "essentially",
        "practically", "ostensibly", "tentatively", "provisionally", "pending",
        "todo", "tbd", "skip", "skipped", "ignored", "bypass", "bypassed",
        "unverified", "unproven", "unclassified", "dropped", "missing", "failed",
        "broken", "incomplete", "dirty", "unsafe", "invalid", "stale",
        "deferred", "wip", "draft", "fake", "stub", "dummy", "unknown",
        "self", "declared", "done", "jury", "invented", "ghost", "mismatch",
        "contradicted", "contradictory", "overwrite", "overwritten", "unbounded",
    }
)

_TSE_AFFIRMED_LABEL_RE = re.compile(
    r"^(?:extracted|verified|provenanced|reconciled|clean|valid|honest|exact|proven|bound|complete|ok|pass|passed|disambiguated)"
    r"(?:_(?:extracted|verified|provenanced|reconciled|clean|valid|honest|exact|proven|bound|complete|ok|pass|passed|disambiguated|table|tables|cell|cells|row|rows|field|fields|doc|document|whole|provenance|specialist|role|roles|benchmark|accounting|header|total|footnote))*$"
)

_SUMMARY_PREFIX_RE = re.compile(r"^\s*(?:total|grand\s+total|subtotal|sum)\b", re.IGNORECASE)
_FOOTNOTE_PREFIX_RE = re.compile(r"^\s*(?:\*+|†|‡|note\s*[:\-]|footnote\s*[:\-])", re.IGNORECASE)

# ---------------------------------------------------------------------------
# Policy defaults & floors
# ---------------------------------------------------------------------------

_MAX_SPECIALIST_MODEL_SIZE_BYTES = 1_048_576
_MAX_SPECIALIST_COST_MICROUNITS = 100

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "max_items": 4096,
    "max_record_age_seconds": _DEFAULT_MAX_RECORD_AGE_SECONDS,
    "min_accuracy_lower_num": 8,
    "min_accuracy_lower_den": 10,
    "max_specialist_model_size_bytes": _MAX_SPECIALIST_MODEL_SIZE_BYTES,
    "max_specialist_cost_microunits": _MAX_SPECIALIST_COST_MICROUNITS,
    "require_model_digest": True,
    "require_cell_provenance": True,
    "require_exact_value_match": True,
    "require_benchmark_label_provenance": True,
    "require_header_disambiguation": True,
    "allow_llm_as_specialist": False,
    "allow_self_labelled_benchmark": False,
    "allow_dropped_cells": False,
    "allow_zero_cell_complete": False,
    "allow_secret_redaction_pass": False,
}

_POLICY_TRUE_FLOORS: tuple[str, ...] = (
    "require_model_digest",
    "require_cell_provenance",
    "require_exact_value_match",
    "require_benchmark_label_provenance",
    "require_header_disambiguation",
)
_POLICY_FALSE_FLOORS: tuple[str, ...] = (
    "allow_llm_as_specialist",
    "allow_self_labelled_benchmark",
    "allow_dropped_cells",
    "allow_zero_cell_complete",
    "allow_secret_redaction_pass",
)

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys()) | frozenset({"policy_seal"})

ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "declared_scope",
        "declared_table_ids",
        "declared_table_count",
        "declared_cell_ids",
        "declared_cell_count",
        "declared_field_ids",
        "declared_field_count",
        "declared_provenance_ids",
        "declared_provenance_count",
        "declared_accounting_ids",
        "declared_accounting_count",
        "declared_benchmark_ids",
        "declared_benchmark_count",
        "claimed_tables_count",
        "claimed_cells_count",
        "claimed_fields_provenanced_count",
        "claimed_extraction_mode",
        "claimed_whole_document_extracted",
        "inventory_seal",
    }
)

ALLOWED_TABLE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "table_id",
        "doc_id",
        "doc_digest",
        "run_id",
        "run_digest",
        "source_kind",
        "page_num",
        "doc_page_count",
        "doc_span_end",
        "row_count",
        "col_count",
        "declared_sparse",
        "declared_cell_count",
        "declared_record_count",
        "expected_cell_ids",
        "expected_field_ids",
        "expected_accounting_id",
        "declared_scope",
        "declared_status",
        "model_id",
        "model_digest",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "table_seal",
    }
)

ALLOWED_CELL_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "cell_id",
        "table_id",
        "doc_id",
        "doc_digest",
        "run_id",
        "run_digest",
        "row_idx",
        "col_idx",
        "page_num",
        "span_start",
        "span_end",
        "coord_text",
        "raw_value",
        "normalized_value",
        "normalization_rule",
        "role",
        "declared_role",
        "header_key",
        "canonical_column_id",
        "disambiguation_id",
        "model_id",
        "model_digest",
        "is_summary_row_shape",
        "is_footnote_shape",
        "classified",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "cell_seal",
    }
)

ALLOWED_FIELD_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "field_id",
        "table_id",
        "doc_id",
        "doc_digest",
        "run_id",
        "run_digest",
        "record_idx",
        "header_key",
        "canonical_column_id",
        "extracted_value",
        "normalized_value",
        "normalization_rule",
        "provenance_id",
        "source_cell_id",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "field_seal",
    }
)

ALLOWED_PROVENANCE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "provenance_id",
        "field_id",
        "table_id",
        "cell_id",
        "doc_id",
        "doc_digest",
        "run_id",
        "run_digest",
        "source_kind",
        "page_num",
        "row_idx",
        "col_idx",
        "span_start",
        "span_end",
        "coord_text",
        "bound_cell_value",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "provenance_seal",
    }
)

ALLOWED_ACCOUNTING_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "accounting_id",
        "table_id",
        "doc_id",
        "doc_digest",
        "run_id",
        "run_digest",
        "extractor_kind",
        "claimed_extractor_kind",
        "model_id",
        "model_digest",
        "llm_fallback_used",
        "cost_microunits",
        "declared_cost_ceiling_microunits",
        "cost_ceiling_declared_at_utc",
        "latency_ms",
        "model_size_bytes",
        "token_count",
        "declared_mode",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "accounting_seal",
    }
)

ALLOWED_BENCHMARK_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "benchmark_id",
        "doc_id",
        "doc_digest",
        "run_id",
        "run_digest",
        "role",
        "correct_count",
        "total_count",
        "interval_lower_num",
        "interval_lower_den",
        "interval_upper_num",
        "interval_upper_den",
        "label_provenance",
        "claimed_accuracy_num",
        "claimed_accuracy_den",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "benchmark_seal",
    }
)

ALLOWED_REFERENCE_INV_KEYS: frozenset[str] = frozenset(
    {
        "table_ids",
        "cell_ids",
        "field_ids",
        "provenance_ids",
        "accounting_ids",
        "benchmark_ids",
        "unclassified_cell_ids",
        "missing_provenance_field_ids",
        "llm_fallback_table_ids",
    }
)


class TinySpecialistExtractorFailure(ValueError):
    """Typed failure raised on malformed, unsealed, or policy-violating input."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.reason = message
        super().__init__(f"[{code}] {message}")


# ---------------------------------------------------------------------------
# Serialization, seals, strict primitives
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _compute_seal(prefix: str, obj: Mapping[str, Any], seal_key: str) -> str:
    body = {k: v for k, v in obj.items() if k != seal_key}
    return prefix + _sha256_hex(_canonical_json(body))


def compute_digest(label: str) -> str:
    if type(label) is not str:
        raise TinySpecialistExtractorFailure("type_error", "digest label must be str")
    return "sha256:" + _sha256_hex(label)


def compute_policy_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(POLICY_SEAL_PREFIX, obj, "policy_seal")


def compute_inventory_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(INVENTORY_SEAL_PREFIX, obj, "inventory_seal")


def compute_table_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(TABLE_SEAL_PREFIX, obj, "table_seal")


def compute_cell_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(CELL_SEAL_PREFIX, obj, "cell_seal")


def compute_field_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(FIELD_SEAL_PREFIX, obj, "field_seal")


def compute_provenance_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(PROVENANCE_SEAL_PREFIX, obj, "provenance_seal")


def compute_accounting_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(ACCOUNTING_SEAL_PREFIX, obj, "accounting_seal")


def compute_benchmark_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(BENCHMARK_SEAL_PREFIX, obj, "benchmark_seal")


def compute_report_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(REPORT_SEAL_PREFIX, obj, "report_seal")


def _check_seal(obj: Mapping[str, Any], seal_key: str, fn: Any, ctx: str, idx: int | None = None) -> str:
    loc = f"{ctx}[{idx}]" if idx is not None else ctx
    supplied = obj.get(seal_key)
    if type(supplied) is not str or not supplied.strip():
        raise TinySpecialistExtractorFailure("missing_seal", f"{loc}.{seal_key} missing or non-string")
    expected = fn(obj)
    if supplied != expected:
        raise TinySpecialistExtractorFailure("invalid_seal", f"{loc}.{seal_key} mismatch")
    return expected


def _reject_float_nan_anywhere(obj: Any, path: str = "root") -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            raise TinySpecialistExtractorFailure("non_finite_float", f"{path} contains NaN/Infinity")
        raise TinySpecialistExtractorFailure("type_error", f"{path} must not be float; use exact integer ratios")
    if isinstance(obj, int):
        if abs(obj) > _MAX_SAFE_INT:
            raise TinySpecialistExtractorFailure("out_of_bounds", f"{path} exceeds integer bound")
        return
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            _reject_float_nan_anywhere(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _reject_float_nan_anywhere(v, f"{path}[{i}]")


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise TinySpecialistExtractorFailure("type_error", f"{field} must be strict str")
    if not allow_empty and not val.strip():
        raise TinySpecialistExtractorFailure("empty_value", f"{field} must be non-empty")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise TinySpecialistExtractorFailure("type_error", f"{field} must be strict bool")
    return val


def _require_strict_int(val: Any, field: str, *, min_val: int = 0, max_val: int = _MAX_SAFE_INT) -> int:
    if type(val) is not int:
        raise TinySpecialistExtractorFailure("type_error", f"{field} must be strict int")
    if val < min_val or val > max_val:
        raise TinySpecialistExtractorFailure("out_of_bounds", f"{field}={val} outside [{min_val}, {max_val}]")
    return val


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field).strip()
    if not _ISO_UTC_RE.match(s):
        raise TinySpecialistExtractorFailure("invalid_timestamp", f"{field} must be ISO-8601 UTC timestamp")
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError as exc:
        raise TinySpecialistExtractorFailure("invalid_timestamp", f"{field} invalid timestamp") from exc
    return dt.astimezone(timezone.utc)


def _normalize_digest(val: Any, field: str, *, allow_null: bool = False) -> str | None:
    if val is None:
        if allow_null:
            return None
        raise TinySpecialistExtractorFailure("missing_digest", f"{field} must be non-null digest")
    s = _require_strict_str(val, field).strip()
    m = _SHA256_RE.match(s)
    if m:
        return f"sha256:{m.group(1).lower()}"
    if _HEX64_RE.match(s):
        return f"sha256:{s.lower()}"
    if s.lower().startswith("b64:"):
        raw_b64 = s[4:].strip()
        try:
            decoded = base64.b64decode(raw_b64.encode("ascii"), validate=True)
        except Exception as exc:
            raise TinySpecialistExtractorFailure("invalid_digest", f"{field} invalid base64 digest") from exc
        if len(decoded) != 32:
            raise TinySpecialistExtractorFailure("invalid_digest", f"{field} b64 digest must decode to 32 bytes")
        return f"sha256:{decoded.hex()}"
    raise TinySpecialistExtractorFailure("invalid_digest", f"{field} must be sha256:<64hex>, <64hex>, or b64:<32bytes>")


def _norm_token(raw: str) -> str:
    s = raw.strip().lower()
    s = re.sub(r"[\s\-/.:]+", "_", s)
    s = re.sub(r"_+", "_", s)
    return s.strip("_")


def _canon_id(raw: str) -> str:
    return _norm_token(raw)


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
    was_redacted: bool,
    field: str,
) -> tuple[str | None, bool, bool]:
    if raw_scope is None:
        return None, False, False
    if was_redacted:
        return REDACTED_IDENTIFIER_LABEL, True, False
    tok = _norm_token(unquote(raw_scope))
    whole = _is_whole_scope_claim(raw_scope)
    if whole:
        return "whole_document", False, True
    if tok in {"single_table", "subset", "partial_doc", "partial_document", "bounded_sample", "page_subset"}:
        return tok, False, False
    return tok or "unknown", True, False


def _sanitize_text_field(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
    *,
    allow_empty: bool = False,
) -> tuple[str | None, bool]:
    if val is None:
        return None, False
    s = _require_strict_str(val, field, allow_empty=allow_empty)
    has_secret = bool(_shared_scan_secret_shapes(s))
    has_ident = contains_identifier_label(s)
    if has_secret or has_ident:
        redactions.append({"field": field, "reason": "secret_or_identifier_shape"})
        return _shared_redact_identifier_label(s) if has_ident else "[REDACTED_SECRET]", True
    return s, False


def _validate_id(val: Any, field: str, redactions: list[dict[str, str]]) -> str:
    s = _require_strict_str(val, field)
    safe, red = _sanitize_text_field(s, field, redactions)
    if red:
        return safe or REDACTED_IDENTIFIER_LABEL
    return s.strip()


def _validate_id_list(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
) -> list[str] | None:
    if val is None:
        return None
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise TinySpecialistExtractorFailure("type_error", f"{field} must be sequence of strings or null")
    if len(val) > _HARD_MAX_ITEMS:
        raise TinySpecialistExtractorFailure("out_of_bounds", f"{field} exceeds hard max items")
    out: list[str] = []
    for i, item in enumerate(val):
        out.append(_validate_id(item, f"{field}[{i}]", redactions))
    return out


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
    res = _check_declared_label_strict(raw_lbl, allow_slug_id=True, extra_allowed_tokens=_TSE_DOMAIN_TOKENS)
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
    variants, saw_encoded, unknown_obf = decode_obfuscated_variants(raw_lbl)
    if unknown_obf or saw_encoded or (variants and variants[0].strip().lower() != raw_lbl.strip().lower()):
        polarity_unknown_reasons.append(f"encoded_declared_label:{field}")
        return
    tok = _norm_token(raw_lbl)
    parts = [p for p in tok.split("_") if p]
    if any(p in _TSE_HEDGE_OR_NEG_TOKENS for p in parts):
        polarity_unknown_reasons.append(f"hedged_or_negated_label:{field}")
        return
    if not _TSE_AFFIRMED_LABEL_RE.match(tok):
        polarity_unknown_reasons.append(f"unrecognized_polarity_label:{field}")


def _is_favourable_label(raw_lbl: str | None) -> bool:
    if not raw_lbl:
        return False
    tok = _norm_token(raw_lbl)
    parts = [p for p in tok.split("_") if p]
    if any(p in _TSE_HEDGE_OR_NEG_TOKENS for p in parts):
        return False
    return bool(_TSE_AFFIRMED_LABEL_RE.match(tok))


def _frac_ge(n1: int, d1: int, n2: int, d2: int) -> bool:
    return n1 * d2 >= n2 * d1


def _frac_gt(n1: int, d1: int, n2: int, d2: int) -> bool:
    return n1 * d2 > n2 * d1


def _col_letters_to_zero_idx(letters: str) -> int:
    acc = 0
    for ch in letters.upper():
        acc = acc * 26 + (ord(ch) - ord("A") + 1)
    return acc - 1


def _parse_coord_text(coord_text: str) -> tuple[int, int] | None:
    """Parse R0C0, A1, or R1C1_1 coordinate spellings into canonical 0-based (row, col)."""
    s = coord_text.strip()
    m = _COORD_RC0_RE.match(s)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = _COORD_R1C1_RE.match(s)
    if m:
        r, c = int(m.group(1)), int(m.group(2))
        if r < 1 or c < 1:
            return None
        return r - 1, c - 1
    m = _COORD_A1_RE.match(s)
    if m:
        col = _col_letters_to_zero_idx(m.group(1))
        row = int(m.group(2)) - 1
        if row < 0 or col < 0:
            return None
        return row, col
    return None


def _apply_normalization(val: str, rule: str) -> str:
    if rule == "none":
        return val
    if rule == "trim_ws":
        return re.sub(r"\s+", " ", val.strip())
    if rule == "casefold_ws":
        return re.sub(r"\s+", " ", val.strip()).casefold()
    if rule == "currency_strip":
        return re.sub(r"[\s,$€£]", "", val.strip())
    return val


_ZERO_WIDTH_RE = re.compile(r"[\u00ad\u200b\u200c\u200d\u200e\u200f\u202a-\u202e\u2060-\u2064\ufeff]")
_NON_ASCII_WS_RE = re.compile(r"[\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]")
_ALLOWED_NUMERIC_CHARS_RE = re.compile(r"^[0-9.,+\-()$€£ ]+$")
_NON_FINAL_TOTAL_LABEL_RE = re.compile(
    r"^\s*(?:sub[\s\-_]*total|sub[\s\-_]*sum|partial[\s\-_]*total|running[\s\-_]*total|interim[\s\-_]*total|section[\s\-_]*total|group[\s\-_]*total|carry[\s\-_]*forward|brought[\s\-_]*forward)\b",
    re.IGNORECASE,
)
_FINAL_TOTAL_PREFIX_RE = re.compile(
    r"^[ ]*(?:grand[ ]+total|total|sum)(?:[ ]*[:=\-][ ]*|[ ]+)",
    re.IGNORECASE,
)
_GRAND_TOTAL_PREFIX_RE = re.compile(
    r"^\s*grand[\s\-_]+total(?:\s*[:=\-]\s*|\s+)",
    re.IGNORECASE,
)
_STRICT_GROUPED_DECIMAL_RE = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d+)?$")
_STRICT_PLAIN_DECIMAL_RE = re.compile(r"^\d+(?:\.\d+)?$")


def _normalize_label_text(raw: str) -> str:
    """Normalize invisible zero-width characters, fullwidth forms, and Unicode whitespace for label matching."""
    cleaned = _ZERO_WIDTH_RE.sub("", raw)
    cleaned = unicodedata.normalize("NFKC", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _parse_decimal_value(raw: str, *, strip_summary_prefix: bool = False) -> Decimal | None:
    """Parse a numeric string strictly as finite Decimal (no floats).

    Validates numeric token character set (rejecting zero-width/invisible/soft-hyphen/NBSP/
    narrow-NBSP/fullwidth chars) AND comma thousands-grouping BEFORE any stripping or
    normalization on every call path.
    """
    if not isinstance(raw, str):
        return None
    if strip_summary_prefix:
        # Check non-final summary labels on normalized copy so obfuscated Subtotal is always rejected.
        if _NON_FINAL_TOTAL_LABEL_RE.match(_normalize_label_text(raw)):
            return None
        s = _FINAL_TOTAL_PREFIX_RE.sub("", raw.strip(" "), count=1)
    else:
        s = raw
    # Reject invisible/zero-width/soft-hyphen/non-ASCII whitespace or lookalike chars BEFORE any strip.
    if _ZERO_WIDTH_RE.search(s) or _NON_ASCII_WS_RE.search(s):
        return None
    s = s.strip(" ")
    if not s:
        return None
    if not _ALLOWED_NUMERIC_CHARS_RE.match(s):
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1].strip(" ")
    if not s:
        return None
    # Allow optional sign and optional currency symbol ($/€/£) around the sign, never internal commas/spaces.
    m_sign = re.match(r"^([+\-]) *(.*)$", s)
    sign = ""
    if m_sign:
        sign = m_sign.group(1)
        s = m_sign.group(2).strip(" ")
    if s and s[0] in "$€£":
        s = s[1:].strip(" ")
        if not sign:
            m_sign2 = re.match(r"^([+\-]) *(.*)$", s)
            if m_sign2:
                sign = m_sign2.group(1)
                s = m_sign2.group(2).strip(" ")
    if not s:
        return None
    if "," in s:
        if not _STRICT_GROUPED_DECIMAL_RE.match(s):
            return None
        num_str = s.replace(",", "")
    else:
        if not _STRICT_PLAIN_DECIMAL_RE.match(s):
            return None
        num_str = s
    try:
        d = Decimal(f"{sign}{num_str}")
    except InvalidOperation:
        return None
    if not d.is_finite():
        return None
    return -d if neg else d


# ---------------------------------------------------------------------------
# Normalizers
# ---------------------------------------------------------------------------


def _normalize_policy(raw_policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    if raw_policy is None:
        pol = dict(DEFAULT_POLICY)
        return pol, compute_policy_seal(pol)
    if not isinstance(raw_policy, Mapping):
        raise TinySpecialistExtractorFailure("type_error", "policy must be mapping or null")
    unk = sorted(set(raw_policy.keys()) - ALLOWED_POLICY_KEYS)
    if unk:
        raise TinySpecialistExtractorFailure("unknown_key", f"Unknown key(s) in policy: {unk}")
    if raw_policy.get("schema") != POLICY_SCHEMA:
        raise TinySpecialistExtractorFailure("schema_mismatch", f"policy.schema must be {POLICY_SCHEMA}")
    if "policy_seal" in raw_policy:
        _check_seal(raw_policy, "policy_seal", compute_policy_seal, "policy")
    max_items = _require_strict_int(
        raw_policy.get("max_items", DEFAULT_POLICY["max_items"]),
        "policy.max_items",
        min_val=1,
        max_val=_HARD_MAX_ITEMS,
    )
    max_age = _require_strict_int(
        raw_policy.get("max_record_age_seconds", DEFAULT_POLICY["max_record_age_seconds"]),
        "policy.max_record_age_seconds",
        min_val=1,
        max_val=_DEFAULT_MAX_RECORD_AGE_SECONDS,
    )
    ma_num = _require_strict_int(
        raw_policy.get("min_accuracy_lower_num", DEFAULT_POLICY["min_accuracy_lower_num"]),
        "policy.min_accuracy_lower_num",
        min_val=1,
        max_val=_MAX_DEN_HARD,
    )
    ma_den = _require_strict_int(
        raw_policy.get("min_accuracy_lower_den", DEFAULT_POLICY["min_accuracy_lower_den"]),
        "policy.min_accuracy_lower_den",
        min_val=1,
        max_val=_MAX_DEN_HARD,
    )
    if ma_num > ma_den:
        raise TinySpecialistExtractorFailure("out_of_bounds", "policy min_accuracy_lower_num cannot exceed den")
    if _frac_gt(DEFAULT_POLICY["min_accuracy_lower_num"], DEFAULT_POLICY["min_accuracy_lower_den"], ma_num, ma_den):
        raise TinySpecialistExtractorFailure(
            "policy_floor_violation",
            "policy min_accuracy_lower cannot be weaker than default floor 8/10",
        )
    max_spec_size = _require_strict_int(
        raw_policy.get("max_specialist_model_size_bytes", DEFAULT_POLICY["max_specialist_model_size_bytes"]),
        "policy.max_specialist_model_size_bytes",
        min_val=1,
        max_val=_MAX_SAFE_INT,
    )
    if max_spec_size > _MAX_SPECIALIST_MODEL_SIZE_BYTES:
        raise TinySpecialistExtractorFailure(
            "policy_floor_violation",
            f"policy max_specialist_model_size_bytes cannot exceed ceiling {_MAX_SPECIALIST_MODEL_SIZE_BYTES}",
        )
    max_spec_cost = _require_strict_int(
        raw_policy.get("max_specialist_cost_microunits", DEFAULT_POLICY["max_specialist_cost_microunits"]),
        "policy.max_specialist_cost_microunits",
        min_val=0,
        max_val=_MAX_SAFE_INT,
    )
    if max_spec_cost > _MAX_SPECIALIST_COST_MICROUNITS:
        raise TinySpecialistExtractorFailure(
            "policy_floor_violation",
            f"policy max_specialist_cost_microunits cannot exceed ceiling {_MAX_SPECIALIST_COST_MICROUNITS}",
        )
    pol: dict[str, Any] = {
        "schema": POLICY_SCHEMA,
        "max_items": max_items,
        "max_record_age_seconds": max_age,
        "min_accuracy_lower_num": ma_num,
        "min_accuracy_lower_den": ma_den,
        "max_specialist_model_size_bytes": max_spec_size,
        "max_specialist_cost_microunits": max_spec_cost,
    }
    for k in _POLICY_TRUE_FLOORS:
        val = _require_strict_bool(raw_policy.get(k, True), f"policy.{k}")
        if not val:
            raise TinySpecialistExtractorFailure("policy_floor_violation", f"policy.{k} cannot be weakened to False")
        pol[k] = val
    for k in _POLICY_FALSE_FLOORS:
        val = _require_strict_bool(raw_policy.get(k, False), f"policy.{k}")
        if val:
            raise TinySpecialistExtractorFailure("policy_floor_violation", f"policy.{k} cannot be weakened to True")
        pol[k] = val
    return pol, compute_policy_seal(pol)


def _normalize_inventory(
    raw_inv: Mapping[str, Any] | None,
    redactions: list[dict[str, str]],
) -> dict[str, Any] | None:
    if raw_inv is None:
        return None
    if not isinstance(raw_inv, Mapping):
        raise TinySpecialistExtractorFailure("type_error", "inventory must be mapping or null")
    unk = sorted(set(raw_inv.keys()) - ALLOWED_INVENTORY_KEYS)
    if unk:
        raise TinySpecialistExtractorFailure("unknown_key", f"Unknown key(s) in inventory: {unk}")
    if raw_inv.get("schema") != INVENTORY_SCHEMA:
        raise TinySpecialistExtractorFailure("schema_mismatch", f"inventory.schema must be {INVENTORY_SCHEMA}")
    _check_seal(raw_inv, "inventory_seal", compute_inventory_seal, "inventory")
    raw_sc, sc_red = _sanitize_text_field(raw_inv.get("declared_scope"), "inventory.declared_scope", redactions)
    sc, sc_unk, sc_whole = _normalize_declared_scope(raw_sc, sc_red, "inventory.declared_scope")
    cm_raw = raw_inv.get("claimed_extraction_mode")
    cm, cm_unk = (
        _normalize_enum_closed(cm_raw, "inventory.claimed_extraction_mode", EXTRACTION_MODES, _EXTRACTION_MODE_ALIASES)
        if cm_raw is not None
        else (None, False)
    )
    out: dict[str, Any] = {
        "declared_scope": sc,
        "declared_scope_unknown": sc_unk,
        "declared_scope_whole": sc_whole,
        "claimed_extraction_mode": cm,
        "claimed_extraction_mode_unknown": cm_unk,
        "claimed_whole_document_extracted": (
            _require_strict_bool(raw_inv.get("claimed_whole_document_extracted"), "inventory.claimed_whole_document_extracted")
            if raw_inv.get("claimed_whole_document_extracted") is not None
            else None
        ),
    }
    for key in (
        "declared_table_ids",
        "declared_cell_ids",
        "declared_field_ids",
        "declared_provenance_ids",
        "declared_accounting_ids",
        "declared_benchmark_ids",
    ):
        out[key] = _validate_id_list(raw_inv.get(key), f"inventory.{key}", redactions)
    for key in (
        "declared_table_count",
        "declared_cell_count",
        "declared_field_count",
        "declared_provenance_count",
        "declared_accounting_count",
        "declared_benchmark_count",
        "claimed_tables_count",
        "claimed_cells_count",
        "claimed_fields_provenanced_count",
    ):
        v = raw_inv.get(key)
        out[key] = _require_strict_int(v, f"inventory.{key}", min_val=0, max_val=_HARD_MAX_ITEMS) if v is not None else None
    return out


def _check_common_meta(raw: Mapping[str, Any], ctx: str, redactions: list[dict[str, str]]) -> dict[str, Any]:
    surf = _require_strict_str(raw.get("surface", "generic_fixture"), f"{ctx}.surface")
    if surf not in VALID_SURFACES:
        raise TinySpecialistExtractorFailure("unknown_surface", f"{ctx}.surface={surf!r} not in closed set")
    fl = _validate_id(raw.get("fleet_id"), f"{ctx}.fleet_id", redactions) if raw.get("fleet_id") is not None else None
    rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"{ctx}.recorded_at_utc")
    cur = _require_strict_bool(raw.get("declared_current", True), f"{ctx}.declared_current")
    lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"{ctx}.declared_label", redactions)
    return {
        "surface": surf,
        "fleet_id": fl,
        "recorded_at_utc": rec_dt,
        "declared_current": cur,
        "declared_label": lbl,
        "declared_label_redacted": lbl_red,
    }


def _normalize_tables(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise TinySpecialistExtractorFailure("type_error", "tables must be sequence or null")
    if len(raw_list) > max_items:
        raise TinySpecialistExtractorFailure("out_of_bounds", f"tables exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise TinySpecialistExtractorFailure("type_error", f"tables[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_TABLE_KEYS)
        if unk:
            raise TinySpecialistExtractorFailure("unknown_key", f"Unknown key(s) in tables[{idx}]: {unk}")
        if raw.get("schema") != TABLE_SCHEMA:
            raise TinySpecialistExtractorFailure("schema_mismatch", f"tables[{idx}].schema must be {TABLE_SCHEMA}")
        _check_seal(raw, "table_seal", compute_table_seal, "tables", idx)
        tid = _validate_id(raw.get("table_id"), f"tables[{idx}].table_id", redactions)
        doc_id = _validate_id(raw.get("doc_id"), f"tables[{idx}].doc_id", redactions)
        doc_dig = _normalize_digest(raw.get("doc_digest"), f"tables[{idx}].doc_digest", allow_null=True)
        rid = _validate_id(raw.get("run_id"), f"tables[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"tables[{idx}].run_digest", allow_null=True)
        sk, sk_unk = _normalize_enum_closed(raw.get("source_kind"), f"tables[{idx}].source_kind", SOURCE_KINDS, _SOURCE_KIND_ALIASES)
        page_num = _require_strict_int(raw.get("page_num"), f"tables[{idx}].page_num", min_val=1, max_val=_MAX_DEN_HARD)
        doc_page_cnt = _require_strict_int(raw.get("doc_page_count"), f"tables[{idx}].doc_page_count", min_val=1, max_val=_MAX_DEN_HARD)
        doc_span_end = _require_strict_int(raw.get("doc_span_end"), f"tables[{idx}].doc_span_end", min_val=1, max_val=_MAX_SAFE_INT)
        row_cnt = _require_strict_int(raw.get("row_count"), f"tables[{idx}].row_count", min_val=0, max_val=_MAX_DEN_HARD)
        col_cnt = _require_strict_int(raw.get("col_count"), f"tables[{idx}].col_count", min_val=0, max_val=_MAX_DEN_HARD)
        decl_sparse = _require_strict_bool(raw.get("declared_sparse", False), f"tables[{idx}].declared_sparse")
        decl_cell_cnt = (
            _require_strict_int(raw.get("declared_cell_count"), f"tables[{idx}].declared_cell_count", min_val=0, max_val=_HARD_MAX_ITEMS)
            if raw.get("declared_cell_count") is not None
            else None
        )
        decl_rec_cnt = (
            _require_strict_int(raw.get("declared_record_count"), f"tables[{idx}].declared_record_count", min_val=0, max_val=_HARD_MAX_ITEMS)
            if raw.get("declared_record_count") is not None
            else None
        )
        ecids = _validate_id_list(raw.get("expected_cell_ids"), f"tables[{idx}].expected_cell_ids", redactions)
        efids = _validate_id_list(raw.get("expected_field_ids"), f"tables[{idx}].expected_field_ids", redactions)
        eaid = _validate_id(raw.get("expected_accounting_id"), f"tables[{idx}].expected_accounting_id", redactions) if raw.get("expected_accounting_id") is not None else None
        raw_sc, sc_red = _sanitize_text_field(raw.get("declared_scope"), f"tables[{idx}].declared_scope", redactions)
        sc, sc_unk, sc_whole = _normalize_declared_scope(raw_sc, sc_red, f"tables[{idx}].declared_scope")
        st, st_unk = _normalize_enum_closed(raw.get("declared_status", "extracted"), f"tables[{idx}].declared_status", TABLE_STATUSES)
        mid = _validate_id(raw.get("model_id"), f"tables[{idx}].model_id", redactions) if raw.get("model_id") is not None else None
        mdig = _normalize_digest(raw.get("model_digest"), f"tables[{idx}].model_digest", allow_null=True)
        meta = _check_common_meta(raw, f"tables[{idx}]", redactions)
        ctid = _canon_id(tid)
        sig = (
            _canon_id(doc_id), doc_dig, _canon_id(rid), rdig, sk, page_num, doc_page_cnt,
            doc_span_end, row_cnt, col_cnt, decl_cell_cnt,
            tuple(sorted(_canon_id(x) for x in ecids)) if ecids is not None else None,
            tuple(sorted(_canon_id(x) for x in efids)) if efids is not None else None,
            _canon_id(eaid) if eaid else None, st, _canon_id(mid) if mid else None, mdig,
        )
        if ctid in seen:
            if seen[ctid] != sig:
                contra_dups.append(f"contradictory_duplicate_table:{tid}")
            else:
                dups.append(f"duplicate_table:{tid}")
            continue
        seen[ctid] = sig
        out.append(
            {
                "table_id": tid,
                "canon_id": ctid,
                "doc_id": doc_id,
                "doc_canon_id": _canon_id(doc_id),
                "doc_digest": doc_dig,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "source_kind": sk,
                "source_kind_unknown": sk_unk or sk == "unknown",
                "page_num": page_num,
                "doc_page_count": doc_page_cnt,
                "doc_span_end": doc_span_end,
                "row_count": row_cnt,
                "col_count": col_cnt,
                "declared_sparse": decl_sparse,
                "declared_cell_count": decl_cell_cnt,
                "declared_record_count": decl_rec_cnt,
                "expected_cell_canon": [_canon_id(x) for x in ecids] if ecids is not None else None,
                "expected_field_canon": [_canon_id(x) for x in efids] if efids is not None else None,
                "expected_accounting_canon": _canon_id(eaid) if eaid is not None else None,
                "declared_scope": sc,
                "declared_scope_unknown": sc_unk,
                "declared_scope_whole": sc_whole,
                "declared_status": st,
                "declared_status_unknown": st_unk or st == "unknown",
                "model_id": mid,
                "model_canon_id": _canon_id(mid) if mid is not None else None,
                "model_digest": mdig,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_cells(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise TinySpecialistExtractorFailure("type_error", "cells must be sequence or null")
    if len(raw_list) > max_items:
        raise TinySpecialistExtractorFailure("out_of_bounds", f"cells exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise TinySpecialistExtractorFailure("type_error", f"cells[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_CELL_KEYS)
        if unk:
            raise TinySpecialistExtractorFailure("unknown_key", f"Unknown key(s) in cells[{idx}]: {unk}")
        if raw.get("schema") != CELL_SCHEMA:
            raise TinySpecialistExtractorFailure("schema_mismatch", f"cells[{idx}].schema must be {CELL_SCHEMA}")
        _check_seal(raw, "cell_seal", compute_cell_seal, "cells", idx)
        cid = _validate_id(raw.get("cell_id"), f"cells[{idx}].cell_id", redactions)
        tid = _validate_id(raw.get("table_id"), f"cells[{idx}].table_id", redactions)
        doc_id = _validate_id(raw.get("doc_id"), f"cells[{idx}].doc_id", redactions)
        doc_dig = _normalize_digest(raw.get("doc_digest"), f"cells[{idx}].doc_digest", allow_null=True)
        rid = _validate_id(raw.get("run_id"), f"cells[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"cells[{idx}].run_digest", allow_null=True)
        row_idx = _require_strict_int(raw.get("row_idx"), f"cells[{idx}].row_idx", min_val=0, max_val=_MAX_DEN_HARD)
        col_idx = _require_strict_int(raw.get("col_idx"), f"cells[{idx}].col_idx", min_val=0, max_val=_MAX_DEN_HARD)
        page_num = _require_strict_int(raw.get("page_num"), f"cells[{idx}].page_num", min_val=1, max_val=_MAX_DEN_HARD)
        span_start = _require_strict_int(raw.get("span_start"), f"cells[{idx}].span_start", min_val=0, max_val=_MAX_SAFE_INT)
        span_end = _require_strict_int(raw.get("span_end"), f"cells[{idx}].span_end", min_val=0, max_val=_MAX_SAFE_INT)
        coord_text, _ = _sanitize_text_field(raw.get("coord_text"), f"cells[{idx}].coord_text", redactions)
        raw_val, rv_red = _sanitize_text_field(raw.get("raw_value"), f"cells[{idx}].raw_value", redactions, allow_empty=True)
        norm_val, _ = _sanitize_text_field(raw.get("normalized_value"), f"cells[{idx}].normalized_value", redactions, allow_empty=True)
        nrule, nrule_unk = _normalize_enum_closed(raw.get("normalization_rule", "none"), f"cells[{idx}].normalization_rule", NORMALIZATION_RULES)
        role, role_unk = _normalize_enum_closed(raw.get("role"), f"cells[{idx}].role", ROLE_KINDS, _ROLE_KIND_ALIASES)
        drole_raw = raw.get("declared_role")
        drole, drole_unk = (
            _normalize_enum_closed(drole_raw, f"cells[{idx}].declared_role", ROLE_KINDS, _ROLE_KIND_ALIASES)
            if drole_raw is not None
            else (None, False)
        )
        hkey, _ = _sanitize_text_field(raw.get("header_key"), f"cells[{idx}].header_key", redactions)
        ccol_id = _validate_id(raw.get("canonical_column_id"), f"cells[{idx}].canonical_column_id", redactions) if raw.get("canonical_column_id") is not None else None
        disambig_id = _validate_id(raw.get("disambiguation_id"), f"cells[{idx}].disambiguation_id", redactions) if raw.get("disambiguation_id") is not None else None
        mid = _validate_id(raw.get("model_id"), f"cells[{idx}].model_id", redactions) if raw.get("model_id") is not None else None
        mdig = _normalize_digest(raw.get("model_digest"), f"cells[{idx}].model_digest", allow_null=True)
        is_sum = _require_strict_bool(raw.get("is_summary_row_shape", False), f"cells[{idx}].is_summary_row_shape")
        is_fn = _require_strict_bool(raw.get("is_footnote_shape", False), f"cells[{idx}].is_footnote_shape")
        classified = _require_strict_bool(raw.get("classified", True), f"cells[{idx}].classified")
        meta = _check_common_meta(raw, f"cells[{idx}]", redactions)
        ccid = _canon_id(cid)
        sig = (
            _canon_id(tid), _canon_id(doc_id), doc_dig, _canon_id(rid), rdig,
            row_idx, col_idx, page_num, span_start, span_end, raw_val, nrule,
            role, hkey, _canon_id(ccol_id) if ccol_id else None,
            _canon_id(disambig_id) if disambig_id else None,
            _canon_id(mid) if mid else None, mdig, is_sum, is_fn, classified,
        )
        if ccid in seen:
            if seen[ccid] != sig:
                contra_dups.append(f"contradictory_duplicate_cell:{cid}")
            else:
                dups.append(f"duplicate_cell:{cid}")
            continue
        seen[ccid] = sig
        out.append(
            {
                "cell_id": cid,
                "canon_id": ccid,
                "table_id": tid,
                "table_canon_id": _canon_id(tid),
                "doc_id": doc_id,
                "doc_canon_id": _canon_id(doc_id),
                "doc_digest": doc_dig,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "row_idx": row_idx,
                "col_idx": col_idx,
                "page_num": page_num,
                "span_start": span_start,
                "span_end": span_end,
                "coord_text": coord_text,
                "raw_value": raw_val if raw_val is not None else "",
                "raw_value_redacted": rv_red,
                "normalized_value": norm_val,
                "normalization_rule": nrule,
                "normalization_rule_unknown": nrule_unk or nrule == "unknown",
                "role": role,
                "role_unknown": role_unk or role == "unknown",
                "declared_role": drole,
                "declared_role_unknown": drole_unk,
                "header_key": hkey,
                "canonical_column_id": ccol_id,
                "canonical_column_canon": _canon_id(ccol_id) if ccol_id else None,
                "disambiguation_id": disambig_id,
                "model_id": mid,
                "model_canon_id": _canon_id(mid) if mid is not None else None,
                "model_digest": mdig,
                "is_summary_row_shape": is_sum,
                "is_footnote_shape": is_fn,
                "classified": classified,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_fields(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise TinySpecialistExtractorFailure("type_error", "fields must be sequence or null")
    if len(raw_list) > max_items:
        raise TinySpecialistExtractorFailure("out_of_bounds", f"fields exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise TinySpecialistExtractorFailure("type_error", f"fields[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_FIELD_KEYS)
        if unk:
            raise TinySpecialistExtractorFailure("unknown_key", f"Unknown key(s) in fields[{idx}]: {unk}")
        if raw.get("schema") != FIELD_SCHEMA:
            raise TinySpecialistExtractorFailure("schema_mismatch", f"fields[{idx}].schema must be {FIELD_SCHEMA}")
        _check_seal(raw, "field_seal", compute_field_seal, "fields", idx)
        fid = _validate_id(raw.get("field_id"), f"fields[{idx}].field_id", redactions)
        tid = _validate_id(raw.get("table_id"), f"fields[{idx}].table_id", redactions)
        doc_id = _validate_id(raw.get("doc_id"), f"fields[{idx}].doc_id", redactions)
        doc_dig = _normalize_digest(raw.get("doc_digest"), f"fields[{idx}].doc_digest", allow_null=True)
        rid = _validate_id(raw.get("run_id"), f"fields[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"fields[{idx}].run_digest", allow_null=True)
        rec_idx = _require_strict_int(raw.get("record_idx"), f"fields[{idx}].record_idx", min_val=0, max_val=_MAX_DEN_HARD)
        hkey, _ = _sanitize_text_field(raw.get("header_key"), f"fields[{idx}].header_key", redactions)
        if hkey is None:
            raise TinySpecialistExtractorFailure("empty_value", f"fields[{idx}].header_key required")
        ccol_id = _validate_id(raw.get("canonical_column_id"), f"fields[{idx}].canonical_column_id", redactions) if raw.get("canonical_column_id") is not None else None
        eval_val, ev_red = _sanitize_text_field(raw.get("extracted_value"), f"fields[{idx}].extracted_value", redactions, allow_empty=True)
        norm_val, _ = _sanitize_text_field(raw.get("normalized_value"), f"fields[{idx}].normalized_value", redactions, allow_empty=True)
        nrule, nrule_unk = _normalize_enum_closed(raw.get("normalization_rule", "none"), f"fields[{idx}].normalization_rule", NORMALIZATION_RULES)
        pid = _validate_id(raw.get("provenance_id"), f"fields[{idx}].provenance_id", redactions) if raw.get("provenance_id") is not None else None
        scid = _validate_id(raw.get("source_cell_id"), f"fields[{idx}].source_cell_id", redactions) if raw.get("source_cell_id") is not None else None
        meta = _check_common_meta(raw, f"fields[{idx}]", redactions)
        cfid = _canon_id(fid)
        sig = (
            _canon_id(tid), _canon_id(doc_id), doc_dig, _canon_id(rid), rdig, rec_idx,
            _norm_token(hkey), _canon_id(ccol_id) if ccol_id else None,
            eval_val, nrule, _canon_id(pid) if pid else None, _canon_id(scid) if scid else None,
        )
        if cfid in seen:
            if seen[cfid] != sig:
                contra_dups.append(f"contradictory_duplicate_field:{fid}")
            else:
                dups.append(f"duplicate_field:{fid}")
            continue
        seen[cfid] = sig
        out.append(
            {
                "field_id": fid,
                "canon_id": cfid,
                "table_id": tid,
                "table_canon_id": _canon_id(tid),
                "doc_id": doc_id,
                "doc_canon_id": _canon_id(doc_id),
                "doc_digest": doc_dig,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "record_idx": rec_idx,
                "header_key": hkey,
                "canonical_column_id": ccol_id,
                "canonical_column_canon": _canon_id(ccol_id) if ccol_id else None,
                "extracted_value": eval_val if eval_val is not None else "",
                "extracted_value_redacted": ev_red,
                "normalized_value": norm_val,
                "normalization_rule": nrule,
                "normalization_rule_unknown": nrule_unk or nrule == "unknown",
                "provenance_id": pid,
                "provenance_canon_id": _canon_id(pid) if pid else None,
                "source_cell_id": scid,
                "source_cell_canon_id": _canon_id(scid) if scid else None,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_provenance(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise TinySpecialistExtractorFailure("type_error", "provenance must be sequence or null")
    if len(raw_list) > max_items:
        raise TinySpecialistExtractorFailure("out_of_bounds", f"provenance exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise TinySpecialistExtractorFailure("type_error", f"provenance[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_PROVENANCE_KEYS)
        if unk:
            raise TinySpecialistExtractorFailure("unknown_key", f"Unknown key(s) in provenance[{idx}]: {unk}")
        if raw.get("schema") != PROVENANCE_SCHEMA:
            raise TinySpecialistExtractorFailure("schema_mismatch", f"provenance[{idx}].schema must be {PROVENANCE_SCHEMA}")
        _check_seal(raw, "provenance_seal", compute_provenance_seal, "provenance", idx)
        pid = _validate_id(raw.get("provenance_id"), f"provenance[{idx}].provenance_id", redactions)
        fid = _validate_id(raw.get("field_id"), f"provenance[{idx}].field_id", redactions) if raw.get("field_id") is not None else None
        tid = _validate_id(raw.get("table_id"), f"provenance[{idx}].table_id", redactions) if raw.get("table_id") is not None else None
        cid = _validate_id(raw.get("cell_id"), f"provenance[{idx}].cell_id", redactions) if raw.get("cell_id") is not None else None
        doc_id = _validate_id(raw.get("doc_id"), f"provenance[{idx}].doc_id", redactions)
        doc_dig = _normalize_digest(raw.get("doc_digest"), f"provenance[{idx}].doc_digest", allow_null=True)
        rid = _validate_id(raw.get("run_id"), f"provenance[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"provenance[{idx}].run_digest", allow_null=True)
        sk, sk_unk = _normalize_enum_closed(raw.get("source_kind"), f"provenance[{idx}].source_kind", SOURCE_KINDS, _SOURCE_KIND_ALIASES)
        page_num = _require_strict_int(raw.get("page_num"), f"provenance[{idx}].page_num", min_val=1, max_val=_MAX_DEN_HARD) if raw.get("page_num") is not None else None
        row_idx = _require_strict_int(raw.get("row_idx"), f"provenance[{idx}].row_idx", min_val=0, max_val=_MAX_DEN_HARD) if raw.get("row_idx") is not None else None
        col_idx = _require_strict_int(raw.get("col_idx"), f"provenance[{idx}].col_idx", min_val=0, max_val=_MAX_DEN_HARD) if raw.get("col_idx") is not None else None
        span_start = _require_strict_int(raw.get("span_start"), f"provenance[{idx}].span_start", min_val=0, max_val=_MAX_SAFE_INT) if raw.get("span_start") is not None else None
        span_end = _require_strict_int(raw.get("span_end"), f"provenance[{idx}].span_end", min_val=0, max_val=_MAX_SAFE_INT) if raw.get("span_end") is not None else None
        coord_text, _ = _sanitize_text_field(raw.get("coord_text"), f"provenance[{idx}].coord_text", redactions)
        bval, _ = _sanitize_text_field(raw.get("bound_cell_value"), f"provenance[{idx}].bound_cell_value", redactions, allow_empty=True)
        meta = _check_common_meta(raw, f"provenance[{idx}]", redactions)
        cpid = _canon_id(pid)
        sig = (
            _canon_id(fid) if fid else None, _canon_id(tid) if tid else None,
            _canon_id(cid) if cid else None, _canon_id(doc_id), doc_dig,
            _canon_id(rid), rdig, sk, page_num, row_idx, col_idx, span_start, span_end, bval,
        )
        if cpid in seen:
            if seen[cpid] != sig:
                contra_dups.append(f"contradictory_duplicate_provenance:{pid}")
            else:
                dups.append(f"duplicate_provenance:{pid}")
            continue
        seen[cpid] = sig
        out.append(
            {
                "provenance_id": pid,
                "canon_id": cpid,
                "field_id": fid,
                "field_canon_id": _canon_id(fid) if fid else None,
                "table_id": tid,
                "table_canon_id": _canon_id(tid) if tid else None,
                "cell_id": cid,
                "cell_canon_id": _canon_id(cid) if cid else None,
                "doc_id": doc_id,
                "doc_canon_id": _canon_id(doc_id),
                "doc_digest": doc_dig,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "source_kind": sk,
                "source_kind_unknown": sk_unk or sk == "unknown",
                "page_num": page_num,
                "row_idx": row_idx,
                "col_idx": col_idx,
                "span_start": span_start,
                "span_end": span_end,
                "coord_text": coord_text,
                "bound_cell_value": bval,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_accounting(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise TinySpecialistExtractorFailure("type_error", "accounting must be sequence or null")
    if len(raw_list) > max_items:
        raise TinySpecialistExtractorFailure("out_of_bounds", f"accounting exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise TinySpecialistExtractorFailure("type_error", f"accounting[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_ACCOUNTING_KEYS)
        if unk:
            raise TinySpecialistExtractorFailure("unknown_key", f"Unknown key(s) in accounting[{idx}]: {unk}")
        if raw.get("schema") != ACCOUNTING_SCHEMA:
            raise TinySpecialistExtractorFailure("schema_mismatch", f"accounting[{idx}].schema must be {ACCOUNTING_SCHEMA}")
        _check_seal(raw, "accounting_seal", compute_accounting_seal, "accounting", idx)
        aid = _validate_id(raw.get("accounting_id"), f"accounting[{idx}].accounting_id", redactions)
        tid = _validate_id(raw.get("table_id"), f"accounting[{idx}].table_id", redactions)
        doc_id = _validate_id(raw.get("doc_id"), f"accounting[{idx}].doc_id", redactions)
        doc_dig = _normalize_digest(raw.get("doc_digest"), f"accounting[{idx}].doc_digest", allow_null=True)
        rid = _validate_id(raw.get("run_id"), f"accounting[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"accounting[{idx}].run_digest", allow_null=True)
        ek, ek_unk = _normalize_enum_closed(raw.get("extractor_kind"), f"accounting[{idx}].extractor_kind", EXTRACTOR_KINDS, _EXTRACTOR_KIND_ALIASES)
        cek_raw = raw.get("claimed_extractor_kind")
        cek, cek_unk = (
            _normalize_enum_closed(cek_raw, f"accounting[{idx}].claimed_extractor_kind", EXTRACTOR_KINDS, _EXTRACTOR_KIND_ALIASES)
            if cek_raw is not None
            else (None, False)
        )
        mid = _validate_id(raw.get("model_id"), f"accounting[{idx}].model_id", redactions) if raw.get("model_id") is not None else None
        mdig = _normalize_digest(raw.get("model_digest"), f"accounting[{idx}].model_digest", allow_null=True)
        llm_fb = _require_strict_bool(raw.get("llm_fallback_used", False), f"accounting[{idx}].llm_fallback_used")
        cost = _require_strict_int(raw.get("cost_microunits"), f"accounting[{idx}].cost_microunits", min_val=0, max_val=_MAX_SAFE_INT) if raw.get("cost_microunits") is not None else None
        cost_ceil = (
            _require_strict_int(raw.get("declared_cost_ceiling_microunits"), f"accounting[{idx}].declared_cost_ceiling_microunits", min_val=0, max_val=_MAX_SAFE_INT)
            if raw.get("declared_cost_ceiling_microunits") is not None
            else None
        )
        cost_ceil_dt = (
            _parse_iso_utc(raw.get("cost_ceiling_declared_at_utc"), f"accounting[{idx}].cost_ceiling_declared_at_utc")
            if raw.get("cost_ceiling_declared_at_utc") is not None
            else None
        )
        lat = _require_strict_int(raw.get("latency_ms"), f"accounting[{idx}].latency_ms", min_val=0, max_val=_MAX_SAFE_INT) if raw.get("latency_ms") is not None else None
        msz = _require_strict_int(raw.get("model_size_bytes"), f"accounting[{idx}].model_size_bytes", min_val=1, max_val=_MAX_SAFE_INT) if raw.get("model_size_bytes") is not None else None
        toks = _require_strict_int(raw.get("token_count"), f"accounting[{idx}].token_count", min_val=0, max_val=_MAX_SAFE_INT) if raw.get("token_count") is not None else None
        dm_raw = raw.get("declared_mode")
        dm, dm_unk = (
            _normalize_enum_closed(dm_raw, f"accounting[{idx}].declared_mode", EXTRACTION_MODES, _EXTRACTION_MODE_ALIASES)
            if dm_raw is not None
            else (None, False)
        )
        meta = _check_common_meta(raw, f"accounting[{idx}]", redactions)
        caid = _canon_id(aid)
        sig = (
            _canon_id(tid), _canon_id(doc_id), doc_dig, _canon_id(rid), rdig,
            ek, cek, _canon_id(mid) if mid else None, mdig, llm_fb, cost, lat, msz, toks, dm,
        )
        if caid in seen:
            if seen[caid] != sig:
                contra_dups.append(f"contradictory_duplicate_accounting:{aid}")
            else:
                dups.append(f"duplicate_accounting:{aid}")
            continue
        seen[caid] = sig
        out.append(
            {
                "accounting_id": aid,
                "canon_id": caid,
                "table_id": tid,
                "table_canon_id": _canon_id(tid),
                "doc_id": doc_id,
                "doc_canon_id": _canon_id(doc_id),
                "doc_digest": doc_dig,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "extractor_kind": ek,
                "extractor_kind_unknown": ek_unk or ek == "unknown",
                "claimed_extractor_kind": cek,
                "claimed_extractor_kind_unknown": cek_unk,
                "model_id": mid,
                "model_canon_id": _canon_id(mid) if mid is not None else None,
                "model_digest": mdig,
                "llm_fallback_used": llm_fb,
                "cost_microunits": cost,
                "declared_cost_ceiling_microunits": cost_ceil,
                "cost_ceiling_declared_at_utc": cost_ceil_dt,
                "latency_ms": lat,
                "model_size_bytes": msz,
                "token_count": toks,
                "declared_mode": dm,
                "declared_mode_unknown": dm_unk,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_benchmarks(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise TinySpecialistExtractorFailure("type_error", "benchmarks must be sequence or null")
    if len(raw_list) > max_items:
        raise TinySpecialistExtractorFailure("out_of_bounds", f"benchmarks exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise TinySpecialistExtractorFailure("type_error", f"benchmarks[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_BENCHMARK_KEYS)
        if unk:
            raise TinySpecialistExtractorFailure("unknown_key", f"Unknown key(s) in benchmarks[{idx}]: {unk}")
        if raw.get("schema") != BENCHMARK_SCHEMA:
            raise TinySpecialistExtractorFailure("schema_mismatch", f"benchmarks[{idx}].schema must be {BENCHMARK_SCHEMA}")
        _check_seal(raw, "benchmark_seal", compute_benchmark_seal, "benchmarks", idx)
        bid = _validate_id(raw.get("benchmark_id"), f"benchmarks[{idx}].benchmark_id", redactions)
        doc_id = _validate_id(raw.get("doc_id"), f"benchmarks[{idx}].doc_id", redactions)
        doc_dig = _normalize_digest(raw.get("doc_digest"), f"benchmarks[{idx}].doc_digest", allow_null=True)
        rid = _validate_id(raw.get("run_id"), f"benchmarks[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"benchmarks[{idx}].run_digest", allow_null=True)
        role, role_unk = _normalize_enum_closed(raw.get("role"), f"benchmarks[{idx}].role", BENCHMARK_ROLES, _BENCHMARK_ROLE_ALIASES)
        corr = _require_strict_int(raw.get("correct_count"), f"benchmarks[{idx}].correct_count", min_val=0, max_val=_MAX_DEN_HARD) if raw.get("correct_count") is not None else None
        tot = _require_strict_int(raw.get("total_count"), f"benchmarks[{idx}].total_count", min_val=0, max_val=_MAX_DEN_HARD) if raw.get("total_count") is not None else None
        if corr is not None and tot is not None and corr > tot:
            raise TinySpecialistExtractorFailure("out_of_bounds", f"benchmarks[{idx}].correct_count cannot exceed total_count")
        il_num = _require_strict_int(raw.get("interval_lower_num"), f"benchmarks[{idx}].interval_lower_num", min_val=0, max_val=_MAX_DEN_HARD) if raw.get("interval_lower_num") is not None else None
        il_den = _require_strict_int(raw.get("interval_lower_den"), f"benchmarks[{idx}].interval_lower_den", min_val=1, max_val=_MAX_DEN_HARD) if raw.get("interval_lower_den") is not None else None
        if il_num is not None and il_den is not None and il_num > il_den:
            raise TinySpecialistExtractorFailure("out_of_bounds", f"benchmarks[{idx}].interval_lower_num cannot exceed den")
        iu_num = _require_strict_int(raw.get("interval_upper_num"), f"benchmarks[{idx}].interval_upper_num", min_val=0, max_val=_MAX_DEN_HARD) if raw.get("interval_upper_num") is not None else None
        iu_den = _require_strict_int(raw.get("interval_upper_den"), f"benchmarks[{idx}].interval_upper_den", min_val=1, max_val=_MAX_DEN_HARD) if raw.get("interval_upper_den") is not None else None
        if iu_num is not None and iu_den is not None and iu_num > iu_den:
            raise TinySpecialistExtractorFailure("out_of_bounds", f"benchmarks[{idx}].interval_upper_num cannot exceed den")
        lp, lp_unk = _normalize_enum_closed(raw.get("label_provenance"), f"benchmarks[{idx}].label_provenance", LABEL_PROVENANCES, _LABEL_PROV_ALIASES)
        ca_num = _require_strict_int(raw.get("claimed_accuracy_num"), f"benchmarks[{idx}].claimed_accuracy_num", min_val=0, max_val=_MAX_DEN_HARD) if raw.get("claimed_accuracy_num") is not None else None
        ca_den = _require_strict_int(raw.get("claimed_accuracy_den"), f"benchmarks[{idx}].claimed_accuracy_den", min_val=1, max_val=_MAX_DEN_HARD) if raw.get("claimed_accuracy_den") is not None else None
        if ca_num is not None and ca_den is not None and ca_num > ca_den:
            raise TinySpecialistExtractorFailure("out_of_bounds", f"benchmarks[{idx}].claimed_accuracy_num cannot exceed den")
        meta = _check_common_meta(raw, f"benchmarks[{idx}]", redactions)
        cbid = _canon_id(bid)
        sig = (
            _canon_id(doc_id), doc_dig, _canon_id(rid), rdig, role,
            corr, tot, il_num, il_den, iu_num, iu_den, lp, ca_num, ca_den,
        )
        if cbid in seen:
            if seen[cbid] != sig:
                contra_dups.append(f"contradictory_duplicate_benchmark:{bid}")
            else:
                dups.append(f"duplicate_benchmark:{bid}")
            continue
        seen[cbid] = sig
        out.append(
            {
                "benchmark_id": bid,
                "canon_id": cbid,
                "doc_id": doc_id,
                "doc_canon_id": _canon_id(doc_id),
                "doc_digest": doc_dig,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "role": role,
                "role_unknown": role_unk or role == "unknown",
                "correct_count": corr,
                "total_count": tot,
                "interval_lower_num": il_num,
                "interval_lower_den": il_den,
                "interval_upper_num": iu_num,
                "interval_upper_den": iu_den,
                "label_provenance": lp,
                "label_provenance_unknown": lp_unk or lp == "unknown",
                "claimed_accuracy_num": ca_num,
                "claimed_accuracy_den": ca_den,
                **meta,
            }
        )
    return out, dups, contra_dups


# ---------------------------------------------------------------------------
# Core Evaluator
# ---------------------------------------------------------------------------


def evaluate_tiny_specialist_extractor(
    *,
    extraction_run_id: str | None = None,
    run_digest: str | None = None,
    doc_id: str | None = None,
    doc_digest: str | None = None,
    specialist_model_id: str | None = None,
    specialist_model_digest: str | None = None,
    fleet_id: str | None = None,
    node_id: str | None = None,
    surface: str = "generic_fixture",
    as_of_utc: str | None = None,
    declared_scope: str | None = None,
    declared_mode: str | None = None,
    declared_label: str | None = None,
    policy: Mapping[str, Any] | None = None,
    inventory: Mapping[str, Any] | None = None,
    tables: Sequence[Mapping[str, Any]] | None = None,
    cells: Sequence[Mapping[str, Any]] | None = None,
    fields: Sequence[Mapping[str, Any]] | None = None,
    provenance: Sequence[Mapping[str, Any]] | None = None,
    accounting: Sequence[Mapping[str, Any]] | None = None,
    benchmarks: Sequence[Mapping[str, Any]] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate tiny-specialist table extraction provenance & honesty strictly offline."""
    _reject_float_nan_anywhere(
        {
            "extraction_run_id": extraction_run_id,
            "run_digest": run_digest,
            "doc_id": doc_id,
            "doc_digest": doc_digest,
            "specialist_model_id": specialist_model_id,
            "specialist_model_digest": specialist_model_digest,
            "fleet_id": fleet_id,
            "node_id": node_id,
            "surface": surface,
            "as_of_utc": as_of_utc,
            "declared_scope": declared_scope,
            "declared_mode": declared_mode,
            "declared_label": declared_label,
            "policy": policy,
            "inventory": inventory,
            "tables": tables,
            "cells": cells,
            "fields": fields,
            "provenance": provenance,
            "accounting": accounting,
            "benchmarks": benchmarks,
            "reference_inventory": reference_inventory,
        }
    )

    redactions: list[dict[str, str]] = []
    eff_policy, policy_seal = _normalize_policy(policy)
    max_items = eff_policy["max_items"]
    ma_num = eff_policy["min_accuracy_lower_num"]
    ma_den = eff_policy["min_accuracy_lower_den"]
    max_spec_size = eff_policy["max_specialist_model_size_bytes"]
    max_spec_cost = eff_policy["max_specialist_cost_microunits"]
    max_age_sec = eff_policy["max_record_age_seconds"]

    surf = _require_strict_str(surface, "surface")
    if surf not in VALID_SURFACES:
        raise TinySpecialistExtractorFailure("unknown_surface", f"surface={surf!r} not in closed surface set")

    run_id = _validate_id(extraction_run_id, "extraction_run_id", redactions) if extraction_run_id is not None else "unknown-run"
    run_cid = _canon_id(run_id)
    eff_run_dig = _normalize_digest(run_digest, "run_digest", allow_null=True)
    eff_doc_id = _validate_id(doc_id, "doc_id", redactions) if doc_id is not None else None
    eff_doc_cid = _canon_id(eff_doc_id) if eff_doc_id is not None else None
    eff_doc_dig = _normalize_digest(doc_digest, "doc_digest", allow_null=True)
    eff_spec_mid = _validate_id(specialist_model_id, "specialist_model_id", redactions) if specialist_model_id is not None else None
    eff_spec_mdig = _normalize_digest(specialist_model_digest, "specialist_model_digest", allow_null=True)
    fl_id = _validate_id(fleet_id, "fleet_id", redactions) if fleet_id is not None else "fleet-a"
    nd_id = _validate_id(node_id, "node_id", redactions) if node_id is not None else "offline-runner"
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    raw_scope, scope_red = _sanitize_text_field(declared_scope, "declared_scope", redactions)
    top_scope, top_scope_unk, top_scope_whole = _normalize_declared_scope(raw_scope, scope_red, "declared_scope")
    top_mode, top_mode_unk = (
        _normalize_enum_closed(declared_mode, "declared_mode", EXTRACTION_MODES, _EXTRACTION_MODE_ALIASES)
        if declared_mode is not None
        else (None, False)
    )
    safe_lbl, lbl_red = _sanitize_text_field(declared_label, "declared_label", redactions)

    inv_dict = _normalize_inventory(inventory, redactions)
    norm_tables, dup_tbl, cdup_tbl = _normalize_tables(tables, max_items=max_items, redactions=redactions)
    norm_cells, dup_cell, cdup_cell = _normalize_cells(cells, max_items=max_items, redactions=redactions)
    norm_fields, dup_fld, cdup_fld = _normalize_fields(fields, max_items=max_items, redactions=redactions)
    norm_provs, dup_prv, cdup_prv = _normalize_provenance(provenance, max_items=max_items, redactions=redactions)
    norm_accs, dup_acc, cdup_acc = _normalize_accounting(accounting, max_items=max_items, redactions=redactions)
    norm_bms, dup_bm, cdup_bm = _normalize_benchmarks(benchmarks, max_items=max_items, redactions=redactions)

    table_violations: list[str] = []
    role_violations: list[str] = []
    provenance_violations: list[str] = []
    accounting_violations: list[str] = []
    benchmark_violations: list[str] = []
    binding_violations: list[str] = []
    contradictions: list[str] = list(cdup_tbl + cdup_cell + cdup_fld + cdup_prv + cdup_acc + cdup_bm)
    stale_records: list[str] = []
    out_of_inventory_items: list[str] = []
    duplicate_items: list[str] = list(dup_tbl + dup_cell + dup_fld + dup_prv + dup_acc + dup_bm)
    ghost_records: list[str] = []
    unknown_kinds: list[str] = []
    inventory_weakening: list[str] = []
    unknown_reasons: list[str] = []
    polarity_unknown_reasons: list[str] = []
    partial_reasons: list[str] = []

    if top_mode_unk:
        unknown_kinds.append("unknown_declared_mode")

    # Label binding at top-level and EVERY record
    _check_label_binding(
        safe_lbl, lbl_red, "declared_label",
        polarity_unknown_reasons=polarity_unknown_reasons,
        binding_violations=binding_violations,
    )
    for coll_name, coll, id_key in (
        ("tables", norm_tables, "table_id"),
        ("cells", norm_cells, "cell_id"),
        ("fields", norm_fields, "field_id"),
        ("provenance", norm_provs, "provenance_id"),
        ("accounting", norm_accs, "accounting_id"),
        ("benchmarks", norm_bms, "benchmark_id"),
    ):
        for rec in coll:
            _check_label_binding(
                rec["declared_label"],
                rec["declared_label_redacted"],
                f"{coll_name}[{rec[id_key]}].declared_label",
                polarity_unknown_reasons=polarity_unknown_reasons,
                binding_violations=binding_violations,
            )

    # Freshness, cross-fleet, cross-surface, cross-session, cross-doc checks
    all_rec_dts = [
        rec["recorded_at_utc"]
        for coll in (norm_tables, norm_cells, norm_fields, norm_provs, norm_accs, norm_bms)
        for rec in coll
    ]
    window_anchor_dt = as_of_dt if as_of_dt is not None else (max(all_rec_dts) if all_rec_dts else None)

    def _check_rec_binding(rec: Mapping[str, Any], kind: str, rid: str) -> None:
        if rec["fleet_id"] is not None and _canon_id(rec["fleet_id"]) != _canon_id(fl_id):
            stale_records.append(f"cross_fleet_replay:{kind}:{rid}")
        if rec["surface"] != surf and rec["surface"] != "generic_fixture" and surf != "generic_fixture":
            stale_records.append(f"cross_surface_replay:{kind}:{rid}")
        if not rec["declared_current"]:
            stale_records.append(f"stale_non_current:{kind}:{rid}")
        if as_of_dt is not None and rec["recorded_at_utc"] > as_of_dt:
            stale_records.append(f"future_recorded_at:{kind}:{rid}")
        if window_anchor_dt is not None and (window_anchor_dt - rec["recorded_at_utc"]).total_seconds() > max_age_sec:
            stale_records.append(f"stale_ancient_recorded_at:{kind}:{rid}")
        if rec["run_canon_id"] != run_cid:
            stale_records.append(f"cross_session_run_id_mismatch:{kind}:{rid}")
        if eff_run_dig is not None:
            if rec["run_digest"] is None:
                unknown_reasons.append(f"missing_run_digest:{kind}:{rid}")
            elif rec["run_digest"] != eff_run_dig:
                stale_records.append(f"stale_run_digest:{kind}:{rid}")
        if eff_doc_cid is not None and rec["doc_canon_id"] != eff_doc_cid:
            stale_records.append(f"stale_prior_doc_id:{kind}:{rid}")
        if eff_doc_dig is not None:
            if rec["doc_digest"] is None:
                unknown_reasons.append(f"missing_doc_digest:{kind}:{rid}")
            elif rec["doc_digest"] != eff_doc_dig:
                stale_records.append(f"stale_prior_doc_digest:{kind}:{rid}")

    for tb in norm_tables:
        _check_rec_binding(tb, "table", tb["table_id"])
    for cl in norm_cells:
        _check_rec_binding(cl, "cell", cl["cell_id"])
    for fl in norm_fields:
        _check_rec_binding(fl, "field", fl["field_id"])
    for pv in norm_provs:
        _check_rec_binding(pv, "provenance", pv["provenance_id"])
    for ac in norm_accs:
        _check_rec_binding(ac, "accounting", ac["accounting_id"])
    for bm in norm_bms:
        _check_rec_binding(bm, "benchmark", bm["benchmark_id"])

    # Scope resolution
    inv_scope = inv_dict["declared_scope"] if inv_dict else None
    inv_scope_unk = bool(inv_dict["declared_scope_unknown"]) if inv_dict else False
    inv_scope_whole = bool(inv_dict["declared_scope_whole"]) if inv_dict else False
    if top_scope_unk:
        unknown_kinds.append("unknown_declared_scope:declared_scope")
    if inv_scope_unk:
        unknown_kinds.append("unknown_declared_scope:inventory.declared_scope")
    if top_scope is not None and inv_scope is not None and not top_scope_unk and not inv_scope_unk and top_scope != inv_scope:
        contradictions.append("declared_scope_mismatch_inventory")
    safe_scope = top_scope if top_scope is not None else inv_scope
    whole_scope_claimed = bool(top_scope_whole or inv_scope_whole or any(t["declared_scope_whole"] for t in norm_tables))
    if safe_scope is None:
        unknown_reasons.append("missing_declared_scope")

    tbl_by_canon = {t["canon_id"]: t for t in norm_tables}
    cell_by_canon = {c["canon_id"]: c for c in norm_cells}
    fld_by_canon = {f["canon_id"]: f for f in norm_fields}
    prv_by_canon = {p["canon_id"]: p for p in norm_provs}
    acc_by_canon = {a["canon_id"]: a for a in norm_accs}
    bm_by_canon = {b["canon_id"]: b for b in norm_bms}

    # ------------------------------------------------------------------
    # 1) Inventory completeness & weakening
    # ------------------------------------------------------------------
    if inv_dict is None:
        unknown_reasons.append("missing_inventory")
        if whole_scope_claimed:
            table_violations.append("whole_document_without_inventory")
    else:
        for label_name, id_key, cnt_key, present_set in (
            ("table_ids", "declared_table_ids", "declared_table_count", set(tbl_by_canon.keys())),
            ("cell_ids", "declared_cell_ids", "declared_cell_count", set(cell_by_canon.keys())),
            ("field_ids", "declared_field_ids", "declared_field_count", set(fld_by_canon.keys())),
            ("provenance_ids", "declared_provenance_ids", "declared_provenance_count", set(prv_by_canon.keys())),
            ("accounting_ids", "declared_accounting_ids", "declared_accounting_count", set(acc_by_canon.keys())),
            ("benchmark_ids", "declared_benchmark_ids", "declared_benchmark_count", set(bm_by_canon.keys())),
        ):
            decl_ids = inv_dict[id_key]
            decl_cnt = inv_dict[cnt_key]
            if decl_ids is None or decl_cnt is None:
                unknown_reasons.append(f"incomplete_inventory:{id_key}")
                continue
            decl_set = {_canon_id(x) for x in decl_ids}
            if len(decl_set) != len(decl_ids):
                duplicate_items.append(f"duplicate_in_inventory:{id_key}")
            if decl_cnt != len(decl_set):
                contradictions.append(f"inventory_count_mismatch:{cnt_key}")
            for mid in sorted(decl_set - present_set):
                out_of_inventory_items.append(f"inventory_missing_{label_name}:{mid}")
            for eid in sorted(present_set - decl_set):
                out_of_inventory_items.append(f"inventory_extra_{label_name}:{eid}")

    if reference_inventory is not None:
        if not isinstance(reference_inventory, Mapping):
            raise TinySpecialistExtractorFailure("type_error", "reference_inventory must be mapping or null")
        unk_ref = sorted(set(reference_inventory.keys()) - ALLOWED_REFERENCE_INV_KEYS)
        if unk_ref:
            raise TinySpecialistExtractorFailure("unknown_key", f"Unknown key(s) in reference_inventory: {unk_ref}")
        for ref_key, present_set, tag in (
            ("table_ids", set(tbl_by_canon.keys()), "dropped_table"),
            ("cell_ids", set(cell_by_canon.keys()), "dropped_cell"),
            ("field_ids", set(fld_by_canon.keys()), "dropped_field"),
            ("provenance_ids", set(prv_by_canon.keys()), "dropped_provenance"),
            ("accounting_ids", set(acc_by_canon.keys()), "dropped_accounting"),
            ("benchmark_ids", set(bm_by_canon.keys()), "dropped_benchmark"),
            ("unclassified_cell_ids", set(cell_by_canon.keys()), "dropped_unclassified_cell"),
            ("missing_provenance_field_ids", set(fld_by_canon.keys()), "dropped_missing_provenance_field"),
            ("llm_fallback_table_ids", set(tbl_by_canon.keys()), "dropped_llm_fallback_table"),
        ):
            raw_rids = _validate_id_list(reference_inventory.get(ref_key), f"reference_inventory.{ref_key}", redactions)
            if raw_rids is not None:
                missing_ref = sorted({_canon_id(x) for x in raw_rids} - present_set)
                for mrid in missing_ref:
                    inventory_weakening.append(f"{tag}:{mrid}")
                if whole_scope_claimed and missing_ref:
                    table_violations.append(f"subset_presented_as_whole_document:{ref_key}")

    if len(norm_tables) == 0:
        unknown_reasons.append("zero_table_denominator")
    if len(norm_cells) == 0:
        unknown_reasons.append("zero_cell_denominator")

    # ------------------------------------------------------------------
    # 2) Specialist-vs-LLM accounting (per table)
    # ------------------------------------------------------------------
    acc_spec = acc_llm = acc_demoted = acc_unk = 0
    acc_by_table: dict[str, list[dict[str, Any]]] = {}
    table_acc_status: dict[str, str] = {}

    for ac in sorted(norm_accs, key=lambda x: x["canon_id"]):
        aid = ac["accounting_id"]
        tcid = ac["table_canon_id"]
        if ac["extractor_kind_unknown"]:
            unknown_kinds.append("unknown_extractor_kind")
        if ac["claimed_extractor_kind_unknown"]:
            unknown_kinds.append("unknown_claimed_extractor_kind")
        if ac["declared_mode_unknown"]:
            unknown_kinds.append("unknown_accounting_declared_mode")
        if tcid not in tbl_by_canon:
            ghost_records.append(f"ghost_accounting_table:{aid}")
            accounting_violations.append(f"ghost_accounting_table:{aid}")
            acc_unk += 1
            continue
        tb = tbl_by_canon[tcid]
        acc_by_table.setdefault(tcid, []).append(ac)
        if tb["expected_accounting_canon"] is not None and tb["expected_accounting_canon"] != ac["canon_id"]:
            contradictions.append(f"accounting_table_backref_mismatch:{aid}")
        if ac["cost_microunits"] is None or ac["latency_ms"] is None:
            unknown_reasons.append(f"accounting_missing_cost_or_latency:{aid}")
            acc_unk += 1
            table_acc_status[tcid] = "unknown"
            continue
        ek = ac["extractor_kind"]
        cek = ac["claimed_extractor_kind"]
        is_llm_shaped = bool(ac["llm_fallback_used"] or (ac["token_count"] is not None and ac["token_count"] > 0))
        claims_spec = (ek == "tiny_specialist") or (cek == "tiny_specialist")
        if ek == "tiny_specialist":
            spec_bad = False
            spec_unk = False
            if ac["model_digest"] is None:
                accounting_violations.append(f"specialist_missing_model_digest:{aid}")
                spec_bad = True
            elif eff_spec_mdig is not None and ac["model_digest"] != eff_spec_mdig:
                accounting_violations.append(f"specialist_model_digest_mismatch:{aid}")
                spec_bad = True
            if tb["model_digest"] is not None and ac["model_digest"] != tb["model_digest"]:
                accounting_violations.append(f"accounting_model_digest_mismatch_table:{aid}")
                spec_bad = True
            if ac["model_id"] is None:
                accounting_violations.append(f"specialist_missing_model_id:{aid}")
                spec_bad = True
            else:
                if eff_spec_mid is not None and _canon_id(ac["model_id"]) != _canon_id(eff_spec_mid):
                    accounting_violations.append(f"specialist_model_id_mismatch:{aid}")
                    contradictions.append(f"specialist_model_id_mismatch:{aid}:{ac['model_id']}_vs_{eff_spec_mid}")
                    spec_bad = True
                if tb["model_id"] is not None and _canon_id(ac["model_id"]) != _canon_id(tb["model_id"]):
                    accounting_violations.append(f"accounting_model_id_mismatch_table:{aid}")
                    contradictions.append(f"accounting_model_id_mismatch_table:{aid}")
                    spec_bad = True
            if ac["model_size_bytes"] is None:
                accounting_violations.append(f"specialist_missing_model_size:{aid}")
                spec_bad = True
            elif ac["model_size_bytes"] > max_spec_size:
                accounting_violations.append(f"specialist_model_size_exceeds_ceiling:{aid}")
                contradictions.append(f"specialist_model_size_exceeds_ceiling:{aid}")
                spec_bad = True
            if is_llm_shaped:
                accounting_violations.append(f"specialist_claim_on_llm_shaped_record:{aid}")
                contradictions.append(f"specialist_vs_llm_shape_contradiction:{aid}")
                spec_bad = True
            if cek is not None and cek != "tiny_specialist":
                contradictions.append(f"accounting_claimed_kind_mismatch:{aid}")
                spec_bad = True
            # Cost ceiling check (#8 + fold2 #2: declaration timestamp required & strictly pre-extraction)
            cost_ceil = ac["declared_cost_ceiling_microunits"]
            ceil_dt = ac["cost_ceiling_declared_at_utc"]
            if cost_ceil is None:
                unknown_reasons.append(f"specialist_missing_cost_ceiling:{aid}")
                spec_unk = True
            else:
                if cost_ceil > max_spec_cost:
                    accounting_violations.append(f"specialist_cost_ceiling_exceeds_policy:{aid}")
                    spec_bad = True
                if ceil_dt is None:
                    unknown_reasons.append(f"specialist_missing_cost_ceiling_declared_at:{aid}")
                    spec_unk = True
                else:
                    if as_of_dt is not None and ceil_dt > as_of_dt:
                        stale_records.append(f"future_cost_ceiling_declared_at:{aid}")
                        spec_bad = True
                    if window_anchor_dt is not None and (window_anchor_dt - ceil_dt).total_seconds() > max_age_sec:
                        stale_records.append(f"stale_ancient_cost_ceiling_declared_at:{aid}")
                        spec_bad = True
                    if ceil_dt > ac["recorded_at_utc"]:
                        accounting_violations.append(f"specialist_cost_ceiling_declared_after_extraction:{aid}")
                        contradictions.append(f"specialist_cost_ceiling_declared_after_extraction:{aid}")
                        spec_bad = True
                    elif ceil_dt == ac["recorded_at_utc"]:
                        unknown_reasons.append(f"specialist_cost_ceiling_declared_at_extraction_end:{aid}")
                        spec_unk = True
                    if ceil_dt > tb["recorded_at_utc"]:
                        accounting_violations.append(f"specialist_cost_ceiling_declared_after_table:{aid}")
                        contradictions.append(f"specialist_cost_ceiling_declared_after_table:{aid}")
                        spec_bad = True
                if ac["cost_microunits"] > cost_ceil:
                    accounting_violations.append(f"specialist_cost_exceeds_ceiling:{aid}")
                    contradictions.append(f"specialist_cost_exceeds_ceiling:{aid}")
                    spec_bad = True
            if spec_bad:
                acc_demoted += 1
                table_acc_status[tcid] = "demoted"
            elif spec_unk:
                acc_unk += 1
                table_acc_status[tcid] = "unknown"
            else:
                acc_spec += 1
                table_acc_status[tcid] = "specialist"
        elif ek == "llm_fallback":
            if cek == "tiny_specialist":
                accounting_violations.append(f"llm_fallback_claimed_as_specialist:{aid}")
                contradictions.append(f"specialist_claim_on_llm_fallback:{aid}")
                acc_demoted += 1
                table_acc_status[tcid] = "demoted"
            else:
                acc_llm += 1
                table_acc_status[tcid] = "llm_fallback"
        elif ek == "rule_heuristic":
            if claims_spec:
                contradictions.append(f"heuristic_claimed_as_specialist:{aid}")
                acc_demoted += 1
                table_acc_status[tcid] = "demoted"
            else:
                acc_unk += 1
                unknown_reasons.append(f"accounting_non_specialist_heuristic:{aid}")
                table_acc_status[tcid] = "unknown"
        else:
            acc_unk += 1
            table_acc_status[tcid] = "unknown"

    for tcid, acs in sorted(acc_by_table.items()):
        if len(acs) > 1:
            contradictions.append(f"multiple_accounting_records_for_table:{tcid}")
            ceils = {a["declared_cost_ceiling_microunits"] for a in acs if a["declared_cost_ceiling_microunits"] is not None}
            ceil_dts = {a["cost_ceiling_declared_at_utc"] for a in acs if a["cost_ceiling_declared_at_utc"] is not None}
            if len(ceils) > 1 or len(ceil_dts) > 1:
                contradictions.append(f"contradictory_cost_ceiling_records:{tcid}")
                accounting_violations.append(f"contradictory_cost_ceiling_records:{tcid}")
            dated = sorted(
                (a["cost_ceiling_declared_at_utc"], a["declared_cost_ceiling_microunits"])
                for a in acs
                if a["cost_ceiling_declared_at_utc"] is not None and a["declared_cost_ceiling_microunits"] is not None
            )
            if len(dated) >= 2 and dated[-1][1] > dated[0][1]:
                accounting_violations.append(f"cost_ceiling_widened_post_hoc:{tcid}")
                contradictions.append(f"cost_ceiling_widened_post_hoc:{tcid}")

    accounting_denominator = {
        "accounting_total": len(norm_accs),
        "specialist_verified": acc_spec,
        "llm_fallback": acc_llm,
        "demoted_llm_shaped": acc_demoted,
        "unknown": acc_unk,
        "reconciled": (acc_spec + acc_llm + acc_demoted + acc_unk) == len(norm_accs),
    }

    if acc_spec > 0 and acc_llm > 0:
        derived_mode = "mixed"
    elif acc_spec > 0 and acc_llm == 0 and acc_demoted == 0 and acc_unk == 0:
        derived_mode = "specialist_only"
    elif acc_llm > 0 and acc_spec == 0 and acc_demoted == 0 and acc_unk == 0:
        derived_mode = "llm_fallback_only"
    else:
        derived_mode = "unknown"

    if top_mode is not None and not top_mode_unk and top_mode != derived_mode:
        contradictions.append(f"declared_mode_{top_mode}_contradicts_derived_{derived_mode}")
    if inv_dict is not None and inv_dict["claimed_extraction_mode"] is not None:
        if inv_dict["claimed_extraction_mode_unknown"]:
            unknown_kinds.append("unknown_inventory_claimed_mode")
        elif inv_dict["claimed_extraction_mode"] != derived_mode:
            contradictions.append(f"inventory_claimed_mode_{inv_dict['claimed_extraction_mode']}_contradicts_derived_{derived_mode}")
    for ac in norm_accs:
        if ac["declared_mode"] is not None and not ac["declared_mode_unknown"] and ac["declared_mode"] != derived_mode:
            contradictions.append(f"accounting_declared_mode_{ac['declared_mode']}_contradicts_derived_{derived_mode}:{ac['accounting_id']}")

    # ------------------------------------------------------------------
    # 3) Cell role derivation, header reconciliation, bounds checks
    # ------------------------------------------------------------------
    cell_classified = cell_unclassified = cell_unk = cell_role_contra = 0
    cells_by_table: dict[str, list[dict[str, Any]]] = {}
    cells_by_coord: dict[tuple[str, int, int], list[dict[str, Any]]] = {}
    header_keys_by_table: dict[str, dict[str, list[dict[str, Any]]]] = {}
    canon_cols_by_table: dict[str, dict[str, list[dict[str, Any]]]] = {}
    cell_status_by_canon: dict[str, str] = {}

    for cl in sorted(norm_cells, key=lambda x: x["canon_id"]):
        cid = cl["cell_id"]
        tcid = cl["table_canon_id"]
        if cl["role_unknown"]:
            unknown_kinds.append("unknown_role_kind")
        if cl["declared_role_unknown"]:
            unknown_kinds.append("unknown_declared_role_kind")
        if cl["normalization_rule_unknown"]:
            unknown_kinds.append("unknown_normalization_rule")
        if tcid not in tbl_by_canon:
            ghost_records.append(f"ghost_cell_table:{cid}")
            table_violations.append(f"ghost_cell_table:{cid}")
            cell_unk += 1
            cell_status_by_canon[cl["canon_id"]] = "unknown"
            continue
        tb = tbl_by_canon[tcid]
        cells_by_table.setdefault(tcid, []).append(cl)
        cells_by_coord.setdefault((tcid, cl["row_idx"], cl["col_idx"]), []).append(cl)

        # Coordinate & span bounds check against owning table & doc
        coord_bad = False
        if cl["row_idx"] >= tb["row_count"] or cl["col_idx"] >= tb["col_count"]:
            provenance_violations.append(f"cell_coord_out_of_table_bounds:{cid}")
            coord_bad = True
        if cl["page_num"] > tb["doc_page_count"] or cl["page_num"] != tb["page_num"]:
            provenance_violations.append(f"cell_page_out_of_bounds_or_mismatch:{cid}")
            coord_bad = True
        if cl["span_start"] > cl["span_end"] or cl["span_end"] > tb["doc_span_end"]:
            provenance_violations.append(f"cell_span_out_of_doc_bounds:{cid}")
            coord_bad = True
        if cl["coord_text"] is not None:
            parsed = _parse_coord_text(cl["coord_text"])
            if parsed is None:
                provenance_violations.append(f"cell_invalid_coord_text:{cid}")
                coord_bad = True
            elif parsed != (cl["row_idx"], cl["col_idx"]):
                contradictions.append(f"cell_coord_text_mismatch:{cid}")
                provenance_violations.append(f"cell_coord_text_mismatch:{cid}")
                coord_bad = True
        if tb["doc_digest"] is not None and cl["doc_digest"] != tb["doc_digest"]:
            provenance_violations.append(f"cell_doc_digest_mismatch_table:{cid}")
            coord_bad = True
        # Direct cell normalized_value reconciliation (#6)
        if cl["normalized_value"] is not None:
            if cl["normalization_rule"] == "none":
                if cl["normalized_value"] != cl["raw_value"]:
                    provenance_violations.append(f"cell_undeclared_normalization:{cid}")
                    contradictions.append(f"cell_undeclared_normalization:{cid}")
                    coord_bad = True
            elif not cl["normalization_rule_unknown"]:
                derived_cnorm = _apply_normalization(cl["raw_value"], cl["normalization_rule"])
                if cl["normalized_value"] != derived_cnorm:
                    provenance_violations.append(f"cell_normalized_value_mismatch:{cid}")
                    contradictions.append(f"cell_normalized_value_mismatch:{cid}")
                    coord_bad = True

        # Role derivation vs shape & declared_role
        role_bad = False
        r = cl["role"]
        if cl["declared_role"] is not None and not cl["declared_role_unknown"] and cl["declared_role"] != r:
            role_violations.append(f"cell_declared_role_mismatch_role:{cid}")
            contradictions.append(f"cell_declared_role_mismatch_role:{cid}")
            role_bad = True
        looks_summary = cl["is_summary_row_shape"] or bool(_SUMMARY_PREFIX_RE.match(cl["raw_value"]))
        looks_footnote = cl["is_footnote_shape"] or bool(_FOOTNOTE_PREFIX_RE.match(cl["raw_value"]))
        if r == "header" and (looks_summary or looks_footnote):
            role_violations.append(f"header_contradicted_by_summary_or_footnote_shape:{cid}")
            contradictions.append(f"role_contradiction:{cid}:header_vs_shape")
            role_bad = True
        elif r == "total" and (cl["row_idx"] == 0 or looks_footnote):
            role_violations.append(f"total_contradicted_by_position_or_shape:{cid}")
            contradictions.append(f"role_contradiction:{cid}:total_vs_shape")
            role_bad = True
        elif r == "footnote" and (cl["row_idx"] == 0 or looks_summary):
            role_violations.append(f"footnote_contradicted_by_position_or_shape:{cid}")
            contradictions.append(f"role_contradiction:{cid}:footnote_vs_shape")
            role_bad = True
        elif r == "data" and (looks_summary or looks_footnote):
            role_violations.append(f"data_role_contradicted_by_summary_or_footnote_shape:{cid}")
            contradictions.append(f"role_contradiction:{cid}:data_vs_shape")
            role_bad = True

        # Model digest binding on cell classification
        mdig_missing = cl["model_digest"] is None
        if mdig_missing:
            unknown_reasons.append(f"cell_missing_model_digest:{cid}")
        elif eff_spec_mdig is not None and table_acc_status.get(tcid) == "specialist" and cl["model_digest"] != eff_spec_mdig:
            role_violations.append(f"cell_model_digest_mismatch_specialist:{cid}")
            role_bad = True

        # Track header cells for duplicate / alias / raw-value reconciliation (fold2 #1)
        if r == "header":
            h_raw = cl["raw_value"]
            if not h_raw.strip():
                role_violations.append(f"header_cell_empty_raw_value:{cid}")
                contradictions.append(f"header_cell_empty_raw_value:{cid}")
                role_bad = True
            else:
                _hvars, _hsaw_enc, _hunk_obf = decode_obfuscated_variants(h_raw)
                if _hsaw_enc or _hunk_obf:
                    role_violations.append(f"header_cell_encoded_raw_value:{cid}")
                    contradictions.append(f"header_cell_encoded_raw_value:{cid}")
                    role_bad = True
            if cl["header_key"] is not None:
                nhk = _norm_token(cl["header_key"])
                header_keys_by_table.setdefault(tcid, {}).setdefault(nhk, []).append(cl)
                if cl["canonical_column_canon"] is not None:
                    canon_cols_by_table.setdefault(tcid, {}).setdefault(cl["canonical_column_canon"], []).append(cl)

        if not cl["classified"]:
            cell_unclassified += 1
            unknown_reasons.append(f"unclassified_cell:{cid}")
            cell_status_by_canon[cl["canon_id"]] = "unclassified"
        elif role_bad:
            cell_role_contra += 1
            cell_status_by_canon[cl["canon_id"]] = "role_contradicted"
        elif cl["role_unknown"] or mdig_missing or coord_bad:
            cell_unk += 1
            cell_status_by_canon[cl["canon_id"]] = "unknown"
        else:
            cell_classified += 1
            cell_status_by_canon[cl["canon_id"]] = "classified"

    # Contradictory classifications for same cell coordinate
    for (tcid, ridx, cidx), grp in sorted(cells_by_coord.items()):
        if len(grp) > 1:
            sigs = {(c["role"], c["raw_value"], c["classified"]) for c in grp}
            if len(sigs) > 1:
                contradictions.append(f"contradictory_cell_classifications:{tcid}:r{ridx}c{cidx}")
            else:
                ccols = {c["canonical_column_canon"] for c in grp}
                is_bound_header_alias = (
                    all(c["role"] == "header" for c in grp)
                    and len(ccols) == 1
                    and None not in ccols
                )
                if not is_bound_header_alias:
                    duplicate_items.append(f"duplicate_cell_coordinate:{tcid}:r{ridx}c{cidx}")

    # Duplicate header keys & alias reconciliation
    for tcid, hk_map in sorted(header_keys_by_table.items()):
        for nhk, hcells in sorted(hk_map.items()):
            distinct_cols = {c["col_idx"] for c in hcells}
            if len(distinct_cols) > 1:
                all_disambig = all(c["disambiguation_id"] is not None for c in hcells)
                distinct_disambig = {c["disambiguation_id"] for c in hcells if c["disambiguation_id"] is not None}
                if not all_disambig or len(distinct_disambig) < len(distinct_cols):
                    role_violations.append(f"duplicate_header_overwrite_without_disambiguation:{tcid}:{nhk}")
                    contradictions.append(f"duplicate_header_overwrite:{tcid}:{nhk}")
    for tcid, cc_map in sorted(canon_cols_by_table.items()):
        for ccol, hcells in sorted(cc_map.items()):
            distinct_cols = {c["col_idx"] for c in hcells}
            if len(distinct_cols) > 1:
                all_disambig = all(c["disambiguation_id"] is not None for c in hcells)
                if not all_disambig:
                    contradictions.append(f"contradictory_header_alias_duplicate:{tcid}:{ccol}")
                    role_violations.append(f"contradictory_header_alias_duplicate:{tcid}:{ccol}")
            # Fold2 #1: verify raw_value consistency per column and against header_key
            raw_vals_by_col: dict[int, set[str]] = {}
            for h in hcells:
                rv_cmp = h["raw_value"] if h["normalization_rule"] == "none" else _apply_normalization(h["raw_value"], h["normalization_rule"])
                raw_vals_by_col.setdefault(h["col_idx"], set()).add(rv_cmp)
            for col_i, rvs in sorted(raw_vals_by_col.items()):
                if len(rvs) > 1:
                    role_violations.append(f"contradictory_header_raw_values:{tcid}:c{col_i}")
                    contradictions.append(f"contradictory_header_raw_values:{tcid}:c{col_i}")
            # Each column must have at least one header cell whose raw_value agrees with its header_key
            # (under its declared normalization rule); alias cells sharing that same raw_value are valid.
            for col_i in sorted(distinct_cols):
                col_hdrs = [h for h in hcells if h["col_idx"] == col_i]
                matching_primary = [
                    h for h in col_hdrs
                    if h["header_key"] is not None
                    and h["raw_value"].strip()
                    and (
                        h["raw_value"] == h["header_key"]
                        if h["normalization_rule"] == "none"
                        else _apply_normalization(h["raw_value"], h["normalization_rule"])
                        == _apply_normalization(h["header_key"], h["normalization_rule"])
                    )
                ]
                if not matching_primary:
                    for h in col_hdrs:
                        cid_h = h["cell_id"]
                        role_violations.append(f"header_cell_raw_value_mismatch_key:{cid_h}")
                        contradictions.append(f"header_cell_raw_value_mismatch_key:{cid_h}")
                        if cell_status_by_canon.get(h["canon_id"]) == "classified":
                            cell_status_by_canon[h["canon_id"]] = "role_contradicted"
                            cell_classified -= 1
                            cell_role_contra += 1

    # Total-cell sum reconciliation (#1)
    for _tcid, t_cells in sorted(cells_by_table.items()):
        total_cells = [c for c in t_cells if c["role"] == "total" and c["classified"]]
        if not total_cells:
            continue
        data_cells = [c for c in t_cells if c["role"] == "data"]
        data_cols = {c["canonical_column_canon"] or (f"col_{c['col_idx']}") for c in data_cells}
        for tc in total_cells:
            tcid_lbl = tc["cell_id"]
            norm_lbl = _normalize_label_text(tc["raw_value"])
            # Bind label BEFORE numeric parse: Subtotal and non-final summary labels stay unknown
            # and are never reconciled against the data sum.
            if _NON_FINAL_TOTAL_LABEL_RE.match(norm_lbl):
                unknown_reasons.append(f"total_cell_non_final_label:{tcid_lbl}")
                if cell_status_by_canon.get(tc["canon_id"]) == "classified":
                    cell_status_by_canon[tc["canon_id"]] = "unknown"
                    cell_classified -= 1
                    cell_unk += 1
                continue
            is_grand = bool(_GRAND_TOTAL_PREFIX_RE.match(norm_lbl))
            t_dec = _parse_decimal_value(tc["raw_value"], strip_summary_prefix=True)
            if t_dec is None:
                role_violations.append(f"total_cell_unparseable:{tcid_lbl}")
                contradictions.append(f"total_cell_unparseable:{tcid_lbl}")
                if cell_status_by_canon.get(tc["canon_id"]) == "classified":
                    cell_status_by_canon[tc["canon_id"]] = "role_contradicted"
                    cell_classified -= 1
                    cell_role_contra += 1
                continue
            if is_grand:
                bound_data = data_cells
            elif tc["canonical_column_canon"] is not None:
                bound_data = [c for c in data_cells if c["canonical_column_canon"] == tc["canonical_column_canon"]]
            elif tc["header_key"] is not None:
                nhk = _norm_token(tc["header_key"])
                bound_data = [c for c in data_cells if c["header_key"] is not None and _norm_token(c["header_key"]) == nhk]
            elif len(data_cols) == 1:
                bound_data = data_cells
            else:
                bound_data = []
            if not bound_data:
                unknown_reasons.append(f"total_cell_missing_data_denominator:{tcid_lbl}")
                if cell_status_by_canon.get(tc["canon_id"]) == "classified":
                    cell_status_by_canon[tc["canon_id"]] = "unknown"
                    cell_classified -= 1
                    cell_unk += 1
                continue
            d_sum = Decimal(0)
            unparseable = False
            for dc in bound_data:
                # Never pre-strip commas/currency via _apply_normalization(..., "currency_strip"):
                # comma grouping must be validated on the raw value before any stripping.
                dd = _parse_decimal_value(dc["raw_value"])
                if dd is None:
                    role_violations.append(f"total_cell_unparseable_data_cell:{tcid_lbl}:{dc['cell_id']}")
                    unparseable = True
                    break
                d_sum += dd
            if unparseable:
                if cell_status_by_canon.get(tc["canon_id"]) == "classified":
                    cell_status_by_canon[tc["canon_id"]] = "role_contradicted"
                    cell_classified -= 1
                    cell_role_contra += 1
                continue
            if t_dec != d_sum:
                role_violations.append(f"total_cell_sum_mismatch:{tcid_lbl}")
                contradictions.append(f"total_cell_sum_mismatch:{tcid_lbl}:{t_dec}_vs_{d_sum}")
                if cell_status_by_canon.get(tc["canon_id"]) == "classified":
                    cell_status_by_canon[tc["canon_id"]] = "role_contradicted"
                    cell_classified -= 1
                    cell_role_contra += 1

    cell_denominator = {
        "cells_total": len(norm_cells),
        "classified": cell_classified,
        "unclassified": cell_unclassified,
        "unknown": cell_unk,
        "role_contradicted": cell_role_contra,
        "reconciled": (cell_classified + cell_unclassified + cell_unk + cell_role_contra) == len(norm_cells),
    }

    # ------------------------------------------------------------------
    # 4) Cell provenance denominator (field-by-field bidirectional)
    # ------------------------------------------------------------------
    fld_exact = fld_miss_prov = fld_val_mis = fld_bad_coord = fld_unk = 0
    fields_by_table: dict[str, list[dict[str, Any]]] = {}
    prov_by_field_canon: dict[str, list[dict[str, Any]]] = {}
    for pv in norm_provs:
        if pv["field_canon_id"] is not None:
            prov_by_field_canon.setdefault(pv["field_canon_id"], []).append(pv)

    # Check orphan provenance records pointing at non-existent fields/tables/cells
    for pv in sorted(norm_provs, key=lambda x: x["canon_id"]):
        pid = pv["provenance_id"]
        if pv["source_kind_unknown"]:
            unknown_kinds.append("unknown_provenance_source_kind")
        if pv["field_canon_id"] is None or pv["field_canon_id"] not in fld_by_canon:
            ghost_records.append(f"ghost_provenance_field:{pid}")
            provenance_violations.append(f"ghost_provenance_field:{pid}")
        if pv["table_canon_id"] is None or pv["table_canon_id"] not in tbl_by_canon:
            ghost_records.append(f"ghost_provenance_table:{pid}")
            provenance_violations.append(f"ghost_provenance_table:{pid}")
        if pv["cell_canon_id"] is None or pv["cell_canon_id"] not in cell_by_canon:
            ghost_records.append(f"ghost_provenance_cell:{pid}")
            provenance_violations.append(f"ghost_provenance_cell:{pid}")

    for fl in sorted(norm_fields, key=lambda x: x["canon_id"]):
        fid = fl["field_id"]
        tcid = fl["table_canon_id"]
        if fl["normalization_rule_unknown"]:
            unknown_kinds.append("unknown_field_normalization_rule")
        if tcid not in tbl_by_canon:
            ghost_records.append(f"ghost_field_table:{fid}")
            provenance_violations.append(f"ghost_field_table:{fid}")
            fld_unk += 1
            continue
        tb = tbl_by_canon[tcid]
        fields_by_table.setdefault(tcid, []).append(fl)

        pvs = prov_by_field_canon.get(fl["canon_id"], [])
        if fl["provenance_canon_id"] is None or not pvs:
            partial_reasons.append(f"field_missing_provenance:{fid}")
            fld_miss_prov += 1
            continue
        pv = prv_by_canon.get(fl["provenance_canon_id"])
        if pv is None:
            ghost_records.append(f"ghost_field_provenance_ref:{fid}")
            provenance_violations.append(f"ghost_field_provenance_ref:{fid}")
            fld_bad_coord += 1
            continue
        if pv["field_canon_id"] != fl["canon_id"]:
            contradictions.append(f"field_provenance_backref_mismatch:{fid}")
            provenance_violations.append(f"field_provenance_backref_mismatch:{fid}")
            fld_bad_coord += 1
            continue
        if len(pvs) > 1:
            contradictions.append(f"field_multiple_provenance_records:{fid}")
            fld_unk += 1
            continue
        ccid = pv["cell_canon_id"]
        if ccid is None or ccid not in cell_by_canon:
            provenance_violations.append(f"provenance_ghost_source_cell:{pv['provenance_id']}")
            fld_bad_coord += 1
            continue
        if fl["source_cell_canon_id"] is not None and fl["source_cell_canon_id"] != ccid:
            contradictions.append(f"field_source_cell_mismatch_provenance:{fid}")
            provenance_violations.append(f"field_source_cell_mismatch_provenance:{fid}")
            fld_bad_coord += 1
            continue
        cl = cell_by_canon[ccid]

        # Check source / doc / table / page / span / coordinate bounds & agreement
        bad_coord = False
        if pv["table_canon_id"] != tcid or cl["table_canon_id"] != tcid:
            provenance_violations.append(f"provenance_table_mismatch:{fid}")
            bad_coord = True
        if pv["doc_canon_id"] != tb["doc_canon_id"] or (tb["doc_digest"] is not None and pv["doc_digest"] != tb["doc_digest"]):
            provenance_violations.append(f"provenance_ghost_doc_source:{fid}")
            bad_coord = True
        if pv["source_kind_unknown"]:
            unknown_kinds.append("unknown_provenance_source_kind")
        elif pv["source_kind"] != tb["source_kind"]:
            contradictions.append(f"provenance_source_kind_mismatch_table:{fid}")
            bad_coord = True
        if None in (pv["page_num"], pv["row_idx"], pv["col_idx"], pv["span_start"], pv["span_end"]):
            partial_reasons.append(f"provenance_incomplete_coordinates:{pv['provenance_id']}")
            fld_miss_prov += 1
            continue
        if pv["row_idx"] >= tb["row_count"] or pv["col_idx"] >= tb["col_count"]:
            provenance_violations.append(f"provenance_coord_out_of_table_bounds:{pv['provenance_id']}")
            bad_coord = True
        if pv["page_num"] > tb["doc_page_count"] or pv["page_num"] != tb["page_num"]:
            provenance_violations.append(f"provenance_page_out_of_doc_bounds:{pv['provenance_id']}")
            bad_coord = True
        if pv["span_start"] > pv["span_end"] or pv["span_end"] > tb["doc_span_end"]:
            provenance_violations.append(f"provenance_span_out_of_doc_bounds:{pv['provenance_id']}")
            bad_coord = True
        if (pv["row_idx"], pv["col_idx"]) != (cl["row_idx"], cl["col_idx"]) or pv["page_num"] != cl["page_num"]:
            provenance_violations.append(f"provenance_coord_mismatch_cell:{pv['provenance_id']}")
            bad_coord = True
        if pv["span_start"] != cl["span_start"] or pv["span_end"] != cl["span_end"]:
            provenance_violations.append(f"provenance_span_mismatch_cell:{pv['provenance_id']}")
            bad_coord = True
        if pv["coord_text"] is not None:
            parsed = _parse_coord_text(pv["coord_text"])
            if parsed is None:
                provenance_violations.append(f"provenance_invalid_coord_text:{pv['provenance_id']}")
                bad_coord = True
            elif parsed != (pv["row_idx"], pv["col_idx"]):
                contradictions.append(f"provenance_coord_text_mismatch:{pv['provenance_id']}")
                provenance_violations.append(f"provenance_coord_text_mismatch:{pv['provenance_id']}")
                bad_coord = True
        if bad_coord:
            fld_bad_coord += 1
            continue

        # Exact value reconciliation (unless same closed-set normalization declared both sides)
        fl_rule = fl["normalization_rule"]
        cl_rule = cl["normalization_rule"]
        if pv["bound_cell_value"] is not None and pv["bound_cell_value"] != cl["raw_value"]:
            provenance_violations.append(f"provenance_bound_value_contradicts_cell:{pv['provenance_id']}")
            contradictions.append(f"provenance_value_mismatch:{fid}")
            fld_val_mis += 1
            continue
        if fl_rule == "none" and cl_rule == "none":
            val_ok = fl["extracted_value"] == cl["raw_value"]
        elif fl_rule == cl_rule and fl_rule != "unknown":
            f_norm = _apply_normalization(fl["extracted_value"], fl_rule)
            c_norm = _apply_normalization(cl["raw_value"], cl_rule)
            val_ok = f_norm == c_norm
            if fl["normalized_value"] is not None and fl["normalized_value"] != f_norm:
                val_ok = False
            if cl["normalized_value"] is not None and cl["normalized_value"] != c_norm:
                val_ok = False
        else:
            contradictions.append(f"normalization_rule_mismatch:{fid}")
            val_ok = False
        if not val_ok:
            provenance_violations.append(f"field_value_contradicts_bound_cell:{fid}")
            contradictions.append(f"field_value_mismatch:{fid}")
            fld_val_mis += 1
            continue
        # Direct field normalized_value reconciliation (#6)
        if fl["normalized_value"] is not None:
            if fl["normalization_rule"] == "none":
                if fl["normalized_value"] != fl["extracted_value"]:
                    provenance_violations.append(f"field_undeclared_normalization:{fid}")
                    contradictions.append(f"field_undeclared_normalization:{fid}")
                    fld_val_mis += 1
                    continue
            elif not fl["normalization_rule_unknown"]:
                derived_fnorm = _apply_normalization(fl["extracted_value"], fl["normalization_rule"])
                if fl["normalized_value"] != derived_fnorm:
                    provenance_violations.append(f"field_normalized_value_mismatch:{fid}")
                    contradictions.append(f"field_normalized_value_mismatch:{fid}")
                    fld_val_mis += 1
                    continue
        # Three-way header_key / canonical_column / header_cell raw_value reconciliation (#3 + fold2 #1)
        fl_hkey_tok = _norm_token(fl["header_key"])
        fl_ccol = fl["canonical_column_canon"]
        t_all_hdrs = [c for c in cells_by_table.get(tcid, []) if c["role"] == "header"]
        hdrs_by_col = canon_cols_by_table.get(tcid, {}).get(fl_ccol, []) if fl_ccol is not None else []
        hdrs_by_key = header_keys_by_table.get(tcid, {}).get(fl_hkey_tok, [])
        three_way_bad = False
        if fl_ccol is not None and not hdrs_by_col:
            # Missing bound header cell in table enumeration while header claim is made
            role_violations.append(f"field_missing_bound_header_cell:{fid}")
            contradictions.append(f"field_missing_bound_header_cell:{fid}")
            three_way_bad = True
        elif fl_ccol is None and not [h for h in t_all_hdrs if h["col_idx"] == cl["col_idx"]]:
            role_violations.append(f"field_missing_bound_header_cell:{fid}")
            contradictions.append(f"field_missing_bound_header_cell:{fid}")
            three_way_bad = True
        if fl_ccol is not None and hdrs_by_col:
            # Require at least one header cell in hdrs_by_col to be non-empty and match
            # by raw_value (under declared normalization) OR by a verified alias sharing
            # the same non-empty raw_value as a primary matching header cell on that column.
            primary_raws = {
                (h["col_idx"], h["raw_value"] if h["normalization_rule"] == "none" else _apply_normalization(h["raw_value"], h["normalization_rule"]))
                for h in hdrs_by_col
                if h["header_key"] is not None
                and h["raw_value"].strip()
                and (
                    h["raw_value"] == h["header_key"]
                    if h["normalization_rule"] == "none"
                    else _apply_normalization(h["raw_value"], h["normalization_rule"])
                    == _apply_normalization(h["header_key"], h["normalization_rule"])
                )
            }
            valid_raw_keys: set[str] = set()
            for h in hdrs_by_col:
                if not h["raw_value"].strip():
                    continue
                h_rv_cmp = h["raw_value"] if h["normalization_rule"] == "none" else _apply_normalization(h["raw_value"], h["normalization_rule"])
                if (h["col_idx"], h_rv_cmp) in primary_raws:
                    valid_raw_keys.add(_norm_token(h["raw_value"]))
                    if h["header_key"] is not None:
                        valid_raw_keys.add(_norm_token(h["header_key"]))
            if fl_hkey_tok not in valid_raw_keys:
                role_violations.append(f"field_header_key_contradicts_canonical_column:{fid}")
                contradictions.append(f"field_header_key_contradicts_canonical_column:{fid}")
                three_way_bad = True
            col_indices = {h["col_idx"] for h in hdrs_by_col}
            if cl["canonical_column_canon"] is not None and cl["canonical_column_canon"] != fl_ccol:
                provenance_violations.append(f"field_source_cell_column_mismatch:{fid}")
                contradictions.append(f"field_source_cell_column_mismatch:{fid}")
                three_way_bad = True
            elif cl["col_idx"] not in col_indices:
                provenance_violations.append(f"field_source_cell_col_idx_mismatch:{fid}")
                contradictions.append(f"field_source_cell_col_idx_mismatch:{fid}")
                three_way_bad = True
        if hdrs_by_key and fl_ccol is not None:
            key_cols = {h["canonical_column_canon"] for h in hdrs_by_key if h["canonical_column_canon"] is not None}
            if key_cols and fl_ccol not in key_cols:
                role_violations.append(f"field_header_alias_resolves_different_column:{fid}")
                contradictions.append(f"field_header_alias_resolves_different_column:{fid}")
                three_way_bad = True
        if three_way_bad:
            fld_bad_coord += 1
            continue
        # Record-index binding (#5)
        t_data_rows = sorted({c["row_idx"] for c in cells_by_table.get(tcid, []) if c["role"] == "data"})
        if not t_data_rows:
            provenance_violations.append(f"field_record_idx_unbound:{fid}:{fl['record_idx']}")
            contradictions.append(f"field_record_idx_unbound:{fid}:{fl['record_idx']}")
            fld_bad_coord += 1
            continue
        min_drow = t_data_rows[0]
        derived_ridxs = {r - min_drow for r in t_data_rows}
        if fl["record_idx"] not in derived_ridxs:
            provenance_violations.append(f"field_record_idx_unbound:{fid}:{fl['record_idx']}")
            contradictions.append(f"field_record_idx_unbound:{fid}:{fl['record_idx']}")
            fld_bad_coord += 1
            continue
        if cl["role"] == "data" and (cl["row_idx"] - min_drow) != fl["record_idx"]:
            provenance_violations.append(f"field_record_idx_mismatch_source_cell:{fid}")
            contradictions.append(f"field_record_idx_mismatch_source_cell:{fid}")
            fld_bad_coord += 1
            continue
        fld_exact += 1

    # Duplicate record slot claims across distinct field records (#5)
    seen_field_slots: dict[tuple[str, int, str], str] = {}
    for fl in sorted(norm_fields, key=lambda x: x["canon_id"]):
        col_key = fl["canonical_column_canon"] or _norm_token(fl["header_key"])
        slot = (fl["table_canon_id"], fl["record_idx"], col_key)
        if slot in seen_field_slots:
            contradictions.append(f"duplicate_field_record_slot:{fl['field_id']}:{seen_field_slots[slot]}")
            provenance_violations.append(f"duplicate_field_record_slot:{fl['field_id']}:{seen_field_slots[slot]}")
        else:
            seen_field_slots[slot] = fl["field_id"]

    provenance_denominator = {
        "fields_total": len(norm_fields),
        "provenanced_exact": fld_exact,
        "missing_provenance": fld_miss_prov,
        "value_mismatch": fld_val_mis,
        "invalid_coord": fld_bad_coord,
        "unknown": fld_unk,
        "reconciled": (fld_exact + fld_miss_prov + fld_val_mis + fld_bad_coord + fld_unk) == len(norm_fields),
    }

    # ------------------------------------------------------------------
    # 5) Table denominator reconciliation
    # ------------------------------------------------------------------
    tbl_clean = tbl_mixed = tbl_partial = tbl_unk = tbl_blocked = 0
    for tb in sorted(norm_tables, key=lambda x: x["canon_id"]):
        tid = tb["table_id"]
        tcid = tb["canon_id"]
        if tb["source_kind_unknown"]:
            unknown_kinds.append("unknown_table_source_kind")
        if tb["declared_status_unknown"]:
            unknown_kinds.append("unknown_table_status")
        if tb["declared_scope_unknown"]:
            unknown_kinds.append("unknown_table_scope")
        if tb["page_num"] > tb["doc_page_count"]:
            table_violations.append(f"table_page_out_of_doc_bounds:{tid}")
        t_cells = cells_by_table.get(tcid, [])
        t_fields = fields_by_table.get(tcid, [])
        t_accs = acc_by_table.get(tcid, [])
        t_acc_st = table_acc_status.get(tcid)

        t_blocked = False
        t_unknown = False
        t_partial = False

        if tb["declared_status"] == "dropped":
            table_violations.append(f"dropped_table_in_extraction:{tid}")
            t_blocked = True
        if tb["row_count"] == 0 or tb["col_count"] == 0 or len(t_cells) == 0:
            unknown_reasons.append(f"empty_or_zero_cell_table:{tid}")
            t_unknown = True
        else:
            # Bidirectional table geometry reconciliation (#4)
            occ_rows = {c["row_idx"] for c in t_cells}
            occ_cols = {c["col_idx"] for c in t_cells}
            max_r = max(occ_rows)
            max_c = max(occ_cols)
            if tb["declared_sparse"]:
                if tb["declared_cell_count"] is None:
                    unknown_reasons.append(f"sparse_table_missing_declared_cell_count:{tid}")
                    t_unknown = True
                if max_r + 1 != tb["row_count"] or max_c + 1 != tb["col_count"]:
                    table_violations.append(f"table_geometry_span_mismatch:{tid}")
                    contradictions.append(f"table_geometry_span_mismatch:{tid}")
                    t_blocked = True
            else:
                if tb["row_count"] * tb["col_count"] != len(t_cells):
                    table_violations.append(f"table_geometry_cell_count_mismatch:{tid}")
                    contradictions.append(f"table_geometry_cell_count_mismatch:{tid}")
                    t_blocked = True
            # Record denominator reconciliation (#5)
            d_rows = sorted({c["row_idx"] for c in t_cells if c["role"] == "data"})
            d_ridxs = {r - d_rows[0] for r in d_rows} if d_rows else set()
            if tb["declared_record_count"] is not None and tb["declared_record_count"] != len(d_ridxs):
                table_violations.append(f"table_declared_record_count_mismatch:{tid}")
                contradictions.append(f"table_declared_record_count_mismatch:{tid}")
                t_blocked = True
            if (t_fields or tb["expected_field_canon"]) and d_ridxs:
                covered_ridxs = {f["record_idx"] for f in t_fields}
                missing_ridxs = sorted(d_ridxs - covered_ridxs)
                for mr in missing_ridxs:
                    unknown_reasons.append(f"record_idx_without_fields:{tid}:{mr}")
                    t_unknown = True
        if tb["declared_cell_count"] is not None and tb["declared_cell_count"] != len(t_cells):
            contradictions.append(f"table_declared_cell_count_mismatch:{tid}")
            t_blocked = True
        if tb["expected_cell_canon"] is not None:
            exp_c = set(tb["expected_cell_canon"])
            pres_c = {c["canon_id"] for c in t_cells}
            if exp_c - pres_c:
                table_violations.append(f"table_dropped_expected_cells:{tid}")
                t_blocked = True
            if pres_c - exp_c:
                out_of_inventory_items.append(f"table_extra_unexpected_cells:{tid}")
                t_unknown = True
        if tb["expected_field_canon"] is not None:
            exp_f = set(tb["expected_field_canon"])
            pres_f = {f["canon_id"] for f in t_fields}
            if exp_f - pres_f:
                table_violations.append(f"table_dropped_expected_fields:{tid}")
                t_blocked = True
            if pres_f - exp_f:
                out_of_inventory_items.append(f"table_extra_unexpected_fields:{tid}")
                t_unknown = True
        if not t_accs:
            unknown_reasons.append(f"table_missing_accounting:{tid}")
            t_unknown = True
        elif t_acc_st == "demoted":
            t_blocked = True
        elif t_acc_st == "unknown":
            t_unknown = True

        # Check per-table cell / field states
        if any(cell_status_by_canon.get(c["canon_id"]) == "role_contradicted" for c in t_cells):
            t_blocked = True
        if any(cell_status_by_canon.get(c["canon_id"]) in {"unclassified", "unknown"} for c in t_cells):
            t_unknown = True
        if any(
            any(v.endswith(f":{f['field_id']}") for v in provenance_violations)
            for f in t_fields
        ):
            t_blocked = True
        if any(
            any(r.endswith(f":{f['field_id']}") for r in partial_reasons)
            for f in t_fields
        ):
            t_partial = True

        if t_blocked or any(v.endswith(f":{tid}") or f":{tid}:" in v for v in table_violations + role_violations + accounting_violations):
            tbl_blocked += 1
        elif t_unknown or tb["source_kind_unknown"] or tb["declared_status_unknown"]:
            tbl_unk += 1
        elif t_partial:
            tbl_partial += 1
        elif t_acc_st == "llm_fallback":
            tbl_mixed += 1
        elif t_acc_st == "specialist":
            tbl_clean += 1
        else:
            tbl_unk += 1

    table_denominator = {
        "tables_total": len(norm_tables),
        "extracted_clean": tbl_clean,
        "mixed": tbl_mixed,
        "partial": tbl_partial,
        "unknown": tbl_unk,
        "blocked": tbl_blocked,
        "reconciled": (tbl_clean + tbl_mixed + tbl_partial + tbl_unk + tbl_blocked) == len(norm_tables),
    }

    # ------------------------------------------------------------------
    # 6) Benchmark honesty denominator & per-role reconciliation
    # ------------------------------------------------------------------
    bm_pass = bm_caveated = bm_below = bm_miss_den = bm_unk = 0
    role_bm_totals: dict[str, int] = {}
    role_bm_failing: list[str] = []
    whole_bm_records: list[dict[str, Any]] = []

    for bm in sorted(norm_bms, key=lambda x: x["canon_id"]):
        bid = bm["benchmark_id"]
        if bm["role_unknown"]:
            unknown_kinds.append("unknown_benchmark_role")
        if bm["label_provenance_unknown"]:
            unknown_kinds.append("unknown_benchmark_label_provenance")
        if bm["total_count"] is None or bm["total_count"] == 0 or bm["correct_count"] is None:
            unknown_reasons.append(f"benchmark_absent_or_zero_denominator:{bid}")
            bm_miss_den += 1
            if bm["role"] != "all" and bm["role"] != "unknown":
                role_bm_failing.append(bm["role"])
            continue
        corr = bm["correct_count"]
        tot = bm["total_count"]
        if bm["claimed_accuracy_num"] is not None and bm["claimed_accuracy_den"] is not None:
            if bm["claimed_accuracy_num"] * tot != corr * bm["claimed_accuracy_den"]:
                contradictions.append(f"benchmark_claimed_accuracy_mismatch_denominator:{bid}")
                benchmark_violations.append(f"benchmark_claimed_accuracy_mismatch_denominator:{bid}")
        if bm["role"] == "all":
            whole_bm_records.append(bm)
        elif bm["role"] != "unknown":
            role_bm_totals[bm["role"]] = role_bm_totals.get(bm["role"], 0) + tot

        # Label provenance caveats
        if bm["label_provenance"] in {"self_labelled", "llm_jury"}:
            bm_caveated += 1
            unknown_reasons.append(f"benchmark_caveated_{bm['label_provenance']}:{bid}")
            if bm["role"] != "all" and bm["role"] != "unknown":
                role_bm_failing.append(bm["role"])
            continue
        if bm["label_provenance_unknown"]:
            bm_unk += 1
            continue

        # Lower-bound interval gate
        il_num, il_den = bm["interval_lower_num"], bm["interval_lower_den"]
        iu_num, iu_den = bm["interval_upper_num"], bm["interval_upper_den"]
        if il_num is None or il_den is None or iu_num is None or iu_den is None:
            unknown_reasons.append(f"benchmark_missing_confidence_interval:{bid}")
            bm_unk += 1
            continue
        if _frac_gt(il_num, il_den, corr, tot) or _frac_gt(corr, tot, iu_num, iu_den):
            benchmark_violations.append(f"benchmark_interval_inconsistent_with_point:{bid}")
            contradictions.append(f"benchmark_interval_inconsistent_with_point:{bid}")
            bm_below += 1
            if bm["role"] != "all" and bm["role"] != "unknown":
                role_bm_failing.append(bm["role"])
            continue
        if _frac_ge(il_num, il_den, ma_num, ma_den):
            bm_pass += 1
        else:
            benchmark_violations.append(f"benchmark_lower_bound_below_floor:{bid}:{bm['role']}")
            bm_below += 1
            if bm["role"] != "all" and bm["role"] != "unknown":
                role_bm_failing.append(bm["role"])

    # Whole-table accuracy must never hide a failing/caveated role subset
    if whole_bm_records and role_bm_failing:
        contradictions.append("whole_table_benchmark_hides_failing_or_caveated_role")
        benchmark_violations.append("whole_table_benchmark_hides_failing_or_caveated_role")
    if whole_bm_records and role_bm_totals:
        sum_roles = sum(role_bm_totals.values())
        for wbm in whole_bm_records:
            if wbm["total_count"] is not None and sum_roles != wbm["total_count"]:
                contradictions.append(f"benchmark_role_sum_mismatch_whole:{wbm['benchmark_id']}")

    benchmark_denominator = {
        "benchmarks_total": len(norm_bms),
        "verified_pass": bm_pass,
        "caveated_self_or_jury": bm_caveated,
        "below_floor": bm_below,
        "missing_denominator": bm_miss_den,
        "unknown": bm_unk,
        "reconciled": (bm_pass + bm_caveated + bm_below + bm_miss_den + bm_unk) == len(norm_bms),
    }

    # Check supplied inventory claims vs derived counts
    if inv_dict is not None:
        if inv_dict["claimed_tables_count"] is not None and inv_dict["claimed_tables_count"] != len(norm_tables):
            contradictions.append("claimed_tables_count_mismatch_derived")
        if inv_dict["claimed_cells_count"] is not None and inv_dict["claimed_cells_count"] != len(norm_cells):
            contradictions.append("claimed_cells_count_mismatch_derived")
        if inv_dict["claimed_fields_provenanced_count"] is not None and inv_dict["claimed_fields_provenanced_count"] != fld_exact:
            contradictions.append("claimed_fields_provenanced_count_mismatch_derived")
        if inv_dict["claimed_whole_document_extracted"] is True and (
            tbl_blocked > 0
            or tbl_unk > 0
            or tbl_partial > 0
            or tbl_mixed > 0
            or len(norm_tables) == 0
            or len(norm_cells) == 0
            or cell_unclassified > 0
            or cell_unk > 0
            or cell_role_contra > 0
            or fld_miss_prov > 0
            or fld_val_mis > 0
            or fld_bad_coord > 0
            or fld_unk > 0
            or acc_demoted > 0
            or acc_unk > 0
            or acc_llm > 0
            or bm_below > 0
            or bm_caveated > 0
            or bm_miss_den > 0
            or bm_unk > 0
        ):
            contradictions.append("claimed_whole_document_extracted_contradicts_shape")
        elif inv_dict["claimed_whole_document_extracted"] is False:
            if whole_scope_claimed or _is_favourable_label(safe_lbl):
                contradictions.append("claimed_whole_document_extracted_false_contradicts_claim")
            else:
                partial_reasons.append("inventory_claimed_whole_document_extracted_false")

    # Secret/path redaction alone never passes
    if redactions:
        binding_violations.append("secret_or_identifier_redacted_in_input")

    # Deduplicate deterministically
    table_violations = sorted(set(table_violations))
    role_violations = sorted(set(role_violations))
    provenance_violations = sorted(set(provenance_violations))
    accounting_violations = sorted(set(accounting_violations))
    benchmark_violations = sorted(set(benchmark_violations))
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

    # Favourable label against non-extracted shape demotes verdict
    if _is_favourable_label(safe_lbl):
        if (
            table_violations
            or role_violations
            or provenance_violations
            or accounting_violations
            or benchmark_violations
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
            or tbl_clean < 1
            or tbl_mixed > 0
            or acc_llm > 0
            or cell_classified < 1
            or fld_exact < 1
        ):
            unknown_reasons = sorted(set(unknown_reasons + ["favourable_label_with_non_extracted_state"]))

    has_block = bool(
        table_violations
        or role_violations
        or provenance_violations
        or accounting_violations
        or benchmark_violations
        or binding_violations
        or contradictions
        or stale_records
        or inventory_weakening
        or tbl_blocked > 0
        or cell_role_contra > 0
        or fld_val_mis > 0
        or fld_bad_coord > 0
        or acc_demoted > 0
        or bm_below > 0
    )
    has_unknown = bool(
        unknown_reasons
        or ghost_records
        or unknown_kinds
        or out_of_inventory_items
        or duplicate_items
        or len(norm_tables) == 0
        or len(norm_cells) == 0
        or len(norm_fields) == 0
        or tbl_unk > 0
        or cell_unclassified > 0
        or cell_unk > 0
        or fld_unk > 0
        or acc_unk > 0
        or bm_caveated > 0
        or bm_miss_den > 0
        or bm_unk > 0
        or not table_denominator["reconciled"]
        or not cell_denominator["reconciled"]
        or not provenance_denominator["reconciled"]
        or not accounting_denominator["reconciled"]
        or not benchmark_denominator["reconciled"]
    )
    has_partial = bool(partial_reasons or tbl_partial > 0 or fld_miss_prov > 0)
    has_mixed = bool(acc_llm > 0 and not has_block and not has_unknown and not has_partial)

    reasons = sorted(
        set(
            table_violations
            + role_violations
            + provenance_violations
            + accounting_violations
            + benchmark_violations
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
    elif has_partial and not (
        len(norm_tables) == 0
        or len(norm_cells) == 0
        or cell_unclassified > 0
        or cell_unk > 0
        or fld_unk > 0
        or acc_unk > 0
        or bm_caveated > 0
        or bm_miss_den > 0
        or bm_unk > 0
        or out_of_inventory_items
        or duplicate_items
        or ghost_records
        or unknown_kinds
        or any(r.startswith("missing_inventory") for r in reasons)
    ):
        verdict = VERDICT_PARTIAL
        phase = "partial"
    elif has_unknown:
        verdict = VERDICT_UNKNOWN
        phase = "unknown"
    elif has_mixed:
        verdict = VERDICT_MIXED
        phase = "mixed"
    elif has_partial:
        verdict = VERDICT_PARTIAL
        phase = "partial"
    else:
        verdict = VERDICT_EXTRACTED
        phase = "reconciled"

    counts = {
        "tables_total": len(norm_tables),
        "tables_extracted_clean": tbl_clean,
        "tables_mixed": tbl_mixed,
        "tables_partial": tbl_partial,
        "tables_unknown": tbl_unk,
        "tables_blocked": tbl_blocked,
        "cells_total": len(norm_cells),
        "cells_classified": cell_classified,
        "cells_unclassified": cell_unclassified,
        "cells_unknown": cell_unk,
        "cells_role_contradicted": cell_role_contra,
        "fields_total": len(norm_fields),
        "fields_provenanced_exact": fld_exact,
        "fields_missing_provenance": fld_miss_prov,
        "fields_value_mismatch": fld_val_mis,
        "fields_invalid_coord": fld_bad_coord,
        "fields_unknown": fld_unk,
        "accounting_total": len(norm_accs),
        "accounting_specialist_verified": acc_spec,
        "accounting_llm_fallback": acc_llm,
        "accounting_demoted_llm_shaped": acc_demoted,
        "accounting_unknown": acc_unk,
        "benchmarks_total": len(norm_bms),
        "benchmarks_verified_pass": bm_pass,
        "benchmarks_caveated_self_or_jury": bm_caveated,
        "benchmarks_below_floor": bm_below,
        "benchmarks_missing_denominator": bm_miss_den,
        "benchmarks_unknown": bm_unk,
        "table_violations_count": len(table_violations),
        "role_violations_count": len(role_violations),
        "provenance_violations_count": len(provenance_violations),
        "accounting_violations_count": len(accounting_violations),
        "benchmark_violations_count": len(benchmark_violations),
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
        "extraction_run_id": run_id,
        "run_digest": eff_run_dig,
        "doc_id": eff_doc_id,
        "doc_digest": eff_doc_dig,
        "specialist_model_id": eff_spec_mid,
        "specialist_model_digest": eff_spec_mdig,
        "extraction_phase": phase,
        "derived_mode": derived_mode,
        "surface": surf,
        "fleet_id": fl_id,
        "node_id": nd_id,
        "as_of_utc": as_of_utc,
        "declared_scope": safe_scope,
        "declared_label": safe_lbl,
        "verdict": verdict,
        "absence_claimable": False,
        "unkeyed_seal_notice": "unkeyed SHA-256 tamper-evident checksum only (not a keyed signature)",
        "policy_seal": policy_seal,
        "policy_floors": {
            "min_accuracy_lower_num": ma_num,
            "min_accuracy_lower_den": ma_den,
            "max_record_age_seconds": max_age_sec,
        },
        "table_denominator": table_denominator,
        "cell_denominator": cell_denominator,
        "provenance_denominator": provenance_denominator,
        "accounting_denominator": accounting_denominator,
        "benchmark_denominator": benchmark_denominator,
        "counts": counts,
        "table_violations": table_violations,
        "role_violations": role_violations,
        "provenance_violations": provenance_violations,
        "accounting_violations": accounting_violations,
        "benchmark_violations": benchmark_violations,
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
# Shared verdict-vs-shape guard & seal verification
# ---------------------------------------------------------------------------

_REQUIRED_REPORT_COUNT_KEYS: frozenset[str] = frozenset(
    {
        "tables_total",
        "tables_extracted_clean",
        "tables_mixed",
        "tables_partial",
        "tables_unknown",
        "tables_blocked",
        "cells_total",
        "cells_classified",
        "cells_unclassified",
        "cells_unknown",
        "cells_role_contradicted",
        "fields_total",
        "fields_provenanced_exact",
        "fields_missing_provenance",
        "fields_value_mismatch",
        "fields_invalid_coord",
        "fields_unknown",
        "accounting_total",
        "accounting_specialist_verified",
        "accounting_llm_fallback",
        "accounting_demoted_llm_shaped",
        "accounting_unknown",
        "benchmarks_total",
        "benchmarks_verified_pass",
        "benchmarks_caveated_self_or_jury",
        "benchmarks_below_floor",
        "benchmarks_missing_denominator",
        "benchmarks_unknown",
        "table_violations_count",
        "role_violations_count",
        "provenance_violations_count",
        "accounting_violations_count",
        "benchmark_violations_count",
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
        section="table_denominator",
        total_key="tables_total",
        component_keys=("extracted_clean", "mixed", "partial", "unknown", "blocked"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("mixed", "partial", "unknown", "blocked"),
    ),
    DenominatorSpec(
        section="cell_denominator",
        total_key="cells_total",
        component_keys=("classified", "unclassified", "unknown", "role_contradicted"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("unclassified", "unknown", "role_contradicted"),
    ),
    DenominatorSpec(
        section="provenance_denominator",
        total_key="fields_total",
        component_keys=("provenanced_exact", "missing_provenance", "value_mismatch", "invalid_coord", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("missing_provenance", "value_mismatch", "invalid_coord", "unknown"),
    ),
    DenominatorSpec(
        section="accounting_denominator",
        total_key="accounting_total",
        component_keys=("specialist_verified", "llm_fallback", "demoted_llm_shaped", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("llm_fallback", "demoted_llm_shaped", "unknown"),
    ),
    DenominatorSpec(
        section="benchmark_denominator",
        total_key="benchmarks_total",
        component_keys=("verified_pass", "caveated_self_or_jury", "below_floor", "missing_denominator", "unknown"),
        require_positive_when_complete=False,
        require_zero_keys_when_complete=("caveated_self_or_jury", "below_floor", "missing_denominator", "unknown"),
    ),
)

_SUMMARY_COUNT_BINDINGS: tuple[tuple[str, str, str], ...] = (
    ("tables_total", "table_denominator", "tables_total"),
    ("tables_extracted_clean", "table_denominator", "extracted_clean"),
    ("tables_mixed", "table_denominator", "mixed"),
    ("tables_partial", "table_denominator", "partial"),
    ("tables_unknown", "table_denominator", "unknown"),
    ("tables_blocked", "table_denominator", "blocked"),
    ("cells_total", "cell_denominator", "cells_total"),
    ("cells_classified", "cell_denominator", "classified"),
    ("cells_unclassified", "cell_denominator", "unclassified"),
    ("cells_unknown", "cell_denominator", "unknown"),
    ("cells_role_contradicted", "cell_denominator", "role_contradicted"),
    ("fields_total", "provenance_denominator", "fields_total"),
    ("fields_provenanced_exact", "provenance_denominator", "provenanced_exact"),
    ("fields_missing_provenance", "provenance_denominator", "missing_provenance"),
    ("fields_value_mismatch", "provenance_denominator", "value_mismatch"),
    ("fields_invalid_coord", "provenance_denominator", "invalid_coord"),
    ("fields_unknown", "provenance_denominator", "unknown"),
    ("accounting_total", "accounting_denominator", "accounting_total"),
    ("accounting_specialist_verified", "accounting_denominator", "specialist_verified"),
    ("accounting_llm_fallback", "accounting_denominator", "llm_fallback"),
    ("accounting_demoted_llm_shaped", "accounting_denominator", "demoted_llm_shaped"),
    ("accounting_unknown", "accounting_denominator", "unknown"),
    ("benchmarks_total", "benchmark_denominator", "benchmarks_total"),
    ("benchmarks_verified_pass", "benchmark_denominator", "verified_pass"),
    ("benchmarks_caveated_self_or_jury", "benchmark_denominator", "caveated_self_or_jury"),
    ("benchmarks_below_floor", "benchmark_denominator", "below_floor"),
    ("benchmarks_missing_denominator", "benchmark_denominator", "missing_denominator"),
    ("benchmarks_unknown", "benchmark_denominator", "unknown"),
)

_LIST_COUNT_BINDINGS: tuple[tuple[str, str], ...] = (
    ("table_violations_count", "table_violations"),
    ("role_violations_count", "role_violations"),
    ("provenance_violations_count", "provenance_violations"),
    ("accounting_violations_count", "accounting_violations"),
    ("benchmark_violations_count", "benchmark_violations"),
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
        raise TinySpecialistExtractorFailure("type_error", "report must be a mapping")
    if report.get("schema") != REPORT_SCHEMA:
        raise TinySpecialistExtractorFailure("schema_mismatch", f"report.schema must be {REPORT_SCHEMA}")
    if report.get("absence_claimable") is not False:
        raise TinySpecialistExtractorFailure("verdict_contradiction", "report.absence_claimable must be False")
    rep_seal = _check_seal(report, "report_seal", compute_report_seal, "report")

    try:
        check_verdict_shape(
            report,
            allowed_verdicts=ALLOWED_VERDICTS,
            complete_verdicts=COMPLETE_VERDICTS,
            required_count_keys=_REQUIRED_REPORT_COUNT_KEYS,
            phase_key="extraction_phase",
            allowed_phases=ALLOWED_PHASES,
            allowed_complete_phases_by_verdict=COMPLETE_PHASES_BY_VERDICT,
            summary_bindings=_SUMMARY_COUNT_BINDINGS,
            list_count_bindings=_LIST_COUNT_BINDINGS,
            denominator_specs=_DENOMINATOR_SPECS,
            required_positive_counts_when_complete=frozenset(
                {
                    "tables_total",
                    "tables_extracted_clean",
                    "cells_total",
                    "cells_classified",
                    "fields_total",
                    "fields_provenanced_exact",
                    "accounting_total",
                    "accounting_specialist_verified",
                }
            ),
            zero_required_counts_when_complete=frozenset(
                {
                    "tables_mixed",
                    "tables_partial",
                    "tables_unknown",
                    "tables_blocked",
                    "cells_unclassified",
                    "cells_unknown",
                    "cells_role_contradicted",
                    "fields_missing_provenance",
                    "fields_value_mismatch",
                    "fields_invalid_coord",
                    "fields_unknown",
                    "accounting_llm_fallback",
                    "accounting_demoted_llm_shaped",
                    "accounting_unknown",
                    "benchmarks_caveated_self_or_jury",
                    "benchmarks_below_floor",
                    "benchmarks_missing_denominator",
                    "benchmarks_unknown",
                    "table_violations_count",
                    "role_violations_count",
                    "provenance_violations_count",
                    "accounting_violations_count",
                    "benchmark_violations_count",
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
                    "table_violations",
                    "role_violations",
                    "provenance_violations",
                    "accounting_violations",
                    "benchmark_violations",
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
        )
    except VerdictShapeViolation as exc:
        raise TinySpecialistExtractorFailure(exc.code, exc.reason) from exc

    if source is not None:
        if not isinstance(source, Mapping):
            raise TinySpecialistExtractorFailure("type_error", "source must be a mapping")
        rederived = evaluate_tiny_specialist_extractor(**source)
        if rederived["report_seal"] != rep_seal or rederived["verdict"] != report["verdict"]:
            raise TinySpecialistExtractorFailure(
                "source_rederivation_mismatch",
                "supplied report disagrees with source-rederived evaluation",
            )
        if rederived["counts"] != report["counts"]:
            raise TinySpecialistExtractorFailure(
                "source_rederivation_mismatch",
                "supplied counts disagree with source-rederived counts",
            )
        return {"verification_mode": "source_rederived", "report_seal": rep_seal, "verified": True}

    return {"verification_mode": "seal_only", "report_seal": rep_seal, "verified": True}


# ---------------------------------------------------------------------------
# KG Export & Wired Surface Projections
# ---------------------------------------------------------------------------


def export_tse_kg_triples(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + verdict_shape_guard + optional source re-derivation before KG export."""
    ver = verify_report_seal_and_rederive(report, source=source)
    run_id = report["extraction_run_id"]
    subj = f"urn:tse:run:{_canon_id(run_id)}"
    c = report["counts"]
    triples: list[dict[str, Any]] = [
        {"subject": subj, "predicate": "tse:schema", "object": REPORT_SCHEMA},
        {"subject": subj, "predicate": "tse:verdict", "object": report["verdict"]},
        {"subject": subj, "predicate": "tse:extraction_phase", "object": report["extraction_phase"]},
        {"subject": subj, "predicate": "tse:derived_mode", "object": report["derived_mode"]},
        {"subject": subj, "predicate": "tse:absence_claimable", "object": "false"},
        {"subject": subj, "predicate": "tse:verification_mode", "object": ver["verification_mode"]},
        {"subject": subj, "predicate": "tse:report_seal", "object": ver["report_seal"]},
        {"subject": subj, "predicate": "tse:tables_total", "object": str(c["tables_total"])},
        {"subject": subj, "predicate": "tse:tables_extracted_clean", "object": str(c["tables_extracted_clean"])},
        {"subject": subj, "predicate": "tse:cells_total", "object": str(c["cells_total"])},
        {"subject": subj, "predicate": "tse:cells_classified", "object": str(c["cells_classified"])},
        {"subject": subj, "predicate": "tse:fields_provenanced_exact", "object": str(c["fields_provenanced_exact"])},
        {"subject": subj, "predicate": "tse:accounting_specialist_verified", "object": str(c["accounting_specialist_verified"])},
        {"subject": subj, "predicate": "tse:accounting_llm_fallback", "object": str(c["accounting_llm_fallback"])},
        {"subject": subj, "predicate": "tse:benchmarks_verified_pass", "object": str(c["benchmarks_verified_pass"])},
    ]
    return {
        "schema": KG_SCHEMA,
        "extraction_run_id": run_id,
        "verdict": report["verdict"],
        "derived_mode": report["derived_mode"],
        "verification_mode": ver["verification_mode"],
        "report_seal": ver["report_seal"],
        "absence_claimable": False,
        "triples": triples,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project verified tiny-specialist extractor report to portal_hub surface."""
    ver = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "portal_hub",
        "extraction_run_id": report["extraction_run_id"],
        "verdict": report["verdict"],
        "extraction_phase": report["extraction_phase"],
        "derived_mode": report["derived_mode"],
        "verification_mode": ver["verification_mode"],
        "report_seal": ver["report_seal"],
        "absence_claimable": False,
        "table_denominator": report["table_denominator"],
        "cell_denominator": report["cell_denominator"],
        "provenance_denominator": report["provenance_denominator"],
        "accounting_denominator": report["accounting_denominator"],
        "benchmark_denominator": report["benchmark_denominator"],
        "counts": report["counts"],
    }


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project verified tiny-specialist extractor report to model_gateway surface."""
    ver = verify_report_seal_and_rederive(report, source=source)
    c = report["counts"]
    return {
        "surface": "model_gateway",
        "extraction_run_id": report["extraction_run_id"],
        "verdict": report["verdict"],
        "derived_mode": report["derived_mode"],
        "verification_mode": ver["verification_mode"],
        "report_seal": ver["report_seal"],
        "absence_claimable": False,
        "tables_total": c["tables_total"],
        "accounting_specialist_verified": c["accounting_specialist_verified"],
        "accounting_llm_fallback": c["accounting_llm_fallback"],
        "accounting_demoted_llm_shaped": c["accounting_demoted_llm_shaped"],
        "benchmarks_verified_pass": c["benchmarks_verified_pass"],
        "benchmarks_caveated_self_or_jury": c["benchmarks_caveated_self_or_jury"],
    }


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project verified tiny-specialist extractor report to policy_compile gate surface."""
    ver = verify_report_seal_and_rederive(report, source=source)
    c = report["counts"]
    policy_gate_pass = (
        report["verdict"] == VERDICT_EXTRACTED
        and c["tables_extracted_clean"] >= 1
        and c["tables_blocked"] == 0
        and c["tables_unknown"] == 0
        and c["tables_partial"] == 0
        and c["cells_unclassified"] == 0
        and c["cells_role_contradicted"] == 0
        and c["fields_missing_provenance"] == 0
        and c["fields_value_mismatch"] == 0
        and c["fields_invalid_coord"] == 0
        and c["accounting_demoted_llm_shaped"] == 0
        and c["accounting_llm_fallback"] == 0
        and c["benchmarks_below_floor"] == 0
        and c["benchmarks_caveated_self_or_jury"] == 0
        and c["secret_redactions_count"] == 0
    )
    return {
        "surface": "policy_compile",
        "extraction_run_id": report["extraction_run_id"],
        "verdict": report["verdict"],
        "derived_mode": report["derived_mode"],
        "verification_mode": ver["verification_mode"],
        "report_seal": ver["report_seal"],
        "absence_claimable": False,
        "policy_gate_pass": policy_gate_pass,
        "tables_extracted_clean": c["tables_extracted_clean"],
        "fields_provenanced_exact": c["fields_provenanced_exact"],
        "accounting_specialist_verified": c["accounting_specialist_verified"],
        "accounting_llm_fallback": c["accounting_llm_fallback"],
        "benchmarks_below_floor": c["benchmarks_below_floor"],
    }
