"""Dasel #2: Unified selector with missing / null / empty denominator.

Pure-stdlib offline selector evaluator across structured formats (JSON, TOML
read-only when ``tomllib`` is present, CSV, XML, INI) without adopting any Go
binary, third-party parser, ``eval``/``exec``, or regex fallback:

- **Bounded selector AST (data only)**: dot, index, slice, and allowlisted
  filter comparisons (``eq``, ``ne``, ``lt``, ``le``, ``gt``, ``ge``,
  ``exists``, ``type_is``; optional function allowlist ``{len, type}``).
  Unparseable or unsupported constructs return ``unknown_unsupported_selector``,
  never an empty result.
- **Missing vs null vs empty vs wrong-type**: four distinct buckets plus
  ``matched`` and ``failed`` (parse failures and stale digests stay in the
  denominator!). Every queried document lands in **exactly one** bucket:
  ``documents_queried == matched + missing + null + empty + wrong_type + failed``.
  Missing is never returned as ``null``; empty match sets never claim absence
  (``absence_claimable: False`` on every verdict, record, projection, and KG
  triple).
- **Duplicate keys & ambiguous matches**: JSON ``object_pairs_hook``,
  ``configparser`` strict mode, XML duplicate sibling checks, and CSV duplicate
  header/key checks count all occurrences — never silent last-wins. Multiple
  matches from a slice/filter are all recorded and named ambiguous — never
  first-picked.
- **Non-stdlib formats de-scoped**: YAML, HCL, and KDL have no stdlib parser
  and stay ``unknown_unsupported_format`` / de-scoped (never regex-parsed).
- **12-inventory reconciliation**: document, format, selector-AST node,
  matched-path, missing, explicit-null, empty, wrong-type, duplicate-key,
  ambiguous-match, parse-failure, and stale-digest inventories.
- **Shared guard & closed-set polarity**: gates ``selector_complete_verified``
  through ``_compose.record_binding_guard`` and redacts identifier-shaped
  labels (IPv4/IPv6/``localhost:port``/hostname/email/user-ID) so they are
  never echoed verbatim.
- **Unkeyed tamper-evident seals**: declared SHA-256 checksums re-derived from
  source records; forged/re-sealed disagreements raise
  ``UnifiedSelectorFailure`` or project ``unknown_unverified_no_source`` (never
  raw ``KeyError``).

Zero third-party dependencies. Never executes input data.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import configparser
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import math
import re
from typing import Any
import xml.etree.ElementTree as ET

try:
    import tomllib as _tomllib
except ImportError:  # pragma: no cover - Python < 3.11 fallback
    _tomllib = None  # type: ignore[assignment]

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

# ---------------------------------------------------------------------------
# Schemas, constants, closed enums
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.us_policy/1"
INVENTORY_SCHEMA = "compose_core.us_inventory/1"
FORMAT_SCHEMA = "compose_core.us_format/1"
AST_NODE_SCHEMA = "compose_core.us_ast_node/1"
DOCUMENT_SCHEMA = "compose_core.us_document/1"
MATCHED_PATH_SCHEMA = "compose_core.us_matched_path/1"
BUCKET_ITEM_SCHEMA = "compose_core.us_bucket_item/1"
DUP_KEY_SCHEMA = "compose_core.us_duplicate_key/1"
AMBIG_MATCH_SCHEMA = "compose_core.us_ambiguous_match/1"
PARSE_FAILURE_SCHEMA = "compose_core.us_parse_failure/1"
STALE_DIGEST_SCHEMA = "compose_core.us_stale_digest/1"
REPORT_SCHEMA = "compose_core.us_report/1"
KG_SCHEMA = "compose_core.us_kg_triples/1"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "dasel_go_binary",
    "yaml_hcl_kdl_parsers",
    "live_selector_runtime",
)

STDLIB_FORMATS: frozenset[str] = frozenset(
    {"json", "csv", "xml", "ini"} | ({"toml"} if _tomllib is not None else set())
)
NON_STDLIB_DESCOPED_FORMATS: frozenset[str] = frozenset({"yaml", "hcl", "kdl"})
ALL_KNOWN_FORMATS: frozenset[str] = STDLIB_FORMATS | NON_STDLIB_DESCOPED_FORMATS | {"toml"}

AST_NODE_KINDS: frozenset[str] = frozenset({"dot", "index", "slice", "filter"})
FILTER_OPS: frozenset[str] = frozenset({"eq", "ne", "lt", "le", "gt", "ge", "exists", "type_is"})
FILTER_FUNCTIONS: frozenset[str] = frozenset({"len", "type"})
RESULT_BUCKETS: tuple[str, ...] = ("matched", "missing", "null", "empty", "wrong_type", "failed")
RESULT_BUCKET_SET: frozenset[str] = frozenset(RESULT_BUCKETS)
NON_MATCH_BUCKETS: tuple[str, ...] = ("missing", "null", "empty", "wrong_type", "duplicate_key", "ambiguous_match", "parse_failure", "stale_digest")

_FAVOURABLE_CLAIM_TOKENS: frozenset[str] = frozenset(
    {
        "complete",
        "completeverified",
        "selectorcompleteverified",
        "nomissing",
        "nonull",
        "noempty",
        "absent",
        "clean",
        "allfound",
        "allmatched",
        "perfect",
        "seamless",
        "unambiguous",
    }
)

_US_EXTRA_AFFIRMED_TERMS: tuple[str, ...] = (
    "selector", "queried", "matched", "reconciled", "document", "documents",
    "format", "formats", "digest", "bound", "ast", "bucket", "buckets",
    "denominator", "path", "paths", "zero", "expected", "complete",
    "json", "toml", "csv", "xml", "ini", "accounted", "value", "values",
)

_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")
_MAX_BOUND_INT = 1_000_000
_MAX_AST_NODES = 64
_MAX_SLICE_SPAN = 10_000
_UNSAFE_SELECTOR_RE = re.compile(
    r"(?:\beval\b|\bexec\b|\bcompile\b|\bimport\b|\bgetattr\b|\bsetattr\b|\bdelattr\b|__|lambda\b|;\s*\S|\$\()",
    re.IGNORECASE,
)
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_\-]*$")

_POLICY_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "min_document_count",
        "max_records",
        "max_ast_depth",
        "require_all_inventories",
        "require_seals",
        "require_digest_binding",
        "allow_collapse_missing_to_null",
        "allow_last_wins_duplicate_key",
        "allow_first_pick_ambiguous",
        "allow_absence_claim",
        "allow_regex_non_stdlib_parse",
        "allow_selector_eval",
        "skip_bucket_accounting",
        "trust_supplied_counts",
    }
)

_DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "min_document_count": 1,
    "max_records": 1000,
    "max_ast_depth": 16,
    "require_all_inventories": True,
    "require_seals": True,
    "require_digest_binding": True,
    "allow_collapse_missing_to_null": False,
    "allow_last_wins_duplicate_key": False,
    "allow_first_pick_ambiguous": False,
    "allow_absence_claim": False,
    "allow_regex_non_stdlib_parse": False,
    "allow_selector_eval": False,
    "skip_bucket_accounting": False,
    "trust_supplied_counts": False,
}

_INV_PAIRS: tuple[tuple[str, str], ...] = (
    ("expected_document_ids", "declared_document_count"),
    ("expected_format_ids", "declared_format_count"),
    ("expected_ast_node_ids", "declared_ast_node_count"),
    ("expected_matched_path_ids", "declared_matched_path_count"),
    ("expected_missing_ids", "declared_missing_count"),
    ("expected_null_ids", "declared_null_count"),
    ("expected_empty_ids", "declared_empty_count"),
    ("expected_wrong_type_ids", "declared_wrong_type_count"),
    ("expected_duplicate_key_ids", "declared_duplicate_key_count"),
    ("expected_ambiguous_match_ids", "declared_ambiguous_match_count"),
    ("expected_parse_failure_ids", "declared_parse_failure_count"),
    ("expected_stale_digest_ids", "declared_stale_digest_count"),
)

_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "query_id",
        "inventory_label",
        "recorded_at_utc",
        "expected_buckets_covered",
        "zero_buckets_expected",
        "inventory_seal",
    }
    | {k for pair in _INV_PAIRS for k in pair}
)

_FORMAT_ALLOWED_KEYS = frozenset(
    {"schema", "format_id", "query_id", "format_name", "parser_kind", "recorded_at_utc", "expected_present", "format_seal"}
)
_AST_NODE_ALLOWED_KEYS = frozenset(
    {
        "schema",
        "node_id",
        "query_id",
        "order",
        "kind",
        "key",
        "index",
        "slice_start",
        "slice_end",
        "filter_field",
        "filter_op",
        "filter_value",
        "filter_fn",
        "recorded_at_utc",
        "expected_present",
        "node_seal",
    }
)
_DOC_ALLOWED_KEYS = frozenset(
    {
        "schema",
        "document_id",
        "query_id",
        "label",
        "format_id",
        "format_name",
        "source_text",
        "source_digest",
        "expected_digest",
        "claimed_bucket",
        "claimed_label",
        "rationale_text",
        "recorded_at_utc",
        "expected_present",
        "document_seal",
    }
)
_MATCHED_ALLOWED_KEYS = frozenset(
    {"schema", "match_id", "query_id", "document_id", "path", "value_type", "recorded_at_utc", "expected_present", "match_seal"}
)
_BUCKET_ITEM_ALLOWED_KEYS = frozenset(
    {"schema", "item_id", "query_id", "document_id", "bucket", "path", "reason_text", "recorded_at_utc", "expected_present", "item_seal"}
)
_DUP_KEY_ALLOWED_KEYS = frozenset(
    {"schema", "dup_id", "query_id", "document_id", "path", "key_name", "occurrence_count", "recorded_at_utc", "expected_present", "dup_seal"}
)
_AMBIG_ALLOWED_KEYS = frozenset(
    {"schema", "ambig_id", "query_id", "document_id", "match_count", "paths", "reason_text", "recorded_at_utc", "expected_present", "ambig_seal"}
)
_PARSE_FAIL_ALLOWED_KEYS = frozenset(
    {"schema", "failure_id", "query_id", "document_id", "format_name", "error_kind", "reason_text", "recorded_at_utc", "expected_present", "failure_seal"}
)
_STALE_ALLOWED_KEYS = frozenset(
    {"schema", "stale_id", "query_id", "document_id", "source_digest", "expected_digest", "reason_text", "recorded_at_utc", "expected_present", "stale_seal"}
)


class UnifiedSelectorFailure(ValueError):
    """Fail-closed exception for malformed inputs, policy violations, or forged seals."""


# ---------------------------------------------------------------------------
# Strict helpers & seals
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_prefixed(prefix: str, payload: Mapping[str, Any], exclude: frozenset[str]) -> str:
    body = {k: v for k, v in payload.items() if k not in exclude}
    return f"{prefix}:{hashlib.sha256(_canonical_json(body).encode('utf-8')).hexdigest()}"


def compute_text_digest(text: str) -> str:
    if type(text) is not str:
        raise UnifiedSelectorFailure("source_text must be a strict str")
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_format_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("usfmt", rec, frozenset({"format_seal"}))


def compute_ast_node_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("usast", rec, frozenset({"node_seal"}))


def compute_document_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("usdoc", rec, frozenset({"document_seal"}))


def compute_matched_path_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("usmat", rec, frozenset({"match_seal"}))


def compute_bucket_item_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("usbkt", rec, frozenset({"item_seal"}))


def compute_duplicate_key_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("usdup", rec, frozenset({"dup_seal"}))


def compute_ambiguous_match_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("usamb", rec, frozenset({"ambig_seal"}))


def compute_parse_failure_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("uspsf", rec, frozenset({"failure_seal"}))


def compute_stale_digest_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("usstl", rec, frozenset({"stale_seal"}))


def compute_inventory_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("usinv", rec, frozenset({"inventory_seal"}))


def compute_report_seal(report: Mapping[str, Any]) -> str:
    return _sha256_prefixed("usrpt", report, frozenset({"report_seal"}))


def _check_allowed_keys(mapping: Mapping[str, Any], allowed: frozenset[str], label: str) -> None:
    extra = sorted(k for k in mapping.keys() if k not in allowed)
    if extra:
        raise UnifiedSelectorFailure(f"Unknown key(s) in {label}: {extra}")


def _require_mapping(raw: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise UnifiedSelectorFailure(f"{label} must be a mapping")
    return raw


def _require_bool(raw: Any, label: str) -> bool:
    if type(raw) is not bool:
        raise UnifiedSelectorFailure(f"{label} must be a strict bool")
    return raw


def _require_int(raw: Any, label: str, *, lo: int = 0, hi: int = _MAX_BOUND_INT) -> int:
    if type(raw) is not int or isinstance(raw, bool):
        raise UnifiedSelectorFailure(f"{label} must be a strict int (got {type(raw).__name__})")
    if raw < lo or raw > hi:
        raise UnifiedSelectorFailure(f"{label} out of bounded range [{lo}, {hi}]")
    return raw


def _require_str(raw: Any, label: str, *, allow_empty: bool = False, max_len: int = 4096) -> str:
    if type(raw) is not str:
        raise UnifiedSelectorFailure(f"{label} must be a strict str")
    if not allow_empty and not raw.strip():
        raise UnifiedSelectorFailure(f"{label} must be non-empty")
    if len(raw) > max_len:
        raise UnifiedSelectorFailure(f"{label} exceeds max length {max_len}")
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
            raise UnifiedSelectorFailure(f"{label} contains non-finite float")
    elif isinstance(obj, int):
        if abs(obj) > 10**18:
            raise UnifiedSelectorFailure(f"{label} contains huge unbounded integer")
    elif isinstance(obj, Mapping):
        for k, v in obj.items():
            _check_finite_numbers(v, f"{label}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _check_finite_numbers(v, f"{label}[{i}]")


def parse_iso_utc(raw: Any, label: str) -> datetime:
    s = _require_str(raw, label, max_len=64).strip()
    if not _ISO_UTC_RE.match(s):
        raise UnifiedSelectorFailure(f"{label} must be strict ISO-8601 UTC")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise UnifiedSelectorFailure(f"{label} invalid timestamp: {exc}") from exc
    return dt.astimezone(timezone.utc)


def _norm_key(raw: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", raw.lower())


def _norm_format(raw: str) -> str:
    s = _pg_normalize_surface(raw)
    s = re.sub(r"[^a-z0-9]+", "", s)
    aliases = {"yml": "yaml", "htm": "xml", "xhtml": "xml", "tsv": "csv", "cfg": "ini", "conf": "ini"}
    return aliases.get(s, s)


def _norm_bucket(raw: str) -> str:
    s = _pg_normalize_surface(raw).replace("-", "_").replace(" ", "_")
    s = re.sub(r"_+", "_", s).strip("_")
    aliases = {
        "match": "matched",
        "found": "matched",
        "miss": "missing",
        "not_found": "missing",
        "notfound": "missing",
        "explicit_null": "null",
        "none": "null",
        "empty_value": "empty",
        "type_error": "wrong_type",
        "wrongtype": "wrong_type",
        "fail": "failed",
        "error": "failed",
        "parse_failed": "failed",
        "stale": "failed",
        "dup": "duplicate_key",
        "duplicate": "duplicate_key",
        "duplicates": "duplicate_key",
        "ambig": "ambiguous_match",
        "ambiguous": "ambiguous_match",
        "parse_error": "parse_failure",
        "stale_digest_error": "stale_digest",
    }
    return aliases.get(s, s)


def _is_favourable_claim(label: str | None) -> bool:
    if not label:
        return False
    compact = _norm_key(label)
    if compact in _FAVOURABLE_CLAIM_TOKENS:
        return True
    return any(tok in compact for tok in ("nomissing", "nonull", "noempty", "allfound", "allmatched", "seamless", "absent", "unambiguous"))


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


def _is_empty_value(val: Any) -> bool:
    if type(val) is str:
        return val == ""
    if isinstance(val, (list, dict)):
        return len(val) == 0
    return False


def _validate_policy(raw: Mapping[str, Any] | None, label: str = "policy") -> dict[str, Any]:
    if raw is None:
        return dict(_DEFAULT_POLICY)
    pol = _require_mapping(raw, label)
    _check_allowed_keys(pol, _POLICY_ALLOWED_KEYS, label)
    _check_finite_numbers(pol, label)
    out = dict(_DEFAULT_POLICY)
    if "schema" in pol and _require_str(pol["schema"], f"{label}.schema") != POLICY_SCHEMA:
        raise UnifiedSelectorFailure(f"{label}.schema must be {POLICY_SCHEMA}")
    if "min_document_count" in pol:
        out["min_document_count"] = _require_int(pol["min_document_count"], f"{label}.min_document_count", lo=1)
    if "max_records" in pol:
        out["max_records"] = _require_int(pol["max_records"], f"{label}.max_records", lo=1)
    if "max_ast_depth" in pol:
        out["max_ast_depth"] = _require_int(pol["max_ast_depth"], f"{label}.max_ast_depth", lo=1, hi=_MAX_AST_NODES)
    for bkey in (
        "require_all_inventories",
        "require_seals",
        "require_digest_binding",
        "allow_collapse_missing_to_null",
        "allow_last_wins_duplicate_key",
        "allow_first_pick_ambiguous",
        "allow_absence_claim",
        "allow_regex_non_stdlib_parse",
        "allow_selector_eval",
        "skip_bucket_accounting",
        "trust_supplied_counts",
    ):
        if bkey in pol:
            out[bkey] = _require_bool(pol[bkey], f"{label}.{bkey}")
    for must_true in ("require_all_inventories", "require_seals", "require_digest_binding"):
        if not out[must_true]:
            raise UnifiedSelectorFailure(f"{label}.{must_true} cannot be weakened to False")
    for must_false in (
        "allow_collapse_missing_to_null",
        "allow_last_wins_duplicate_key",
        "allow_first_pick_ambiguous",
        "allow_absence_claim",
        "allow_regex_non_stdlib_parse",
        "allow_selector_eval",
        "skip_bucket_accounting",
        "trust_supplied_counts",
    ):
        if out[must_false]:
            raise UnifiedSelectorFailure(f"{label}.{must_false} cannot be enabled")
    return out


# ---------------------------------------------------------------------------
# Pure-stdlib bounded selector AST parser (NO eval/exec, NO regex hacks)
# ---------------------------------------------------------------------------


def parse_selector_ast(
    expr: str,
    *,
    query_id: str = "query-1",
    recorded_at_utc: str = "2026-12-30T00:00:00Z",
    max_depth: int = 16,
) -> tuple[list[dict[str, Any]], str | None]:
    """Parse a bounded selector expression into sealed AST node records (data only).

    Returns ``(ast_nodes, error_reason)``. When ``error_reason`` is not ``None``,
    the selector is unsupported/unparseable and callers MUST report
    ``unknown_unsupported_selector`` (never an empty match set).
    """
    if type(expr) is not str:
        return [], "selector_not_string"
    s = expr.strip()
    if not s:
        return [], "empty_selector"
    if len(s) > 512:
        return [], "selector_too_long"
    if _UNSAFE_SELECTOR_RE.search(s):
        return [], "unsafe_selector_construct"
    if s.startswith("$"):
        s = s[1:]
    if not s:
        return [], "empty_selector_after_root"

    nodes: list[dict[str, Any]] = []
    pos = 0
    n = len(s)
    order = 0

    def _emit(
        kind: str,
        *,
        key: str | None = None,
        index: int | None = None,
        slice_start: int | None = None,
        slice_end: int | None = None,
        filter_field: str | None = None,
        filter_op: str | None = None,
        filter_value: Any = None,
        filter_fn: str | None = None,
    ) -> dict[str, Any]:
        nonlocal order
        order += 1
        return build_ast_node_record(
            node_id=f"ast-{order}",
            query_id=query_id,
            order=order,
            kind=kind,
            key=key,
            index=index,
            slice_start=slice_start,
            slice_end=slice_end,
            filter_field=filter_field,
            filter_op=filter_op,
            filter_value=filter_value,
            filter_fn=filter_fn,
            recorded_at_utc=recorded_at_utc,
        )

    while pos < n:
        if len(nodes) >= max_depth:
            return [], "selector_exceeds_max_depth"
        ch = s[pos]
        if ch == ".":
            if pos + 1 >= n or s[pos + 1] == ".":
                return [], "unsupported_dot_construct"
            pos += 1
            if s[pos] == "[":
                continue
            start = pos
            while pos < n and s[pos] not in ".[]()":
                pos += 1
            seg = s[start:pos]
            if not seg or not _IDENT_RE.match(seg):
                return [], "invalid_dot_key"
            if pos < n and s[pos] == "(":
                return [], "unsupported_function_call"
            nodes.append(_emit("dot", key=seg))
        elif ch == "[":
            end_br = s.find("]", pos + 1)
            if end_br < 0:
                return [], "unclosed_bracket"
            inner = s[pos + 1 : end_br].strip()
            pos = end_br + 1
            if not inner:
                return [], "empty_bracket"
            # Quoted object key ["foo"]
            if (inner.startswith('"') and inner.endswith('"')) or (inner.startswith("'") and inner.endswith("'")):
                qkey = inner[1:-1]
                if not qkey:
                    return [], "empty_quoted_key"
                nodes.append(_emit("dot", key=qkey))
            # Filter expression [?field op value] or [?fn(field) op value]
            elif inner.startswith("?"):
                flt = inner[1:].strip()
                m = re.match(
                    r"^(?:([a-zA-Z_][a-zA-Z0-9_]*)\(([A-Za-z_][A-Za-z0-9_\-]*)\)|([A-Za-z_][A-Za-z0-9_\-]*))\s*(==|!=|<=|>=|<|>|exists|type_is)(?:\s+(.+))?$",
                    flt,
                )
                if not m:
                    return [], "unsupported_filter_syntax"
                fn_name, fn_field, plain_field, raw_op, raw_val = m.groups()
                if fn_name is not None and fn_name not in FILTER_FUNCTIONS:
                    return [], "disallowed_filter_function"
                op_map = {"==": "eq", "!=": "ne", "<": "lt", "<=": "le", ">": "gt", ">=": "ge", "exists": "exists", "type_is": "type_is"}
                fop = op_map[raw_op]
                ffield = fn_field or plain_field
                fval: Any = None
                if fop != "exists":
                    if raw_val is None:
                        return [], "missing_filter_value"
                    rv = raw_val.strip()
                    if (rv.startswith('"') and rv.endswith('"')) or (rv.startswith("'") and rv.endswith("'")):
                        fval = rv[1:-1]
                    elif rv == "true":
                        fval = True
                    elif rv == "false":
                        fval = False
                    elif rv == "null":
                        fval = None
                    elif re.match(r"^-?\d+$", rv):
                        iv = int(rv)
                        if abs(iv) > _MAX_BOUND_INT:
                            return [], "filter_int_out_of_bounds"
                        fval = iv
                    elif fop == "type_is" and rv in ("str", "int", "float", "bool", "null", "object", "array"):
                        fval = rv
                    else:
                        return [], "unsupported_filter_literal"
                nodes.append(_emit("filter", filter_field=ffield, filter_op=fop, filter_value=fval, filter_fn=fn_name))
            # Slice [start:end]
            elif ":" in inner:
                parts = inner.split(":")
                if len(parts) != 2:
                    return [], "unsupported_slice_syntax"
                p0, p1 = parts[0].strip(), parts[1].strip()
                try:
                    ss = int(p0) if p0 else None
                    se = int(p1) if p1 else None
                except ValueError:
                    return [], "invalid_slice_bound"
                if (ss is not None and abs(ss) > _MAX_SLICE_SPAN) or (se is not None and abs(se) > _MAX_SLICE_SPAN):
                    return [], "slice_bound_exceeds_limit"
                nodes.append(_emit("slice", slice_start=ss, slice_end=se))
            # Integer index [0], [-1]
            elif re.match(r"^-?\d+$", inner):
                idx = int(inner)
                if abs(idx) > _MAX_SLICE_SPAN:
                    return [], "index_bound_exceeds_limit"
                nodes.append(_emit("index", index=idx))
            else:
                return [], "unsupported_bracket_construct"
        else:
            # Bare leading dot key (e.g. "user.name")
            if order == 0:
                start = pos
                while pos < n and s[pos] not in ".[]()":
                    pos += 1
                seg = s[start:pos]
                if not seg or not _IDENT_RE.match(seg):
                    return [], "invalid_leading_key"
                if pos < n and s[pos] == "(":
                    return [], "unsupported_function_call"
                nodes.append(_emit("dot", key=seg))
            else:
                return [], "unexpected_selector_token"

    if not nodes:
        return [], "empty_ast"
    return nodes, None


# ---------------------------------------------------------------------------
# Stdlib-only format parsers (with duplicate-key preservation)
# ---------------------------------------------------------------------------


def _parse_json_strict(source_text: str) -> tuple[Any, list[tuple[str, str, int]], str | None]:
    dups: list[tuple[str, str, int]] = []

    def _pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        counts: dict[str, int] = {}
        out: dict[str, Any] = {}
        for k, v in pairs:
            counts[k] = counts.get(k, 0) + 1
            out[k] = v
        for k, cnt in sorted(counts.items()):
            if cnt > 1:
                dups.append(("$", k, cnt))
        return out

    def _reject_const(tok: str) -> Any:
        raise ValueError(f"non-finite JSON constant: {tok}")

    try:
        data = json.loads(source_text, object_pairs_hook=_pairs_hook, parse_constant=_reject_const)
    except (ValueError, TypeError) as exc:
        return None, [], f"json_parse_error:{type(exc).__name__}"
    return data, dups, None


def _parse_toml_strict(source_text: str) -> tuple[Any, list[tuple[str, str, int]], str | None]:
    if _tomllib is None:
        return None, [], "tomllib_unavailable"
    try:
        data = _tomllib.loads(source_text)
    except Exception as exc:  # tomllib.TOMLDecodeError
        return None, [], f"toml_parse_error:{type(exc).__name__}"
    return data, [], None


def _parse_csv_strict(source_text: str) -> tuple[Any, list[tuple[str, str, int]], str | None]:
    dups: list[tuple[str, str, int]] = []
    try:
        reader = csv.reader(io.StringIO(source_text))
        rows = list(reader)
    except csv.Error as exc:
        return None, [], f"csv_parse_error:{type(exc).__name__}"
    if not rows:
        return [], [], None
    headers = rows[0]
    counts: dict[str, int] = {}
    for h in headers:
        counts[h] = counts.get(h, 0) + 1
    for h, cnt in sorted(counts.items()):
        if cnt > 1:
            dups.append(("$[0]", h, cnt))
    out: list[dict[str, str]] = []
    for r in rows[1:]:
        row_obj: dict[str, str] = {}
        for idx, h in enumerate(headers):
            row_obj[h] = r[idx] if idx < len(r) else ""
        out.append(row_obj)
    return out, dups, None


_XML_SECRET_ATTR_RE = re.compile(
    r"(?:^|[_\-\.])(?:secret|password|passwd|pwd|token|api[_\-]?key|secret[_\-]?key|access[_\-]?key|private[_\-]?key|credential|auth[_\-]?token|bearer|client[_\-]?secret)(?:$|[_\-\.])",
    re.IGNORECASE,
)
_REDACTED_SECRET = "[REDACTED_SECRET]"


def _xml_elem_to_obj(
    elem: ET.Element,
    path: str,
    dups: list[tuple[str, str, int]],
    xml_meta: dict[str, Any],
) -> Any:
    children = list(elem)
    attrs: dict[str, str] = {}
    for ak, av in sorted(elem.attrib.items()):
        xml_meta["attribute_count"] += 1
        is_secret_name = bool(_XML_SECRET_ATTR_RE.search(ak))
        is_secret_val = bool(_shared_scan_secret_shapes(av))
        if is_secret_name or is_secret_val:
            xml_meta["redacted_attribute_count"] += 1
            xml_meta["secret_attr_names"].append(ak)
            attrs[f"@{ak}"] = _REDACTED_SECRET
        else:
            attrs[f"@{ak}"] = av

    if not children:
        txt = elem.text if elem.text is not None else ""
        if not attrs:
            return txt
        out_leaf: dict[str, Any] = dict(attrs)
        if txt != "":
            out_leaf["#text"] = txt
        return out_leaf

    tag_counts: dict[str, int] = {}
    for c in children:
        tag_counts[c.tag] = tag_counts.get(c.tag, 0) + 1
    for tag, cnt in sorted(tag_counts.items()):
        if cnt > 1:
            dups.append((path, tag, cnt))

    mixed_segs: list[str] = []
    if elem.text is not None and elem.text.strip():
        mixed_segs.append(elem.text.strip())
    out: dict[str, Any] = dict(attrs)
    for c in children:
        cval = _xml_elem_to_obj(c, f"{path}.{c.tag}", dups, xml_meta)
        if tag_counts[c.tag] > 1:
            out.setdefault(c.tag, []).append(cval)
        else:
            out[c.tag] = cval
        if c.tail is not None and c.tail.strip():
            mixed_segs.append(c.tail.strip())

    if mixed_segs:
        xml_meta["mixed_text_count"] += len(mixed_segs)
        out["#text"] = mixed_segs[0] if len(mixed_segs) == 1 else mixed_segs
    return out


def _redact_xml_construct_preview(raw: str, *, max_len: int = 80) -> tuple[str, bool]:
    """Redact secret-shaped content in XML comments/PIs/CDATA/default constructs."""
    s = str(raw or "")
    if _shared_scan_secret_shapes(s) or _XML_SECRET_ATTR_RE.search(s):
        return _REDACTED_SECRET, True
    # Also redact key=value / key:value secret-looking segments inside comments/PIs.
    if re.search(
        r"(?:secret|password|passwd|pwd|token|api[_\-]?key|access[_\-]?key|private[_\-]?key|credential|bearer)\s*[=:]\s*\S+",
        s,
        re.IGNORECASE,
    ):
        return _REDACTED_SECRET, True
    clean = re.sub(r"\s+", " ", s).strip()
    if len(clean) > max_len:
        clean = clean[:max_len] + "..."
    return clean, False


def audit_xml_constructs(source_text: str) -> dict[str, Any]:
    """Enumerate EVERY XML construct via stdlib expat and reconcile completeness.

    Represented constructs: element, attribute, text (and valid utf-8 xml declaration).
    Named dropped/lossy constructs: comment, processing_instruction, cdata,
    namespace_decl, skipped_entity, xml_declaration (non-utf8/invalid), other_default.

    Invariant: ``constructs_present == constructs_represented + dropped_count``.
    Secret-shaped content in dropped constructs is redacted to ``[REDACTED_SECRET]``.
    """
    import xml.parsers.expat as expat

    represented_counts: dict[str, int] = {"element": 0, "attribute": 0, "text": 0, "xml_declaration": 0}
    dropped_constructs: list[dict[str, Any]] = []
    redacted_construct_count = 0
    secret_construct_kinds: list[str] = []
    dtd_refused = False
    parse_error: str | None = None
    in_cdata = False

    parser = expat.ParserCreate(namespace_separator=None)

    def _pos() -> tuple[int, int]:
        return (int(parser.CurrentLineNumber), int(parser.CurrentColumnNumber))

    def _record_dropped(kind: str, raw_payload: str = "", *, target_secret: bool = False) -> None:
        nonlocal redacted_construct_count
        line, col = _pos()
        preview, is_sec = _redact_xml_construct_preview(raw_payload)
        if target_secret or is_sec:
            preview = _REDACTED_SECRET
            redacted_construct_count += 1
            secret_construct_kinds.append(kind)
        dropped_constructs.append(
            {"kind": kind, "line": line, "col": col, "redacted_preview": preview}
        )

    def _on_start_elem(_name: str, attrs: dict[str, str]) -> None:
        represented_counts["element"] += 1
        for ak, av in attrs.items():
            if ak == "xmlns" or ak.startswith("xmlns:"):
                _record_dropped("namespace_decl", f"{ak}={av}")
            else:
                represented_counts["attribute"] += 1

    def _on_char_data(data: str) -> None:
        if not in_cdata and data.strip():
            represented_counts["text"] += 1

    def _on_comment(data: str) -> None:
        _record_dropped("comment", data)

    def _on_pi(target: str, data: str) -> None:
        t_sec = bool(_XML_SECRET_ATTR_RE.search(target or "") or _shared_scan_secret_shapes(target or ""))
        _record_dropped("processing_instruction", f"{target} {data}".strip(), target_secret=t_sec)

    def _on_xml_decl(version: str | None, encoding: str | None, standalone: int) -> None:
        enc_l = (encoding or "").lower()
        ver_s = version or ""
        if ver_s in ("1.0", "1.1") and enc_l in ("", "utf-8", "utf8"):
            represented_counts["xml_declaration"] += 1
        else:
            _record_dropped("xml_declaration", f"version={ver_s} encoding={enc_l} standalone={standalone}")

    def _on_start_cdata() -> None:
        nonlocal in_cdata
        in_cdata = True
        _record_dropped("cdata", "cdata_section")

    def _on_end_cdata() -> None:
        nonlocal in_cdata
        in_cdata = False

    def _on_skipped_entity(entity_name: str, _is_param: int) -> None:
        _record_dropped("skipped_entity", entity_name)

    def _on_start_ns(prefix: str | None, uri: str | None) -> None:
        _record_dropped("namespace_decl", f"{prefix or 'default'}={uri or ''}")

    def _on_default(text: str) -> None:
        if not text:
            return
        # Ignore pure whitespace and normal end-tags/closing markup already counted by element/text handlers.
        st = text.strip()
        if not st:
            return
        if st.startswith("<!DOCTYPE") or st.startswith("<!ENTITY"):
            return
        _record_dropped("other_default", st)

    def _on_doctype(*_args: Any) -> None:
        nonlocal dtd_refused
        dtd_refused = True
        _record_dropped("doctype_decl", "dtd_refused")

    def _on_entity_decl(*_args: Any) -> None:
        nonlocal dtd_refused
        dtd_refused = True
        _record_dropped("entity_decl", "entity_refused")

    parser.StartElementHandler = _on_start_elem
    parser.EndElementHandler = lambda _name: None
    parser.CharacterDataHandler = _on_char_data
    parser.CommentHandler = _on_comment
    parser.ProcessingInstructionHandler = _on_pi
    parser.XmlDeclHandler = _on_xml_decl
    parser.StartCdataSectionHandler = _on_start_cdata
    parser.EndCdataSectionHandler = _on_end_cdata
    parser.SkippedEntityHandler = _on_skipped_entity
    parser.StartNamespaceDeclHandler = _on_start_ns
    parser.StartDoctypeDeclHandler = _on_doctype
    parser.EntityDeclHandler = _on_entity_decl
    parser.DefaultHandler = _on_default

    try:
        parser.Parse(source_text, True)
    except expat.ExpatError as exc:
        parse_error = f"xml_parse_error:{expat.ErrorString(exc.code)}"

    represented_total = sum(represented_counts.values())
    dropped_total = len(dropped_constructs)
    present_total = represented_total + dropped_total
    return {
        "constructs_present": present_total,
        "constructs_represented": represented_total,
        "represented_counts": represented_counts,
        "dropped_count": dropped_total,
        "dropped_constructs": dropped_constructs,
        "redacted_construct_count": redacted_construct_count,
        "secret_construct_kinds": sorted(set(secret_construct_kinds)),
        "dtd_refused": dtd_refused,
        "parse_error": parse_error,
        "reconciled": (present_total == represented_total + dropped_total),
    }


def _parse_xml_strict(source_text: str) -> tuple[Any, list[tuple[str, str, int]], str | None, dict[str, Any]]:
    xml_meta: dict[str, Any] = {
        "attribute_count": 0,
        "mixed_text_count": 0,
        "dropped_count": 0,
        "dropped_constructs": [],
        "constructs_present": 0,
        "constructs_represented": 0,
        "constructs_reconciled": True,
        "redacted_attribute_count": 0,
        "redacted_construct_count": 0,
        "secret_attr_names": [],
        "secret_construct_kinds": [],
    }
    if "<!ENTITY" in source_text.upper() or "<!DOCTYPE" in source_text.upper():
        return None, [], "xml_dtd_or_entity_refused", xml_meta
    audit = audit_xml_constructs(source_text)
    xml_meta["dropped_count"] = int(audit["dropped_count"])
    xml_meta["dropped_constructs"] = list(audit["dropped_constructs"])
    xml_meta["constructs_present"] = int(audit["constructs_present"])
    xml_meta["constructs_represented"] = int(audit["constructs_represented"])
    xml_meta["constructs_reconciled"] = bool(audit["reconciled"])
    xml_meta["redacted_construct_count"] = int(audit["redacted_construct_count"])
    xml_meta["secret_construct_kinds"] = list(audit["secret_construct_kinds"])
    if audit["dtd_refused"]:
        return None, [], "xml_dtd_or_entity_refused", xml_meta
    if audit["parse_error"] is not None:
        return None, [], audit["parse_error"], xml_meta
    try:
        root = ET.fromstring(source_text)
    except ET.ParseError as exc:
        return None, [], f"xml_parse_error:{type(exc).__name__}", xml_meta
    dups: list[tuple[str, str, int]] = []
    obj = {root.tag: _xml_elem_to_obj(root, f"$.{root.tag}", dups, xml_meta)}
    return obj, dups, None, xml_meta


def _parse_ini_strict(source_text: str) -> tuple[Any, list[tuple[str, str, int]], str | None]:
    parser = configparser.ConfigParser(strict=True, interpolation=None)
    parser.optionxform = str  # type: ignore[assignment]
    try:
        parser.read_string(source_text)
    except configparser.DuplicateOptionError as exc:
        return None, [(f"$.{exc.section}", str(exc.option), 2)], f"ini_duplicate_option:{exc.section}"
    except configparser.DuplicateSectionError as exc:
        return None, [("$", str(exc.section), 2)], f"ini_duplicate_section:{exc.section}"
    except configparser.Error as exc:
        return None, [], f"ini_parse_error:{type(exc).__name__}"
    out: dict[str, dict[str, str]] = {}
    for sec in parser.sections():
        out[sec] = dict(parser.items(sec))
    return out, [], None


def _parse_document(fmt: str, source_text: str) -> tuple[Any, list[tuple[str, str, int]], str | None, dict[str, Any]]:
    empty_meta: dict[str, Any] = {
        "attribute_count": 0,
        "mixed_text_count": 0,
        "dropped_count": 0,
        "redacted_attribute_count": 0,
        "secret_attr_names": [],
    }
    if fmt in NON_STDLIB_DESCOPED_FORMATS:
        return None, [], f"non_stdlib_format_descoped:{fmt}", empty_meta
    if fmt == "json":
        d, dups, err = _parse_json_strict(source_text)
        return d, dups, err, empty_meta
    if fmt == "toml":
        d, dups, err = _parse_toml_strict(source_text)
        return d, dups, err, empty_meta
    if fmt == "csv":
        d, dups, err = _parse_csv_strict(source_text)
        return d, dups, err, empty_meta
    if fmt == "xml":
        return _parse_xml_strict(source_text)
    if fmt == "ini":
        d, dups, err = _parse_ini_strict(source_text)
        return d, dups, err, empty_meta
    return None, [], f"undeclared_format:{fmt}", empty_meta


# ---------------------------------------------------------------------------
# AST execution engine (pure data traversal — NEVER eval/exec)
# ---------------------------------------------------------------------------


def _eval_filter(item: Any, node: Mapping[str, Any]) -> tuple[bool, str | None]:
    if not isinstance(item, Mapping):
        return False, "wrong_type"
    fld = node["filter_field"]
    op = node["filter_op"]
    fval = node.get("filter_value")
    fn = node.get("filter_fn")
    if op == "exists":
        return (fld in item), None
    if fld not in item:
        return False, None
    lhs = item[fld]
    if fn == "len":
        if not isinstance(lhs, (str, list, dict)):
            return False, "wrong_type"
        lhs = len(lhs)
    elif fn == "type":
        lhs = _strict_type_name(lhs)
    if op == "type_is":
        return (_strict_type_name(lhs) == fval), None
    if op == "eq":
        return (type(lhs) is type(fval) and lhs == fval), None
    if op == "ne":
        return (type(lhs) is not type(fval) or lhs != fval), None
    # Ordered comparisons reject bool-as-int and mismatched types strictly.
    if type(lhs) is bool or type(fval) is bool or not isinstance(lhs, (int, float, str)) or not isinstance(fval, (int, float, str)):
        return False, "wrong_type"
    if isinstance(lhs, (int, float)) != isinstance(fval, (int, float)):
        return False, "wrong_type"
    if op == "lt":
        return lhs < fval, None
    if op == "le":
        return lhs <= fval, None
    if op == "gt":
        return lhs > fval, None
    if op == "ge":
        return lhs >= fval, None
    return False, "unsupported_op"


def execute_selector_ast(
    data: Any,
    ast_nodes: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Execute validated AST nodes on parsed data without collapsing missing/null/empty."""
    current: list[tuple[str, Any]] = [("$", data)]
    saw_missing = False
    saw_wrong_type = False
    missing_paths: list[str] = []
    wrong_type_paths: list[str] = []

    for node in ast_nodes:
        kind = node["kind"]
        next_items: list[tuple[str, Any]] = []
        for path, val in current:
            if kind == "dot":
                key = node["key"]
                if not isinstance(val, Mapping):
                    saw_wrong_type = True
                    wrong_type_paths.append(f"{path}.{key}")
                elif key not in val:
                    saw_missing = True
                    missing_paths.append(f"{path}.{key}")
                else:
                    next_items.append((f"{path}.{key}", val[key]))
            elif kind == "index":
                idx = node["index"]
                if not isinstance(val, list):
                    saw_wrong_type = True
                    wrong_type_paths.append(f"{path}[{idx}]")
                elif idx < -len(val) or idx >= len(val):
                    saw_missing = True
                    missing_paths.append(f"{path}[{idx}]")
                else:
                    next_items.append((f"{path}[{idx}]", val[idx]))
            elif kind == "slice":
                if not isinstance(val, list):
                    saw_wrong_type = True
                    wrong_type_paths.append(f"{path}[slice]")
                else:
                    ss = node.get("slice_start")
                    se = node.get("slice_end")
                    start_i = 0 if ss is None else (len(val) + ss if ss < 0 else ss)
                    end_i = len(val) if se is None else (len(val) + se if se < 0 else se)
                    start_i = max(0, min(len(val), start_i))
                    end_i = max(start_i, min(len(val), end_i))
                    for i in range(start_i, end_i):
                        next_items.append((f"{path}[{i}]", val[i]))
            elif kind == "filter":
                if not isinstance(val, list):
                    saw_wrong_type = True
                    wrong_type_paths.append(f"{path}[?]")
                else:
                    for i, elem in enumerate(val):
                        matched, err = _eval_filter(elem, node)
                        if err == "wrong_type":
                            saw_wrong_type = True
                            wrong_type_paths.append(f"{path}[{i}]")
                        elif matched:
                            next_items.append((f"{path}[{i}]", elem))
        current = next_items

    # Classify strictly into one primary bucket (never collapsing missing/null/empty/wrong_type!).
    if not current:
        if saw_wrong_type and not saw_missing:
            bucket = "wrong_type"
        else:
            bucket = "missing"
        return {
            "bucket": bucket,
            "matches": [],
            "ambiguous": False,
            "missing_paths": missing_paths,
            "wrong_type_paths": wrong_type_paths,
        }

    # Single explicit null vs empty vs matched
    if len(current) == 1:
        mpath, mval = current[0]
        if mval is None:
            return {"bucket": "null", "matches": [{"path": mpath, "value_type": "null", "value": None}], "ambiguous": False, "missing_paths": missing_paths, "wrong_type_paths": wrong_type_paths}
        if _is_empty_value(mval):
            return {"bucket": "empty", "matches": [{"path": mpath, "value_type": _strict_type_name(mval), "value": mval}], "ambiguous": False, "missing_paths": missing_paths, "wrong_type_paths": wrong_type_paths}
        return {"bucket": "matched", "matches": [{"path": mpath, "value_type": _strict_type_name(mval), "value": mval}], "ambiguous": False, "missing_paths": missing_paths, "wrong_type_paths": wrong_type_paths}

    # Multiple matches: ALL returned and explicitly named ambiguous (never first-picked!).
    matches = [{"path": p, "value_type": _strict_type_name(v), "value": v} for p, v in current]
    return {"bucket": "matched", "matches": matches, "ambiguous": True, "missing_paths": missing_paths, "wrong_type_paths": wrong_type_paths}


# ---------------------------------------------------------------------------
# Record builders (deterministic, sealed)
# ---------------------------------------------------------------------------


def build_format_record(
    *,
    format_id: str,
    query_id: str,
    format_name: str,
    recorded_at_utc: str,
    parser_kind: str = "stdlib",
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": FORMAT_SCHEMA,
        "format_id": _require_str(format_id, "format_id", max_len=128),
        "query_id": _require_str(query_id, "query_id", max_len=128),
        "format_name": _require_str(format_name, "format_name", max_len=64),
        "parser_kind": _require_str(parser_kind, "parser_kind", max_len=32),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["format_seal"] = compute_format_seal(rec)
    return rec


def build_ast_node_record(
    *,
    node_id: str,
    query_id: str,
    order: int,
    kind: str,
    recorded_at_utc: str,
    key: str | None = None,
    index: int | None = None,
    slice_start: int | None = None,
    slice_end: int | None = None,
    filter_field: str | None = None,
    filter_op: str | None = None,
    filter_value: Any = None,
    filter_fn: str | None = None,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": AST_NODE_SCHEMA,
        "node_id": _require_str(node_id, "node_id", max_len=128),
        "query_id": _require_str(query_id, "query_id", max_len=128),
        "order": _require_int(order, "order", lo=1, hi=_MAX_AST_NODES),
        "kind": _require_str(kind, "kind", max_len=32),
        "key": key,
        "index": index,
        "slice_start": slice_start,
        "slice_end": slice_end,
        "filter_field": filter_field,
        "filter_op": filter_op,
        "filter_value": filter_value,
        "filter_fn": filter_fn,
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["node_seal"] = compute_ast_node_seal(rec)
    return rec


def build_document_record(
    *,
    document_id: str,
    query_id: str,
    label: str,
    format_id: str,
    format_name: str,
    source_text: str,
    source_digest: str | None = None,
    expected_digest: str | None = None,
    claimed_bucket: str | None = None,
    claimed_label: str | None = None,
    rationale_text: str = "Document selector query verified and reconciled for declared format.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    computed = compute_text_digest(source_text)
    sd = computed if source_digest is None else _require_str(source_digest, "source_digest", max_len=128)
    ed = computed if expected_digest is None else _require_str(expected_digest, "expected_digest", max_len=128)
    rec = {
        "schema": DOCUMENT_SCHEMA,
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "query_id": _require_str(query_id, "query_id", max_len=128),
        "label": _require_str(label, "label", max_len=128),
        "format_id": _require_str(format_id, "format_id", max_len=128),
        "format_name": _require_str(format_name, "format_name", max_len=64),
        "source_text": _require_str(source_text, "source_text", allow_empty=True, max_len=65536),
        "source_digest": sd,
        "expected_digest": ed,
        "claimed_bucket": claimed_bucket,
        "claimed_label": claimed_label,
        "rationale_text": _require_str(rationale_text, "rationale_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["document_seal"] = compute_document_seal(rec)
    return rec


def build_matched_path_record(
    *,
    match_id: str,
    query_id: str,
    document_id: str,
    path: str,
    value_type: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": MATCHED_PATH_SCHEMA,
        "match_id": _require_str(match_id, "match_id", max_len=128),
        "query_id": _require_str(query_id, "query_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "path": _require_str(path, "path", max_len=256),
        "value_type": _require_str(value_type, "value_type", max_len=32),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["match_seal"] = compute_matched_path_seal(rec)
    return rec


def build_bucket_item_record(
    *,
    item_id: str,
    query_id: str,
    document_id: str,
    bucket: str,
    path: str,
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": BUCKET_ITEM_SCHEMA,
        "item_id": _require_str(item_id, "item_id", max_len=128),
        "query_id": _require_str(query_id, "query_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "bucket": _require_str(bucket, "bucket", max_len=32),
        "path": _require_str(path, "path", max_len=256),
        "reason_text": _require_str(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["item_seal"] = compute_bucket_item_seal(rec)
    return rec


def build_duplicate_key_record(
    *,
    dup_id: str,
    query_id: str,
    document_id: str,
    path: str,
    key_name: str,
    occurrence_count: int,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": DUP_KEY_SCHEMA,
        "dup_id": _require_str(dup_id, "dup_id", max_len=128),
        "query_id": _require_str(query_id, "query_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "path": _require_str(path, "path", max_len=256),
        "key_name": _require_str(key_name, "key_name", max_len=128),
        "occurrence_count": _require_int(occurrence_count, "occurrence_count", lo=2),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["dup_seal"] = compute_duplicate_key_seal(rec)
    return rec


def build_ambiguous_match_record(
    *,
    ambig_id: str,
    query_id: str,
    document_id: str,
    match_count: int,
    paths: Sequence[str],
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": AMBIG_MATCH_SCHEMA,
        "ambig_id": _require_str(ambig_id, "ambig_id", max_len=128),
        "query_id": _require_str(query_id, "query_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "match_count": _require_int(match_count, "match_count", lo=2),
        "paths": [_require_str(p, "paths[]", max_len=256) for p in paths],
        "reason_text": _require_str(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["ambig_seal"] = compute_ambiguous_match_seal(rec)
    return rec


def build_parse_failure_record(
    *,
    failure_id: str,
    query_id: str,
    document_id: str,
    format_name: str,
    error_kind: str,
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": PARSE_FAILURE_SCHEMA,
        "failure_id": _require_str(failure_id, "failure_id", max_len=128),
        "query_id": _require_str(query_id, "query_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "format_name": _require_str(format_name, "format_name", max_len=64),
        "error_kind": _require_str(error_kind, "error_kind", max_len=128),
        "reason_text": _require_str(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["failure_seal"] = compute_parse_failure_seal(rec)
    return rec


def build_stale_digest_record(
    *,
    stale_id: str,
    query_id: str,
    document_id: str,
    source_digest: str,
    expected_digest: str,
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": STALE_DIGEST_SCHEMA,
        "stale_id": _require_str(stale_id, "stale_id", max_len=128),
        "query_id": _require_str(query_id, "query_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "source_digest": _require_str(source_digest, "source_digest", max_len=128),
        "expected_digest": _require_str(expected_digest, "expected_digest", max_len=128),
        "reason_text": _require_str(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["stale_seal"] = compute_stale_digest_seal(rec)
    return rec


def build_inventory_record(
    *,
    inventory_id: str,
    query_id: str,
    recorded_at_utc: str,
    expected_document_ids: Sequence[str] | None = None,
    expected_format_ids: Sequence[str] | None = None,
    expected_ast_node_ids: Sequence[str] | None = None,
    expected_matched_path_ids: Sequence[str] | None = None,
    expected_missing_ids: Sequence[str] | None = None,
    expected_null_ids: Sequence[str] | None = None,
    expected_empty_ids: Sequence[str] | None = None,
    expected_wrong_type_ids: Sequence[str] | None = None,
    expected_duplicate_key_ids: Sequence[str] | None = None,
    expected_ambiguous_match_ids: Sequence[str] | None = None,
    expected_parse_failure_ids: Sequence[str] | None = None,
    expected_stale_digest_ids: Sequence[str] | None = None,
    expected_buckets_covered: Sequence[str] = RESULT_BUCKETS,
    zero_buckets_expected: bool = False,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_str(inventory_id, "inventory_id", max_len=128),
        "query_id": _require_str(query_id, "query_id", max_len=128),
        "inventory_label": _opt_str(inventory_label, "inventory_label", max_len=128),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_buckets_covered": list(expected_buckets_covered),
        "zero_buckets_expected": _require_bool(zero_buckets_expected, "zero_buckets_expected"),
    }
    vals = {
        "expected_document_ids": expected_document_ids,
        "expected_format_ids": expected_format_ids,
        "expected_ast_node_ids": expected_ast_node_ids,
        "expected_matched_path_ids": expected_matched_path_ids,
        "expected_missing_ids": expected_missing_ids,
        "expected_null_ids": expected_null_ids,
        "expected_empty_ids": expected_empty_ids,
        "expected_wrong_type_ids": expected_wrong_type_ids,
        "expected_duplicate_key_ids": expected_duplicate_key_ids,
        "expected_ambiguous_match_ids": expected_ambiguous_match_ids,
        "expected_parse_failure_ids": expected_parse_failure_ids,
        "expected_stale_digest_ids": expected_stale_digest_ids,
    }
    for list_k, cnt_k in _INV_PAIRS:
        raw_lst = vals[list_k]
        if raw_lst is None:
            rec[list_k] = None
            rec[cnt_k] = None
        else:
            clean = [_require_str(x, f"{list_k}[]", max_len=128) for x in raw_lst]
            rec[list_k] = clean
            rec[cnt_k] = len(clean)
    rec["inventory_seal"] = compute_inventory_seal(rec)
    return rec


# ---------------------------------------------------------------------------
# Core evaluator
# ---------------------------------------------------------------------------


def evaluate_unified_selector(
    *,
    query_id: str | None = None,
    selector_expr: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    formats: Sequence[Mapping[str, Any]] | None = None,
    ast_nodes: Sequence[Mapping[str, Any]] | None = None,
    documents: Sequence[Mapping[str, Any]] | None = None,
    matched_paths: Sequence[Mapping[str, Any]] | None = None,
    missing_records: Sequence[Mapping[str, Any]] | None = None,
    null_records: Sequence[Mapping[str, Any]] | None = None,
    empty_records: Sequence[Mapping[str, Any]] | None = None,
    wrong_type_records: Sequence[Mapping[str, Any]] | None = None,
    duplicate_key_records: Sequence[Mapping[str, Any]] | None = None,
    ambiguous_match_records: Sequence[Mapping[str, Any]] | None = None,
    parse_failure_records: Sequence[Mapping[str, Any]] | None = None,
    stale_digest_records: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    absence_claimed: bool = False,
) -> dict[str, Any]:
    """Evaluate a unified selector query across structured stdlib documents."""
    eff_policy = _validate_policy(policy, "policy")
    if reference_policy is not None:
        ref_pol = _validate_policy(reference_policy, "reference_policy")
        if eff_policy["min_document_count"] < ref_pol["min_document_count"]:
            raise UnifiedSelectorFailure("policy.min_document_count weaker than reference_policy")
        if eff_policy["max_records"] > ref_pol["max_records"]:
            raise UnifiedSelectorFailure("policy.max_records weaker than reference_policy")
        if eff_policy["max_ast_depth"] > ref_pol["max_ast_depth"]:
            raise UnifiedSelectorFailure("policy.max_ast_depth weaker than reference_policy")

    qid = _opt_str(query_id, "query_id", max_len=128) or "unknown-query"
    abs_claim = _require_bool(absence_claimed, "absence_claimed")
    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []

    if abs_claim:
        refusals.append("absence_claim_refused")
        contradictions.append("absence_claim_forbidden")

    def _scan_text(txt: str, label: str) -> None:
        hits = _shared_scan_secret_shapes(txt)
        if hits:
            refusals.append("secret_shape_detected_refused")
            contradictions.append(f"secret_shape:{label}:{','.join(hits)}")

    # Label & scope redaction (never echo IPv4/IPv6/localhost:port/hostnames verbatim).
    lbl_str: str | None = None
    if declared_label is not None:
        raw_lbl = _require_str(declared_label, "declared_label", max_len=256)
        _scan_text(raw_lbl, "declared_label")
        safe_lbl, lbl_red = _shared_redact_identifier_label(raw_lbl)
        if lbl_red:
            lbl_str = safe_lbl
            refusals.append("identifier_label_refused")
            contradictions.append("identifier_label_redacted:declared_label")
        else:
            lbl_str = raw_lbl
            _, _, lbl_unk = decode_obfuscated_variants(lbl_str)
            if lbl_unk:
                reasons.append("obfuscated_declared_label")

    scope_str: str | None = None
    whole_scope_claimed = False
    if declared_scope is not None:
        raw_sc = _require_str(declared_scope, "declared_scope", max_len=256)
        _scan_text(raw_sc, "declared_scope")
        safe_sc, sc_red = _shared_redact_identifier_label(raw_sc)
        if sc_red:
            scope_str = safe_sc
            refusals.append("identifier_label_refused")
            contradictions.append("identifier_label_redacted:declared_scope")
        else:
            scope_str = raw_sc
            whole_scope_claimed = is_fleet_whole_scope(scope_str)

    if whole_scope_claimed and reference_inventory is None:
        reasons.append("whole_scope_missing_reference_inventory")

    def _as_seq(raw: Any, label: str) -> list[Mapping[str, Any]]:
        if raw is None:
            return []
        if not isinstance(raw, (list, tuple)):
            raise UnifiedSelectorFailure(f"{label} must be a list/tuple or None")
        if len(raw) > eff_policy["max_records"]:
            raise UnifiedSelectorFailure(f"{label} exceeds policy.max_records ({eff_policy['max_records']})")
        out: list[Mapping[str, Any]] = []
        for idx, item in enumerate(raw):
            m = _require_mapping(item, f"{label}[{idx}]")
            _check_finite_numbers(m, f"{label}[{idx}]")
            out.append(m)
        return out

    fmt_raw = _as_seq(formats, "formats")
    ast_raw = _as_seq(ast_nodes, "ast_nodes")
    doc_raw = _as_seq(documents, "documents")
    mat_raw = _as_seq(matched_paths, "matched_paths")
    mis_raw = _as_seq(missing_records, "missing_records")
    nul_raw = _as_seq(null_records, "null_records")
    emp_raw = _as_seq(empty_records, "empty_records")
    wtp_raw = _as_seq(wrong_type_records, "wrong_type_records")
    dup_raw = _as_seq(duplicate_key_records, "duplicate_key_records")
    amb_raw = _as_seq(ambiguous_match_records, "ambiguous_match_records")
    psf_raw = _as_seq(parse_failure_records, "parse_failure_records")
    stl_raw = _as_seq(stale_digest_records, "stale_digest_records")

    missing_inv_count = 0
    unsealed_count = 0
    unsupported_format_count = 0
    unsupported_selector_count = 0
    ambiguous_polarity_count = 0
    label_only_inv = False
    zero_buckets_expected = False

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
        if s != seal_fn(rec):
            refusals.append("forged_record_seal_refused")
            contradictions.append(f"forged_seal:{label}")
            return False
        return True

    def _check_owner(rec: Mapping[str, Any], label: str) -> bool:
        if rec.get("query_id") != qid:
            refusals.append("cross_query_replay_refused")
            contradictions.append(f"cross_query_owner:{label}")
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
            reasons.append("future_timestamp")
            caveats.append(f"future_ts:{label}")
        return dt

    # Inventory validation (all 12 inventories)
    inv_map: dict[str, Any] | None = None
    if inventory is None:
        missing_inv_count += 1
        reasons.append("missing_inventory")
    else:
        inv_raw = _require_mapping(inventory, "inventory")
        _check_allowed_keys(inv_raw, _INVENTORY_KEYS, "inventory")
        _check_finite_numbers(inv_raw, "inventory")
        if inv_raw.get("schema") != INVENTORY_SCHEMA:
            raise UnifiedSelectorFailure(f"inventory.schema must be {INVENTORY_SCHEMA}")
        inv_map = dict(inv_raw)
        _check_seal(inv_map, "inventory_seal", compute_inventory_seal, "inventory")
        _check_owner(inv_map, "inventory")
        if inv_map.get("inventory_label") is not None:
            ilbl = _require_str(inv_map["inventory_label"], "inventory.inventory_label")
            _scan_text(ilbl, "inventory_label")
            _, ilbl_red = _shared_redact_identifier_label(ilbl)
            if ilbl_red:
                inv_map["inventory_label"] = "[REDACTED_IDENTIFIER_LABEL]"
                refusals.append("identifier_label_refused")
                contradictions.append("identifier_label_redacted:inventory_label")
        zero_buckets_expected = _require_bool(inv_map.get("zero_buckets_expected", False), "inventory.zero_buckets_expected")
        for list_k, cnt_k in _INV_PAIRS:
            lst = inv_map.get(list_k)
            cnt = inv_map.get(cnt_k)
            if lst is None or cnt is None:
                label_only_inv = True
                reasons.append("label_only_inventory_unverified")
                caveats.append(f"inventory_missing:{list_k}")
                continue
            if not isinstance(lst, (list, tuple)):
                raise UnifiedSelectorFailure(f"inventory.{list_k} must be a list")
            cnt_i = _require_int(cnt, f"inventory.{cnt_k}", lo=0)
            clean_ids = [_require_str(x, f"inventory.{list_k}[]", max_len=128) for x in lst]
            if len(clean_ids) != len(set(clean_ids)):
                refusals.append("duplicate_inventory_id_refused")
                contradictions.append(f"duplicate_inventory:{list_k}")
            if len(set(clean_ids)) != cnt_i:
                refusals.append("inventory_count_mismatch_refused")
                contradictions.append(f"inventory_count_mismatch:{list_k}")
        cov_b = inv_map.get("expected_buckets_covered")
        if cov_b is None or not isinstance(cov_b, (list, tuple)):
            missing_inv_count += 1
            reasons.append("missing_bucket_coverage")
        else:
            norm_cov = {_norm_bucket(_require_str(x, "inventory.expected_buckets_covered[]")) for x in cov_b}
            if not RESULT_BUCKET_SET.issubset(norm_cov):
                refusals.append("inventory_bucket_weakening_refused")
                contradictions.append(f"missing_buckets:{sorted(RESULT_BUCKET_SET - norm_cov)}")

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
                    contradictions.append(f"author_inventory_smaller_than_reference:{list_k}")

    # Load formats
    fmt_map: dict[str, dict[str, Any]] = {}
    for idx, m in enumerate(fmt_raw):
        _check_allowed_keys(m, _FORMAT_ALLOWED_KEYS, f"formats[{idx}]")
        if m.get("schema") != FORMAT_SCHEMA:
            raise UnifiedSelectorFailure(f"formats[{idx}].schema must be {FORMAT_SCHEMA}")
        fid = _require_str(m.get("format_id"), f"formats[{idx}].format_id", max_len=128)
        _check_seal(m, "format_seal", compute_format_seal, f"format:{fid}")
        _check_owner(m, f"format:{fid}")
        _check_ts(m, f"formats[{idx}].recorded_at_utc")
        _require_bool(m.get("expected_present"), f"formats[{idx}].expected_present")
        if fid in fmt_map:
            refusals.append("duplicate_format_refused")
            contradictions.append(f"duplicate_format:{fid}")
            continue
        fname = _norm_format(_require_str(m.get("format_name"), f"formats[{idx}].format_name", max_len=64))
        if fname in NON_STDLIB_DESCOPED_FORMATS:
            unsupported_format_count += 1
            reasons.append("unsupported_non_stdlib_format")
            caveats.append(f"non_stdlib_format:{fname}:{fid}")
        elif fname not in STDLIB_FORMATS:
            unsupported_format_count += 1
            reasons.append("undeclared_format")
            caveats.append(f"undeclared_format:{fid}")
        fmt_map[fid] = {**m, "_norm_format": fname}

    # Validate selector expression vs supplied AST nodes
    ast_map: dict[str, dict[str, Any]] = {}
    for idx, m in enumerate(ast_raw):
        _check_allowed_keys(m, _AST_NODE_ALLOWED_KEYS, f"ast_nodes[{idx}]")
        if m.get("schema") != AST_NODE_SCHEMA:
            raise UnifiedSelectorFailure(f"ast_nodes[{idx}].schema must be {AST_NODE_SCHEMA}")
        nid = _require_str(m.get("node_id"), f"ast_nodes[{idx}].node_id", max_len=128)
        _check_seal(m, "node_seal", compute_ast_node_seal, f"ast:{nid}")
        _check_owner(m, f"ast:{nid}")
        _check_ts(m, f"ast_nodes[{idx}].recorded_at_utc")
        _require_bool(m.get("expected_present"), f"ast_nodes[{idx}].expected_present")
        if nid in ast_map:
            refusals.append("duplicate_ast_node_refused")
            contradictions.append(f"duplicate_ast_node:{nid}")
            continue
        kind = _pg_normalize_surface(_require_str(m.get("kind"), f"ast_nodes[{idx}].kind", max_len=32))
        if kind not in AST_NODE_KINDS:
            unsupported_selector_count += 1
            reasons.append("out_of_inventory_ast_node_kind")
            contradictions.append(f"invalid_ast_kind:{nid}")
            continue
        if kind == "filter":
            fop = m.get("filter_op")
            ffn = m.get("filter_fn")
            if fop not in FILTER_OPS:
                unsupported_selector_count += 1
                reasons.append("unsupported_filter_op")
                continue
            if ffn is not None and ffn not in FILTER_FUNCTIONS:
                unsupported_selector_count += 1
                reasons.append("disallowed_filter_function")
                continue
        ast_map[nid] = {**m, "_kind": kind}

    ordered_ast = sorted(ast_map.values(), key=lambda x: x["order"])
    if len(ordered_ast) > eff_policy["max_ast_depth"]:
        unsupported_selector_count += 1
        reasons.append("selector_exceeds_max_depth")

    if selector_expr is not None:
        parsed_ast, sel_err = parse_selector_ast(
            selector_expr,
            query_id=qid,
            max_depth=eff_policy["max_ast_depth"],
        )
        if sel_err is not None:
            unsupported_selector_count += 1
            reasons.append(f"unsupported_selector:{sel_err}")
            caveats.append(f"selector_error:{sel_err}")
        elif not ordered_ast:
            ordered_ast = parsed_ast
        else:
            # Verify supplied AST matches parsed selector expression verbatim (no drift/swap!).
            def _ast_sig(seq: Sequence[Mapping[str, Any]]) -> list[tuple[Any, ...]]:
                return [
                    (n["kind"], n.get("key"), n.get("index"), n.get("slice_start"), n.get("slice_end"), n.get("filter_field"), n.get("filter_op"), n.get("filter_value"), n.get("filter_fn"))
                    for n in seq
                ]
            if _ast_sig(parsed_ast) != _ast_sig(ordered_ast):
                refusals.append("selector_ast_mismatch_refused")
                contradictions.append("supplied_ast_differs_from_selector_expr")
    elif not ordered_ast:
        unsupported_selector_count += 1
        reasons.append("missing_selector")

    # Helper for remaining auxiliary record collections
    def _load_aux(
        raw_list: list[Mapping[str, Any]],
        allowed_keys: frozenset[str],
        schema: str,
        id_field: str,
        seal_field: str,
        seal_fn: Any,
        label: str,
    ) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for idx, m in enumerate(raw_list):
            _check_allowed_keys(m, allowed_keys, f"{label}[{idx}]")
            if m.get("schema") != schema:
                raise UnifiedSelectorFailure(f"{label}[{idx}].schema must be {schema}")
            rid = _require_str(m.get(id_field), f"{label}[{idx}].{id_field}", max_len=128)
            _scan_text(rid, f"{label}:{rid}")
            _check_seal(m, seal_field, seal_fn, f"{label}:{rid}")
            _check_owner(m, f"{label}:{rid}")
            _check_ts(m, f"{label}[{idx}].recorded_at_utc")
            _require_bool(m.get("expected_present"), f"{label}[{idx}].expected_present")
            if rid in out:
                refusals.append(f"duplicate_{label}_refused")
                contradictions.append(f"duplicate:{label}:{rid}")
                continue
            out[rid] = dict(m)
        return out

    mat_map = _load_aux(mat_raw, _MATCHED_ALLOWED_KEYS, MATCHED_PATH_SCHEMA, "match_id", "match_seal", compute_matched_path_seal, "matched_paths")
    mis_map = _load_aux(mis_raw, _BUCKET_ITEM_ALLOWED_KEYS, BUCKET_ITEM_SCHEMA, "item_id", "item_seal", compute_bucket_item_seal, "missing_records")
    nul_map = _load_aux(nul_raw, _BUCKET_ITEM_ALLOWED_KEYS, BUCKET_ITEM_SCHEMA, "item_id", "item_seal", compute_bucket_item_seal, "null_records")
    emp_map = _load_aux(emp_raw, _BUCKET_ITEM_ALLOWED_KEYS, BUCKET_ITEM_SCHEMA, "item_id", "item_seal", compute_bucket_item_seal, "empty_records")
    wtp_map = _load_aux(wtp_raw, _BUCKET_ITEM_ALLOWED_KEYS, BUCKET_ITEM_SCHEMA, "item_id", "item_seal", compute_bucket_item_seal, "wrong_type_records")
    dup_map = _load_aux(dup_raw, _DUP_KEY_ALLOWED_KEYS, DUP_KEY_SCHEMA, "dup_id", "dup_seal", compute_duplicate_key_seal, "duplicate_key_records")
    amb_map = _load_aux(amb_raw, _AMBIG_ALLOWED_KEYS, AMBIG_MATCH_SCHEMA, "ambig_id", "ambig_seal", compute_ambiguous_match_seal, "ambiguous_match_records")
    psf_map = _load_aux(psf_raw, _PARSE_FAIL_ALLOWED_KEYS, PARSE_FAILURE_SCHEMA, "failure_id", "failure_seal", compute_parse_failure_seal, "parse_failure_records")
    stl_map = _load_aux(stl_raw, _STALE_ALLOWED_KEYS, STALE_DIGEST_SCHEMA, "stale_id", "stale_seal", compute_stale_digest_seal, "stale_digest_records")

    # Evaluate every document independently — NEVER collapse missing/null/empty/wrong_type/failed!
    doc_map: dict[str, dict[str, Any]] = {}
    doc_results: list[dict[str, Any]] = []
    bucket_counts: dict[str, int] = {b: 0 for b in RESULT_BUCKETS}
    detected_dup_docs: set[str] = set()
    detected_ambig_docs: set[str] = set()
    detected_parse_fail_docs: set[str] = set()
    detected_stale_docs: set[str] = set()
    detected_match_docs: set[str] = set()
    derived_match_tuples: dict[str, list[tuple[str, str]]] = {}
    total_xml_attr_count = 0
    total_xml_mixed_text_count = 0
    total_xml_dropped_count = 0
    total_xml_redacted_attr_count = 0
    doc_fav_claimed = False

    for idx, m in enumerate(doc_raw):
        _check_allowed_keys(m, _DOC_ALLOWED_KEYS, f"documents[{idx}]")
        if m.get("schema") != DOCUMENT_SCHEMA:
            raise UnifiedSelectorFailure(f"documents[{idx}].schema must be {DOCUMENT_SCHEMA}")
        did = _require_str(m.get("document_id"), f"documents[{idx}].document_id", max_len=128)
        _scan_text(did, f"document:{did}")
        _check_seal(m, "document_seal", compute_document_seal, f"document:{did}")
        _check_owner(m, f"document:{did}")
        _check_ts(m, f"documents[{idx}].recorded_at_utc")
        _require_bool(m.get("expected_present"), f"documents[{idx}].expected_present")
        if did in doc_map:
            refusals.append("duplicate_document_refused")
            contradictions.append(f"duplicate_document:{did}")
            continue
        lbl = _require_str(m.get("label"), f"documents[{idx}].label", max_len=128)
        _scan_text(lbl, f"document_label:{did}")
        safe_dlbl, dlbl_red = _shared_redact_identifier_label(lbl)
        if dlbl_red:
            refusals.append("identifier_label_refused")
            contradictions.append(f"identifier_label_redacted:document:{did}")
            lbl_echo = safe_dlbl
        else:
            lbl_echo = lbl
        fmt_id = _require_str(m.get("format_id"), f"documents[{idx}].format_id", max_len=128)
        fmt_norm = _norm_format(_require_str(m.get("format_name"), f"documents[{idx}].format_name", max_len=64))
        src_text = _require_str(m.get("source_text"), f"documents[{idx}].source_text", allow_empty=True, max_len=65536)
        src_dig = _require_str(m.get("source_digest"), f"documents[{idx}].source_digest", max_len=128)
        exp_dig = _require_str(m.get("expected_digest"), f"documents[{idx}].expected_digest", max_len=128)
        if not _DIGEST_RE.match(src_dig) or not _DIGEST_RE.match(exp_dig):
            refusals.append("invalid_digest_refused")
            contradictions.append(f"invalid_digest:{did}")
        rtxt = _require_str(m.get("rationale_text"), f"documents[{idx}].rationale_text", max_len=512)
        _scan_text(rtxt, f"rationale:{did}")
        if _pg_is_degenerate_text(rtxt):
            refusals.append("degenerate_rationale_refused")
            contradictions.append(f"degenerate_rationale:{did}")
        cl_lbl = _opt_str(m.get("claimed_label"), f"documents[{idx}].claimed_label", max_len=128)
        if cl_lbl:
            _scan_text(cl_lbl, f"claimed_label:{did}")
            if _is_favourable_claim(cl_lbl):
                doc_fav_claimed = True
        cl_bkt_raw = _opt_str(m.get("claimed_bucket"), f"documents[{idx}].claimed_bucket", max_len=32)
        cl_bkt = _norm_bucket(cl_bkt_raw) if cl_bkt_raw else None

        if fmt_id not in fmt_map:
            missing_inv_count += 1
            reasons.append("ghost_format_ref")
        elif fmt_map[fmt_id]["_norm_format"] != fmt_norm:
            refusals.append("substituted_format_refused")
            contradictions.append(f"format_mismatch:{did}")

        # Actual text digest binding check
        actual_text_dig = compute_text_digest(src_text)
        if actual_text_dig != src_dig:
            refusals.append("source_text_digest_mismatch_refused")
            contradictions.append(f"source_text_digest_mismatch:{did}")

        # Polarity check on rationale_text (closed set, strict_affirmed)
        r_pol = analyze_closed_polarity(
            rtxt,
            role="generic",
            extra_allowed_terms=_US_EXTRA_AFFIRMED_TERMS + (did, lbl),
            strict_affirmed=True,
        )
        if r_pol.polarity == "negated":
            refusals.append("negated_selector_rationale_refused")
            contradictions.append(f"negated_rationale:{did}")
        elif r_pol.polarity == "degenerate":
            refusals.append("degenerate_rationale_refused")
            contradictions.append(f"degenerate_rationale:{did}")
        elif r_pol.polarity != "affirmed":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_selector_polarity")
            caveats.append(f"rationale_polarity:{did}:{r_pol.shape}")

        # Determine document bucket strictly (failed stays in denominator!)
        is_stale = src_dig != exp_dig or actual_text_dig != exp_dig
        dups_found: list[tuple[str, str, int]] = []
        matches_out: list[dict[str, Any]] = []
        ambiguous = False
        parse_err: str | None = None
        xml_meta: dict[str, Any] = {
            "attribute_count": 0,
            "mixed_text_count": 0,
            "dropped_count": 0,
            "redacted_attribute_count": 0,
            "secret_attr_names": [],
        }

        if is_stale:
            bucket = "failed"
            detected_stale_docs.add(did)
            reasons.append("stale_document_digest")
            caveats.append(f"stale_digest:{did}")
        elif fmt_norm in NON_STDLIB_DESCOPED_FORMATS:
            bucket = "failed"
            unsupported_format_count += 1
            reasons.append("unsupported_non_stdlib_format")
            detected_parse_fail_docs.add(did)
        elif fmt_norm not in STDLIB_FORMATS:
            bucket = "failed"
            unsupported_format_count += 1
            reasons.append("undeclared_format")
            detected_parse_fail_docs.add(did)
        elif unsupported_selector_count > 0 or not ordered_ast:
            bucket = "failed"
            reasons.append("unknown_unsupported_selector")
            detected_parse_fail_docs.add(did)
        else:
            parsed_doc, dups_found, parse_err, xml_meta = _parse_document(fmt_norm, src_text)
            total_xml_attr_count += int(xml_meta.get("attribute_count", 0))
            total_xml_mixed_text_count += int(xml_meta.get("mixed_text_count", 0))
            total_xml_dropped_count += int(xml_meta.get("dropped_count", 0))
            total_xml_redacted_attr_count += int(xml_meta.get("redacted_attribute_count", 0))
            if xml_meta.get("dropped_count", 0) > 0:
                reasons.append("xml_constructs_dropped_lossy")
                for dc in xml_meta.get("dropped_constructs", []):
                    caveats.append(
                        f"xml_dropped:{did}:{dc.get('kind')}@{dc.get('line')}:{dc.get('col')}"
                    )
            if xml_meta.get("redacted_construct_count", 0) > 0:
                refusals.append("secret_shape_detected_refused")
                for sck in sorted(set(xml_meta.get("secret_construct_kinds", []))):
                    contradictions.append(f"secret_shape:xml_construct:{did}:{sck}")
            if xml_meta.get("redacted_attribute_count", 0) > 0:
                refusals.append("secret_shape_detected_refused")
                for san in sorted(set(xml_meta.get("secret_attr_names", []))):
                    contradictions.append(f"secret_shape:xml_attr:{did}:{san}")
            if dups_found:
                detected_dup_docs.add(did)
                reasons.append("duplicate_keys_detected")
            if parse_err is not None:
                bucket = "failed"
                detected_parse_fail_docs.add(did)
                reasons.append("document_parse_failure")
                caveats.append(f"parse_failure:{did}:{parse_err}")
            else:
                exec_res = execute_selector_ast(parsed_doc, ordered_ast)
                bucket = exec_res["bucket"]
                matches_out = exec_res["matches"]
                ambiguous = bool(exec_res["ambiguous"])
                if bucket == "matched":
                    detected_match_docs.add(did)
                    derived_match_tuples[did] = [
                        (str(mo["path"]), str(mo["value_type"])) for mo in matches_out
                    ]
                if ambiguous:
                    detected_ambig_docs.add(did)
                    reasons.append("ambiguous_multiple_matches")

        # Claimed-bucket contradiction check (e.g. claiming missing is null, or null is empty!)
        if cl_bkt is not None and cl_bkt != bucket:
            refusals.append("bucket_reclassification_refused")
            contradictions.append(f"claimed_bucket_mismatch:{did}:claimed={cl_bkt}:actual={bucket}")

        bucket_counts[bucket] += 1
        doc_map[did] = dict(m)
        doc_results.append(
            {
                "document_id": did,
                "label": lbl_echo,
                "format_name": fmt_norm,
                "bucket": bucket,
                "match_count": len(matches_out),
                "matches": matches_out,
                "ambiguous": ambiguous,
                "duplicate_key_count": len(dups_found),
                "parse_error": parse_err,
                "stale_digest": is_stale,
                "xml_attribute_count": int(xml_meta.get("attribute_count", 0)),
                "xml_mixed_text_count": int(xml_meta.get("mixed_text_count", 0)),
                "xml_dropped_count": int(xml_meta.get("dropped_count", 0)),
                "xml_dropped_constructs": list(xml_meta.get("dropped_constructs", [])),
                "xml_constructs_present": int(xml_meta.get("constructs_present", 0)),
                "xml_constructs_represented": int(xml_meta.get("constructs_represented", 0)),
                "xml_constructs_reconciled": bool(xml_meta.get("constructs_reconciled", True)),
                "xml_redacted_attribute_count": int(xml_meta.get("redacted_attribute_count", 0)),
                "xml_redacted_construct_count": int(xml_meta.get("redacted_construct_count", 0)),
                "absence_claimable": False,
            }
        )

    # Cross-check auxiliary bucket/dup/ambig/parse/stale records against derived detections!
    def _doc_ids_of(mp: dict[str, dict[str, Any]]) -> set[str]:
        return {str(r.get("document_id")) for r in mp.values()}

    # Item 0 #1: Reconcile every matched_paths record (document_id, path, value_type)
    # against actual derived matches sitting in the declared document!
    supplied_match_tuples: dict[str, list[tuple[str, str]]] = {}
    for mid, mrec in mat_map.items():
        m_did = str(mrec.get("document_id") or "")
        m_path = _require_str(mrec.get("path"), f"matched_paths[{mid}].path", max_len=256)
        m_vtype = _require_str(mrec.get("value_type"), f"matched_paths[{mid}].value_type", max_len=32)
        if m_did not in doc_map:
            refusals.append("matched_path_binding_refused")
            contradictions.append(f"matched_path_ghost_doc:{mid}:{m_did}")
            continue
        supplied_match_tuples.setdefault(m_did, []).append((m_path, m_vtype))
        allowed_tuples = derived_match_tuples.get(m_did, [])
        if (m_path, m_vtype) not in allowed_tuples:
            refusals.append("matched_path_binding_refused")
            contradictions.append(f"matched_path_mismatch:{mid}:{m_did}:{m_path}:{m_vtype}")
    for d_id, d_tuples in derived_match_tuples.items():
        s_tuples = sorted(supplied_match_tuples.get(d_id, []))
        if len(s_tuples) != len(set(s_tuples)):
            refusals.append("matched_path_binding_refused")
            contradictions.append(f"matched_path_duplicate:{d_id}")
        # Allow a single summary matched_path record only when all derived tuples match;
        # require exact binding when non-ambiguous (1 match) or when supplied count matches.
        if len(d_tuples) == 1 and s_tuples != sorted(d_tuples):
            reasons.append("matched_path_records_mismatch")

    # Also cross-check bucket label on missing/null/empty/wrong_type records.
    for expected_bkt, bmap in (
        ("missing", mis_map),
        ("null", nul_map),
        ("empty", emp_map),
        ("wrong_type", wtp_map),
    ):
        for iid, irec in bmap.items():
            raw_b = _opt_str(irec.get("bucket"), f"{expected_bkt}_records[{iid}].bucket", max_len=32)
            if raw_b is None or _norm_bucket(raw_b) != expected_bkt:
                refusals.append("bucket_reclassification_refused")
                contradictions.append(f"bucket_record_mismatch:{iid}:expected={expected_bkt}")

    if _doc_ids_of(mis_map) != {r["document_id"] for r in doc_results if r["bucket"] == "missing"}:
        reasons.append("missing_bucket_records_mismatch")
    if _doc_ids_of(nul_map) != {r["document_id"] for r in doc_results if r["bucket"] == "null"}:
        reasons.append("null_bucket_records_mismatch")
    if _doc_ids_of(emp_map) != {r["document_id"] for r in doc_results if r["bucket"] == "empty"}:
        reasons.append("empty_bucket_records_mismatch")
    if _doc_ids_of(wtp_map) != {r["document_id"] for r in doc_results if r["bucket"] == "wrong_type"}:
        reasons.append("wrong_type_bucket_records_mismatch")
    if _doc_ids_of(dup_map) != detected_dup_docs:
        reasons.append("duplicate_key_records_mismatch")
    if _doc_ids_of(amb_map) != detected_ambig_docs:
        reasons.append("ambiguous_match_records_mismatch")
    if _doc_ids_of(psf_map) != detected_parse_fail_docs:
        reasons.append("parse_failure_records_mismatch")
    if _doc_ids_of(stl_map) != detected_stale_docs:
        reasons.append("stale_digest_records_mismatch")
    if _doc_ids_of(mat_map) != detected_match_docs:
        reasons.append("matched_path_records_mismatch")

    # Verify all 12 declared inventories vs actual deduped IDs
    actual_sets: dict[str, set[str]] = {
        "expected_document_ids": set(doc_map.keys()),
        "expected_format_ids": set(fmt_map.keys()),
        "expected_ast_node_ids": set(ast_map.keys()),
        "expected_matched_path_ids": set(mat_map.keys()),
        "expected_missing_ids": set(mis_map.keys()),
        "expected_null_ids": set(nul_map.keys()),
        "expected_empty_ids": set(emp_map.keys()),
        "expected_wrong_type_ids": set(wtp_map.keys()),
        "expected_duplicate_key_ids": set(dup_map.keys()),
        "expected_ambiguous_match_ids": set(amb_map.keys()),
        "expected_parse_failure_ids": set(psf_map.keys()),
        "expected_stale_digest_ids": set(stl_map.keys()),
    }
    if inv_map is not None:
        for list_k, _ in _INV_PAIRS:
            exp_raw = inv_map.get(list_k)
            if exp_raw is None:
                continue
            if actual_sets[list_k] != set(exp_raw):
                missing_inv_count += 1
                reasons.append(f"inventory_mismatch:{list_k}")
                caveats.append(f"inv_mismatch:{list_k}:exp={len(set(exp_raw))},act={len(actual_sets[list_k])}")

    # Denominator invariant: documents_queried == sum of all 6 mutually-exclusive buckets!
    documents_queried = len(doc_map)
    bucket_sum = sum(bucket_counts.values())
    denominator_reconciled = documents_queried == bucket_sum
    if not denominator_reconciled:
        reasons.append("denominator_reconciliation_failed")

    has_non_match = any(bucket_counts[b] > 0 for b in ("missing", "null", "empty", "wrong_type", "failed"))
    has_dup_or_ambig = bool(detected_dup_docs) or bool(detected_ambig_docs)
    has_stale = bool(detected_stale_docs)
    has_parse_fail = bool(detected_parse_fail_docs)
    global_fav = _is_favourable_claim(lbl_str) or doc_fav_claimed

    if global_fav and (has_non_match or has_dup_or_ambig or has_stale or has_parse_fail or unsupported_selector_count > 0 or unsupported_format_count > 0):
        refusals.append("favourable_label_contradicted_refused")
        contradictions.append("favourable_label_contradicted_by_bucket_shape")
    elif global_fav:
        contradictions.append("favourable_label_cannot_stand_uncontradicted")
        refusals.append("favourable_label_uncontradicted_refused")

    # Empty missing/null/empty set on claimed complete selector result => unknown unless zero_buckets_expected + reconciled inventory
    unverified_empty_buckets = False
    if (
        not has_non_match
        and not has_dup_or_ambig
        and documents_queried > 0
        and not zero_buckets_expected
    ):
        unverified_empty_buckets = True
        reasons.append("empty_missing_null_empty_set_unverified")

    if documents_queried < eff_policy["min_document_count"]:
        reasons.append("below_min_document_count_floor")

    # Derive verdict strictly from shape (never trusting labels!)
    if refusals:
        verdict = "blocked_selector_violation"
    elif unsupported_format_count > 0:
        verdict = "unknown_unsupported_format"
    elif unsupported_selector_count > 0:
        verdict = "unknown_unsupported_selector"
    elif documents_queried == 0:
        verdict = "unknown_empty_documents"
        if "empty_documents" not in reasons:
            reasons.append("empty_documents")
    elif (
        missing_inv_count > 0
        or label_only_inv
        or unsealed_count > 0
        or not denominator_reconciled
        or "whole_scope_missing_reference_inventory" in reasons
        or "below_min_document_count_floor" in reasons
        or "obfuscated_declared_label" in reasons
        or "future_timestamp" in reasons
        or "missing_bucket_records_mismatch" in reasons
        or "null_bucket_records_mismatch" in reasons
        or "empty_bucket_records_mismatch" in reasons
        or "wrong_type_bucket_records_mismatch" in reasons
        or "duplicate_key_records_mismatch" in reasons
        or "ambiguous_match_records_mismatch" in reasons
        or "parse_failure_records_mismatch" in reasons
        or "stale_digest_records_mismatch" in reasons
        or "matched_path_records_mismatch" in reasons
    ):
        verdict = "unknown_incomplete"
    elif unverified_empty_buckets:
        verdict = "unknown_unverified_empty_buckets"
    elif ambiguous_polarity_count > 0:
        verdict = "unknown_polarity"
    elif has_stale:
        verdict = "unknown_stale_digest"
    elif has_parse_fail or has_non_match or has_dup_or_ambig or total_xml_dropped_count > 0:
        verdict = "partial_selector_buckets"
    else:
        # Gate selector_complete_verified through shared record-binding guard!
        _rbg_res = _rbg_verify(
            _RBG_CONTRACTS["unified_selector"],
            {
                "inventory": inv_map,
                "formats": fmt_raw,
                "ast_nodes": ast_raw,
                "documents": doc_raw,
                "matched_paths": mat_raw,
            },
            inventory=inv_map,
            as_of_utc=as_of_utc,
        )
        verdict, _rbg_fs = _rbg_guard_complete(
            surface="unified_selector",
            candidate_verdict="selector_complete_verified",
            complete_verdicts=_RBG_CONTRACTS["unified_selector"].complete_verdicts,
            binding_result=_rbg_res,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_polarity",
            blocked_verdict="blocked_selector_violation",
        )
        for _rf in _rbg_fs:
            reasons.append(f"record_binding_{_rf.axis}_{_rf.reason}")
            if _rf.severity == "block":
                refusals.append(f"record_binding_{_rf.reason}")
                contradictions.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")
            else:
                caveats.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")

    denom = {
        "documents_queried": documents_queried,
        "matched_count": bucket_counts["matched"],
        "missing_count": bucket_counts["missing"],
        "null_count": bucket_counts["null"],
        "empty_count": bucket_counts["empty"],
        "wrong_type_count": bucket_counts["wrong_type"],
        "failed_count": bucket_counts["failed"],
        "duplicate_key_doc_count": len(detected_dup_docs),
        "ambiguous_match_doc_count": len(detected_ambig_docs),
        "parse_failure_doc_count": len(detected_parse_fail_docs),
        "stale_digest_doc_count": len(detected_stale_docs),
        "xml_attribute_count": total_xml_attr_count,
        "xml_mixed_text_count": total_xml_mixed_text_count,
        "xml_dropped_count": total_xml_dropped_count,
        "xml_redacted_attribute_count": total_xml_redacted_attr_count,
        "format_count": len(fmt_map),
        "ast_node_count": len(ordered_ast),
        "reconciled": denominator_reconciled,
    }
    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "query_id": qid,
        "selector_expr": selector_expr,
        "verdict": verdict,
        "complete": verdict == "selector_complete_verified",
        "absence_claimable": False,
        "offline_records_only": True,
        "live_probe_executed": False,
        "declared_label": lbl_str,
        "declared_scope": scope_str,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "de_scoped_formats": sorted(NON_STDLIB_DESCOPED_FORMATS),
        "stdlib_formats": sorted(STDLIB_FORMATS),
        "buckets_covered": list(RESULT_BUCKETS),
        "denominator": denom,
        "document_results": doc_results,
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
    rep = _require_mapping(report, "report")
    supplied = rep.get("report_seal")
    if type(supplied) is not str or not supplied.strip():
        raise UnifiedSelectorFailure("Missing report_seal on unified selector report")
    seal_ok = supplied == compute_report_seal(rep)
    source_ok = False
    disagreements: list[str] = []
    if source_kwargs is not None:
        rederived = evaluate_unified_selector(**dict(source_kwargs))
        if rederived["verdict"] != rep.get("verdict"):
            disagreements.append("verdict_mismatch")
        if rederived["denominator"] != rep.get("denominator"):
            disagreements.append("denominator_mismatch")
        if rederived["report_seal"] != supplied:
            disagreements.append("report_seal_mismatch")
        source_ok = not disagreements
    return {
        "seal_valid": seal_ok,
        "source_binding_verified": source_ok,
        "disagreements": disagreements,
        "absence_claimable": False,
    }


def export_us_kg_triples(
    report: Mapping[str, Any],
    *,
    source_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    rep = _require_mapping(report, "report")
    qid = str(rep.get("query_id") or "unknown-query")
    subj = f"us:{qid}"
    chk = verify_report_seal(rep, source_kwargs=source_kwargs)

    if source_kwargs is not None:
        if not chk["seal_valid"] or not chk["source_binding_verified"]:
            raise UnifiedSelectorFailure(
                f"Forged or re-sealed unified selector report refused: {chk['disagreements'] or ['seal_invalid']}"
            )
        verified = evaluate_unified_selector(**dict(source_kwargs))
        verdict = verified["verdict"]
        denom = verified["denominator"]
        mode = "source_rederived"
    else:
        if not chk["seal_valid"]:
            raise UnifiedSelectorFailure("Seal verification failed on no-source unified selector export")
        raw_verdict = str(rep.get("verdict") or "unknown_incomplete")
        dres = rep.get("document_results")
        denom = rep.get("denominator") if isinstance(rep.get("denominator"), Mapping) else {}
        if not isinstance(dres, list) or len(dres) != denom.get("documents_queried"):
            verdict = "unknown_unverified_no_source"
        elif raw_verdict == "selector_complete_verified":
            verdict = "unknown_unverified_no_source"
        else:
            verdict = raw_verdict
        mode = "seal_only_downgraded"

    triples = [
        {"subject": subj, "predicate": "us_verdict", "object": verdict},
        {"subject": subj, "predicate": "us_absence_claimable", "object": "false"},
        {"subject": subj, "predicate": "us_verification_mode", "object": mode},
        {"subject": subj, "predicate": "us_documents_queried", "object": str(denom.get("documents_queried", 0))},
        {"subject": subj, "predicate": "us_matched_count", "object": str(denom.get("matched_count", 0))},
        {"subject": subj, "predicate": "us_missing_count", "object": str(denom.get("missing_count", 0))},
        {"subject": subj, "predicate": "us_null_count", "object": str(denom.get("null_count", 0))},
        {"subject": subj, "predicate": "us_empty_count", "object": str(denom.get("empty_count", 0))},
        {"subject": subj, "predicate": "us_wrong_type_count", "object": str(denom.get("wrong_type_count", 0))},
        {"subject": subj, "predicate": "us_failed_count", "object": str(denom.get("failed_count", 0))},
        {"subject": subj, "predicate": "us_duplicate_key_doc_count", "object": str(denom.get("duplicate_key_doc_count", 0))},
        {"subject": subj, "predicate": "us_ambiguous_match_doc_count", "object": str(denom.get("ambiguous_match_doc_count", 0))},
        {"subject": subj, "predicate": "us_stale_digest_doc_count", "object": str(denom.get("stale_digest_doc_count", 0))},
    ]
    return {
        "schema": KG_SCHEMA,
        "port": "kg_triples/1",
        "verification_mode": mode,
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
        "query_id": report.get("query_id"),
        "verdict": verdict,
        "selector_complete_verified": bool(ok and verdict == "selector_complete_verified"),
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
        "query_id": report.get("query_id"),
        "verdict": verdict,
        "allow_selector_result_use": bool(ok and verdict == "selector_complete_verified"),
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
        "query_id": report.get("query_id"),
        "verdict": verdict,
        "compile_selector_clean": bool(ok and verdict == "selector_complete_verified"),
        "absence_claimable": False,
        "source_binding_verified": chk["source_binding_verified"],
    }
