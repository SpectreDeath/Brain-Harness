"""Dasel #3: Selector-bound edit plan (preview diff, no write without consent).

Pure-stdlib structured-edit planner and offline verifier inspired by Dasel's
pure-function edit model (``put`` + ``--root`` prints the whole modified
document and never writes the source file). Zero Go binaries, zero third-party
parsers, zero ``eval``/``exec``, and YAML/HCL/KDL stay de-scoped as
``unknown_unsupported_format`` (never regex-parsed):

- **Edit plan as pure data**: captures ``source_digest``, selector AST nodes,
  operation (``set`` / ``insert`` / ``delete`` / ``append``), before/after
  values & strict types at the target path, and whole-document
  ``after_digest``. Planning/preview NEVER mutates source text or files.
- **Diff honesty**: changed paths are enumerated and the unchanged remainder
  is digest-verified (whole-document path accounting:
  ``changed_paths + unchanged_paths == all_document_paths``). Any change
  outside declared target paths blocks immediately.
- **Type preservation**: new value type is checked against existing /
  shape-declared type; string-bool (``"false"``), number-as-string, and
  bool-as-int coercions are blocked or explicitly named, never silent.
  Deleting a missing path is a named ``no_op_missing_path`` (never a
  success-claimed edit); inserting into a wrong-type parent is blocked.
- **No-write invariant & plan-bound consent**: applying an edit is a separate
  recorded step requiring a consent record whose ``plan_digest`` matches the
  computed plan digest verbatim. A changed ``source_digest`` since planning
  marks the plan ``unknown_stale_plan`` (re-plan required).
- **Multi-edit plans**: explicit ``order`` is recorded; conflicting edits to
  the same target path (or parent/child overlap) block; partial apply yields
  ``partial_edit_plan`` with ``declared == applied + unapplied + conflicting + stale``.
- **15-inventory reconciliation**: document, format, source-digest,
  selector-AST node, edit-operation, target-path, before-value, after-value,
  changed-path, unchanged-remainder, conflicting-edit, applied, unapplied,
  consent-bound, and stale-plan inventories.
- **Shared guard & closed-set polarity**: gates ``edit_plan_complete_verified``
  through ``_compose.record_binding_guard`` and redacts identifier-shaped
  labels (incl. home paths, IPv4/IPv6, ``localhost:port``, hostnames, emails,
  user-IDs).
- **Unkeyed tamper-evident seals**: verifier re-derives verdicts/counts from
  source records and rejects forged or re-sealed disagreements (never raw
  ``KeyError`` on missing seal).
- ``absence_claimable: False`` on every verdict, record, projection, and KG
  triple.

Zero third-party dependencies. Never executes input data.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import copy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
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
    AST_NODE_KINDS,
    AST_NODE_SCHEMA,
    FORMAT_SCHEMA,
    NON_STDLIB_DESCOPED_FORMATS,
    STDLIB_FORMATS,
    _parse_document,
    _strict_type_name,
    compute_ast_node_seal,
    compute_format_seal,
    compute_text_digest,
    parse_selector_ast,
)

# ---------------------------------------------------------------------------
# Schemas, constants, closed enums
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.sep_policy/1"
INVENTORY_SCHEMA = "compose_core.sep_inventory/1"
SOURCE_DIGEST_SCHEMA = "compose_core.sep_source_digest/1"
DOCUMENT_SCHEMA = "compose_core.sep_document/1"
EDIT_OP_SCHEMA = "compose_core.sep_edit_op/1"
TARGET_PATH_SCHEMA = "compose_core.sep_target_path/1"
VALUE_SNAPSHOT_SCHEMA = "compose_core.sep_value_snapshot/1"
CHANGED_PATH_SCHEMA = "compose_core.sep_changed_path/1"
UNCHANGED_REMAINDER_SCHEMA = "compose_core.sep_unchanged_remainder/1"
CONFLICT_SCHEMA = "compose_core.sep_conflict/1"
APPLY_STEP_SCHEMA = "compose_core.sep_apply_step/1"
CONSENT_SCHEMA = "compose_core.sep_consent/1"
STALE_PLAN_SCHEMA = "compose_core.sep_stale_plan/1"
REPORT_SCHEMA = "compose_core.sep_report/1"
KG_SCHEMA = "compose_core.sep_kg_triples/1"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "dasel_go_binary",
    "yaml_hcl_kdl_parsers",
    "live_file_edit_runtime",
)

EDIT_OPERATIONS: frozenset[str] = frozenset({"set", "insert", "delete", "append"})
STRICT_VALUE_TYPES: frozenset[str] = frozenset({"str", "int", "float", "bool", "null", "object", "array"})

_FAVOURABLE_CLAIM_TOKENS: frozenset[str] = frozenset(
    {
        "complete",
        "completeverified",
        "editplancompleteverified",
        "clean",
        "approved",
        "applied",
        "nochange",
        "noconflict",
        "noop",
        "seamless",
        "allapplied",
        "safetoapply",
        "verified",
    }
)

_SEP_EXTRA_AFFIRMED_TERMS: tuple[str, ...] = (
    "edit", "edits", "plan", "planned", "preview", "diff", "document",
    "documents", "format", "formats", "digest", "selector", "ast", "bound",
    "path", "paths", "changed", "unchanged", "remainder", "consent",
    "approved", "applied", "type", "types", "reconciled", "zero", "complete",
    "json", "toml", "csv", "xml", "ini", "atomic", "value", "values",
)

_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")
_MAX_BOUND_INT = 1_000_000
_MAX_AST_NODES = 64
_NUMBER_STR_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
_BOOL_STR_SET: frozenset[str] = frozenset({"true", "false"})

_POLICY_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "min_document_count",
        "max_records",
        "max_edits",
        "max_ast_depth",
        "require_all_inventories",
        "require_seals",
        "require_digest_binding",
        "require_plan_bound_consent",
        "require_type_preservation",
        "allow_silent_type_coercion",
        "allow_write_without_consent",
        "allow_unverified_diff",
        "allow_conflicting_edits",
        "allow_delete_missing_as_success",
        "allow_absence_claim",
        "allow_regex_non_stdlib_parse",
        "allow_selector_eval",
        "trust_supplied_counts",
    }
)

_DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "min_document_count": 1,
    "max_records": 1000,
    "max_edits": 128,
    "max_ast_depth": 16,
    "require_all_inventories": True,
    "require_seals": True,
    "require_digest_binding": True,
    "require_plan_bound_consent": True,
    "require_type_preservation": True,
    "allow_silent_type_coercion": False,
    "allow_write_without_consent": False,
    "allow_unverified_diff": False,
    "allow_conflicting_edits": False,
    "allow_delete_missing_as_success": False,
    "allow_absence_claim": False,
    "allow_regex_non_stdlib_parse": False,
    "allow_selector_eval": False,
    "trust_supplied_counts": False,
}

# 15 inventories tailored to Dasel #3.
_INV_PAIRS: tuple[tuple[str, str], ...] = (
    ("expected_document_ids", "declared_document_count"),
    ("expected_format_ids", "declared_format_count"),
    ("expected_source_digest_ids", "declared_source_digest_count"),
    ("expected_ast_node_ids", "declared_ast_node_count"),
    ("expected_edit_op_ids", "declared_edit_op_count"),
    ("expected_target_path_ids", "declared_target_path_count"),
    ("expected_before_value_ids", "declared_before_value_count"),
    ("expected_after_value_ids", "declared_after_value_count"),
    ("expected_changed_path_ids", "declared_changed_path_count"),
    ("expected_unchanged_remainder_ids", "declared_unchanged_remainder_count"),
    ("expected_conflicting_edit_ids", "declared_conflicting_edit_count"),
    ("expected_applied_ids", "declared_applied_count"),
    ("expected_unapplied_ids", "declared_unapplied_count"),
    ("expected_consent_bound_ids", "declared_consent_bound_count"),
    ("expected_stale_plan_ids", "declared_stale_plan_count"),
)

_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "plan_id",
        "inventory_label",
        "recorded_at_utc",
        "zero_changes_expected",
        "inventory_seal",
    }
    | {k for pair in _INV_PAIRS for k in pair}
)

_FORMAT_ALLOWED_KEYS = frozenset(
    {"schema", "format_id", "query_id", "format_name", "parser_kind", "recorded_at_utc", "expected_present", "format_seal"}
)
_AST_NODE_ALLOWED_KEYS = frozenset(
    {
        "schema", "node_id", "query_id", "order", "kind", "key", "index",
        "slice_start", "slice_end", "filter_field", "filter_op", "filter_value",
        "filter_fn", "recorded_at_utc", "expected_present", "node_seal",
    }
)
_SRC_DIG_ALLOWED_KEYS = frozenset(
    {"schema", "digest_id", "plan_id", "document_id", "source_digest", "observed_digest", "recorded_at_utc", "expected_present", "digest_seal"}
)
_DOC_ALLOWED_KEYS = frozenset(
    {
        "schema", "document_id", "plan_id", "label", "format_id", "format_name",
        "source_text", "source_digest", "expected_digest", "declared_after_digest",
        "claimed_label", "rationale_text", "recorded_at_utc", "expected_present", "document_seal",
    }
)
_EDIT_OP_ALLOWED_KEYS = frozenset(
    {
        "schema", "edit_id", "plan_id", "document_id", "order", "operation",
        "selector_expr", "target_path", "declared_type", "has_new_value", "new_value",
        "claimed_status", "rationale_text", "recorded_at_utc", "expected_present", "edit_seal",
    }
)
_TARGET_PATH_ALLOWED_KEYS = frozenset(
    {"schema", "path_id", "plan_id", "document_id", "edit_id", "target_path", "recorded_at_utc", "expected_present", "path_seal"}
)
_VALUE_SNAP_ALLOWED_KEYS = frozenset(
    {"schema", "snapshot_id", "plan_id", "document_id", "edit_id", "role", "exists", "value_type", "value_digest", "recorded_at_utc", "expected_present", "snapshot_seal"}
)
_CHANGED_PATH_ALLOWED_KEYS = frozenset(
    {"schema", "change_id", "plan_id", "document_id", "path", "operation", "before_type", "after_type", "recorded_at_utc", "expected_present", "change_seal"}
)
_UNCHANGED_ALLOWED_KEYS = frozenset(
    {"schema", "remainder_id", "plan_id", "document_id", "path_count", "remainder_digest", "paths", "recorded_at_utc", "expected_present", "remainder_seal"}
)
_CONFLICT_ALLOWED_KEYS = frozenset(
    {"schema", "conflict_id", "plan_id", "document_id", "path", "edit_ids", "reason_text", "recorded_at_utc", "expected_present", "conflict_seal"}
)
_APPLY_STEP_ALLOWED_KEYS = frozenset(
    {"schema", "step_id", "plan_id", "edit_id", "status", "reason_text", "recorded_at_utc", "expected_present", "step_seal"}
)
_CONSENT_ALLOWED_KEYS = frozenset(
    {"schema", "consent_id", "plan_id", "plan_digest", "approver_id", "approved", "rationale_text", "recorded_at_utc", "expected_present", "consent_seal"}
)
_STALE_ALLOWED_KEYS = frozenset(
    {"schema", "stale_id", "plan_id", "document_id", "source_digest", "observed_digest", "reason_text", "recorded_at_utc", "expected_present", "stale_seal"}
)


class SelectorEditPlanFailure(ValueError):
    """Fail-closed exception for malformed edit plans, policy violations, or forged seals."""


# ---------------------------------------------------------------------------
# Strict helpers & seals
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_prefixed(prefix: str, payload: Mapping[str, Any], exclude: frozenset[str]) -> str:
    body = {k: v for k, v in payload.items() if k not in exclude}
    return f"{prefix}:{hashlib.sha256(_canonical_json(body).encode('utf-8')).hexdigest()}"


def compute_value_digest(value: Any, *, exists: bool = True) -> str:
    raw = _canonical_json({"exists": exists, "type": _strict_type_name(value) if exists else "missing", "value": value if exists else None})
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_source_digest_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("sepsdg", rec, frozenset({"digest_seal"}))


def compute_document_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("sepdoc", rec, frozenset({"document_seal"}))


def compute_edit_op_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("sepedt", rec, frozenset({"edit_seal"}))


def compute_target_path_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("seppth", rec, frozenset({"path_seal"}))


def compute_value_snapshot_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("sepval", rec, frozenset({"snapshot_seal"}))


def compute_changed_path_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("sepchg", rec, frozenset({"change_seal"}))


def compute_unchanged_remainder_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("seprem", rec, frozenset({"remainder_seal"}))


def compute_conflict_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("sepcnf", rec, frozenset({"conflict_seal"}))


def compute_apply_step_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("sepstp", rec, frozenset({"step_seal"}))


def compute_consent_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("sepcns", rec, frozenset({"consent_seal"}))


def compute_stale_plan_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("sepstl", rec, frozenset({"stale_seal"}))


def compute_inventory_seal(rec: Mapping[str, Any]) -> str:
    return _sha256_prefixed("sepinv", rec, frozenset({"inventory_seal"}))


def compute_plan_digest(
    *,
    plan_id: str,
    documents: Sequence[Mapping[str, Any]],
    edit_ops: Sequence[Mapping[str, Any]],
) -> str:
    """Compute canonical plan digest binding consent to exact source digests + edits."""
    doc_sig = sorted(
        (str(d.get("document_id")), _norm_format(str(d.get("format_name", ""))), str(d.get("source_digest")))
        for d in documents
    )
    edit_sig = sorted(
        (
            int(e.get("order", 0)),
            str(e.get("edit_id")),
            str(e.get("document_id")),
            str(e.get("operation")),
            str(e.get("target_path")),
            bool(e.get("has_new_value", False)),
            _canonical_json(e.get("new_value")),
        )
        for e in edit_ops
    )
    raw = _canonical_json({"plan_id": plan_id, "documents": doc_sig, "edits": edit_sig})
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_report_seal(report: Mapping[str, Any]) -> str:
    return _sha256_prefixed("seprpt", report, frozenset({"report_seal"}))


def _check_allowed_keys(mapping: Mapping[str, Any], allowed: frozenset[str], label: str) -> None:
    extra = sorted(k for k in mapping.keys() if k not in allowed)
    if extra:
        raise SelectorEditPlanFailure(f"Unknown key(s) in {label}: {extra}")


def _require_mapping(raw: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise SelectorEditPlanFailure(f"{label} must be a mapping")
    return raw


def _require_bool(raw: Any, label: str) -> bool:
    if type(raw) is not bool:
        raise SelectorEditPlanFailure(f"{label} must be a strict bool")
    return raw


def _require_int(raw: Any, label: str, *, lo: int = 0, hi: int = _MAX_BOUND_INT) -> int:
    if type(raw) is not int or isinstance(raw, bool):
        raise SelectorEditPlanFailure(f"{label} must be a strict int (got {type(raw).__name__})")
    if raw < lo or raw > hi:
        raise SelectorEditPlanFailure(f"{label} out of bounded range [{lo}, {hi}]")
    return raw


def _require_str(raw: Any, label: str, *, allow_empty: bool = False, max_len: int = 4096) -> str:
    if type(raw) is not str:
        raise SelectorEditPlanFailure(f"{label} must be a strict str")
    if not allow_empty and not raw.strip():
        raise SelectorEditPlanFailure(f"{label} must be non-empty")
    if len(raw) > max_len:
        raise SelectorEditPlanFailure(f"{label} exceeds max length {max_len}")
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
            raise SelectorEditPlanFailure(f"{label} contains non-finite float")
    elif isinstance(obj, int):
        if abs(obj) > 10**18:
            raise SelectorEditPlanFailure(f"{label} contains huge unbounded integer")
    elif isinstance(obj, Mapping):
        for k, v in obj.items():
            _check_finite_numbers(v, f"{label}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _check_finite_numbers(v, f"{label}[{i}]")


def parse_iso_utc(raw: Any, label: str) -> datetime:
    s = _require_str(raw, label, max_len=64).strip()
    if not _ISO_UTC_RE.match(s):
        raise SelectorEditPlanFailure(f"{label} must be strict ISO-8601 UTC")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise SelectorEditPlanFailure(f"{label} invalid timestamp: {exc}") from exc
    return dt.astimezone(timezone.utc)


def _norm_key(raw: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", raw.lower())


def _norm_format(raw: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "", _pg_normalize_surface(raw))
    aliases = {"yml": "yaml", "htm": "xml", "xhtml": "xml", "tsv": "csv", "cfg": "ini", "conf": "ini"}
    return aliases.get(s, s)


def _norm_operation(raw: str) -> str:
    s = _pg_normalize_surface(raw).replace("-", "_").replace(" ", "_")
    s = re.sub(r"_+", "_", s).strip("_")
    return s


def _norm_status(raw: str) -> str:
    s = _pg_normalize_surface(raw).replace("-", "_").replace(" ", "_")
    return re.sub(r"_+", "_", s).strip("_")


def _is_favourable_claim(label: str | None) -> bool:
    if not label:
        return False
    compact = _norm_key(label)
    if compact in _FAVOURABLE_CLAIM_TOKENS:
        return True
    return any(tok in compact for tok in ("nochange", "noconflict", "allapplied", "seamless", "safetoapply", "noop"))


def _validate_policy(raw: Mapping[str, Any] | None, label: str = "policy") -> dict[str, Any]:
    if raw is None:
        return dict(_DEFAULT_POLICY)
    pol = _require_mapping(raw, label)
    _check_allowed_keys(pol, _POLICY_ALLOWED_KEYS, label)
    _check_finite_numbers(pol, label)
    out = dict(_DEFAULT_POLICY)
    if "schema" in pol and _require_str(pol["schema"], f"{label}.schema") != POLICY_SCHEMA:
        raise SelectorEditPlanFailure(f"{label}.schema must be {POLICY_SCHEMA}")
    if "min_document_count" in pol:
        out["min_document_count"] = _require_int(pol["min_document_count"], f"{label}.min_document_count", lo=1)
    if "max_records" in pol:
        out["max_records"] = _require_int(pol["max_records"], f"{label}.max_records", lo=1)
    if "max_edits" in pol:
        out["max_edits"] = _require_int(pol["max_edits"], f"{label}.max_edits", lo=1)
    if "max_ast_depth" in pol:
        out["max_ast_depth"] = _require_int(pol["max_ast_depth"], f"{label}.max_ast_depth", lo=1, hi=_MAX_AST_NODES)
    for bkey in (
        "require_all_inventories",
        "require_seals",
        "require_digest_binding",
        "require_plan_bound_consent",
        "require_type_preservation",
        "allow_silent_type_coercion",
        "allow_write_without_consent",
        "allow_unverified_diff",
        "allow_conflicting_edits",
        "allow_delete_missing_as_success",
        "allow_absence_claim",
        "allow_regex_non_stdlib_parse",
        "allow_selector_eval",
        "trust_supplied_counts",
    ):
        if bkey in pol:
            out[bkey] = _require_bool(pol[bkey], f"{label}.{bkey}")
    for must_true in (
        "require_all_inventories",
        "require_seals",
        "require_digest_binding",
        "require_plan_bound_consent",
        "require_type_preservation",
    ):
        if not out[must_true]:
            raise SelectorEditPlanFailure(f"{label}.{must_true} cannot be weakened to False")
    for must_false in (
        "allow_silent_type_coercion",
        "allow_write_without_consent",
        "allow_unverified_diff",
        "allow_conflicting_edits",
        "allow_delete_missing_as_success",
        "allow_absence_claim",
        "allow_regex_non_stdlib_parse",
        "allow_selector_eval",
        "trust_supplied_counts",
    ):
        if out[must_false]:
            raise SelectorEditPlanFailure(f"{label}.{must_false} cannot be enabled")
    return out


# ---------------------------------------------------------------------------
# Pure-function document flattening, path traversal, edit & diff engine
# ---------------------------------------------------------------------------


def flatten_leaf_paths(data: Any, prefix: str = "$") -> dict[str, Any]:
    """Flatten parsed structured data into deterministic ``{path: value}`` leaf map."""
    out: dict[str, Any] = {}
    if isinstance(data, Mapping):
        if not data:
            out[prefix] = {}
            return out
        for k in sorted(data.keys()):
            child_path = f"{prefix}.{k}"
            out.update(flatten_leaf_paths(data[k], child_path))
    elif isinstance(data, list):
        if not data:
            out[prefix] = []
            return out
        for idx, item in enumerate(data):
            out.update(flatten_leaf_paths(item, f"{prefix}[{idx}]"))
    else:
        out[prefix] = data
    return out


def compute_remainder_digest(unchanged_map: Mapping[str, Any]) -> str:
    """Compute SHA-256 digest over the unchanged remainder of a document."""
    raw = _canonical_json({k: unchanged_map[k] for k in sorted(unchanged_map.keys())})
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _detect_type_coercion(existing_type: str | None, declared_type: str | None, new_value: Any) -> str | None:
    """Return a refusal/reason string if type preservation is violated, else None."""
    new_type = _strict_type_name(new_value)
    if declared_type is not None:
        if declared_type not in STRICT_VALUE_TYPES:
            return f"undeclared_value_type:{declared_type}"
        if new_type != declared_type:
            if declared_type == "bool" and new_type == "str" and str(new_value).strip().lower() in _BOOL_STR_SET:
                return "string_bool_coercion_blocked"
            if declared_type in ("int", "float") and new_type == "str" and _NUMBER_STR_RE.match(str(new_value).strip()):
                return "number_as_string_coercion_blocked"
            if declared_type == "int" and new_type == "bool":
                return "bool_as_int_coercion_blocked"
            return f"declared_type_mismatch:{declared_type}->{new_type}"
    if existing_type is not None and existing_type != "null":
        if existing_type == "bool" and new_type == "str" and str(new_value).strip().lower() in _BOOL_STR_SET:
            return "string_bool_coercion_blocked"
        if existing_type in ("int", "float") and new_type == "str" and _NUMBER_STR_RE.match(str(new_value).strip()):
            return "number_as_string_coercion_blocked"
        if existing_type == "int" and new_type == "bool":
            return "bool_as_int_coercion_blocked"
        if existing_type != new_type:
            return f"existing_type_mismatch:{existing_type}->{new_type}"
    return None


def _resolve_parent_and_key(data: Any, ast_nodes: Sequence[Mapping[str, Any]]) -> tuple[Any, str | int | None, bool, Any, str | None]:
    """Return ``(parent, leaf_key, exists, current_value, error)``."""
    if not ast_nodes:
        return None, None, False, None, "empty_ast"
    cur = data
    for node in ast_nodes[:-1]:
        kind = node["kind"]
        if kind == "dot":
            if not isinstance(cur, Mapping):
                return None, None, False, None, "wrong_type_parent"
            k = node["key"]
            if k not in cur:
                return None, None, False, None, "missing_parent"
            cur = cur[k]
        elif kind == "index":
            if not isinstance(cur, list):
                return None, None, False, None, "wrong_type_parent"
            idx = node["index"]
            if idx < -len(cur) or idx >= len(cur):
                return None, None, False, None, "missing_parent"
            cur = cur[idx]
        else:
            return None, None, False, None, "unsupported_edit_ast_kind"
    last = ast_nodes[-1]
    if last["kind"] == "dot":
        if not isinstance(cur, Mapping):
            return cur, last["key"], False, None, "wrong_type_parent"
        k = last["key"]
        return cur, k, (k in cur), cur.get(k), None
    if last["kind"] == "index":
        if not isinstance(cur, list):
            return cur, last["index"], False, None, "wrong_type_parent"
        idx = last["index"]
        if -len(cur) <= idx < len(cur):
            return cur, idx, True, cur[idx], None
        return cur, idx, False, None, None
    return None, None, False, None, "unsupported_edit_ast_kind"


def _paths_conflict(path_a: str, path_b: str) -> bool:
    if path_a == path_b:
        return True
    if path_a.startswith(path_b + ".") or path_a.startswith(path_b + "["):
        return True
    if path_b.startswith(path_a + ".") or path_b.startswith(path_a + "["):
        return True
    return False


def apply_single_edit_pure(
    data: Any,
    *,
    operation: str,
    ast_nodes: Sequence[Mapping[str, Any]],
    has_new_value: bool = False,
    new_value: Any = None,
    declared_type: str | None = None,
) -> dict[str, Any]:
    """Apply one structured edit as a PURE function (returns deep copy, never mutates input)."""
    cloned = copy.deepcopy(data)
    if operation not in EDIT_OPERATIONS:
        return {"status": "blocked", "reason": f"undeclared_operation:{operation}", "doc": cloned, "before_exists": False, "before_value": None, "after_exists": False, "after_value": None}

    parent, leaf_key, exists, cur_val, err = _resolve_parent_and_key(cloned, ast_nodes)
    if err == "wrong_type_parent":
        return {"status": "blocked", "reason": "wrong_type_parent_blocked", "doc": cloned, "before_exists": False, "before_value": None, "after_exists": False, "after_value": None}
    if err == "missing_parent":
        if operation == "delete":
            return {"status": "no_op", "reason": "no_op_missing_path", "doc": cloned, "before_exists": False, "before_value": None, "after_exists": False, "after_value": None}
        return {"status": "blocked", "reason": "missing_parent_blocked", "doc": cloned, "before_exists": False, "before_value": None, "after_exists": False, "after_value": None}
    if err is not None:
        return {"status": "blocked", "reason": err, "doc": cloned, "before_exists": False, "before_value": None, "after_exists": False, "after_value": None}

    before_val = copy.deepcopy(cur_val) if exists else None
    before_type = _strict_type_name(before_val) if exists else None

    if operation == "delete":
        if not exists:
            return {"status": "no_op", "reason": "no_op_missing_path", "doc": cloned, "before_exists": False, "before_value": None, "after_exists": False, "after_value": None}
        if isinstance(parent, dict) and type(leaf_key) is str:
            del parent[leaf_key]
        elif isinstance(parent, list) and type(leaf_key) is int:
            del parent[leaf_key]
        else:
            return {"status": "blocked", "reason": "wrong_type_parent_blocked", "doc": cloned, "before_exists": True, "before_value": before_val, "after_exists": True, "after_value": before_val}
        return {"status": "applied", "reason": "deleted", "doc": cloned, "before_exists": True, "before_value": before_val, "after_exists": False, "after_value": None}

    if not has_new_value:
        return {"status": "blocked", "reason": "missing_new_value", "doc": cloned, "before_exists": exists, "before_value": before_val, "after_exists": exists, "after_value": before_val}

    if operation == "set":
        if not exists:
            return {"status": "blocked", "reason": "set_missing_target_use_insert", "doc": cloned, "before_exists": False, "before_value": None, "after_exists": False, "after_value": None}
        coerc = _detect_type_coercion(before_type, declared_type, new_value)
        if coerc is not None:
            return {"status": "blocked", "reason": coerc, "doc": cloned, "before_exists": True, "before_value": before_val, "after_exists": True, "after_value": before_val}
        if isinstance(parent, dict) and type(leaf_key) is str:
            parent[leaf_key] = copy.deepcopy(new_value)
        elif isinstance(parent, list) and type(leaf_key) is int:
            parent[leaf_key] = copy.deepcopy(new_value)
        else:
            return {"status": "blocked", "reason": "wrong_type_parent_blocked", "doc": cloned, "before_exists": True, "before_value": before_val, "after_exists": True, "after_value": before_val}
        return {"status": "applied", "reason": "set_applied", "doc": cloned, "before_exists": True, "before_value": before_val, "after_exists": True, "after_value": copy.deepcopy(new_value)}

    if operation == "insert":
        if exists:
            return {"status": "blocked", "reason": "insert_target_already_exists", "doc": cloned, "before_exists": True, "before_value": before_val, "after_exists": True, "after_value": before_val}
        coerc = _detect_type_coercion(None, declared_type, new_value)
        if coerc is not None:
            return {"status": "blocked", "reason": coerc, "doc": cloned, "before_exists": False, "before_value": None, "after_exists": False, "after_value": None}
        if isinstance(parent, dict) and type(leaf_key) is str:
            parent[leaf_key] = copy.deepcopy(new_value)
        else:
            return {"status": "blocked", "reason": "wrong_type_parent_blocked", "doc": cloned, "before_exists": False, "before_value": None, "after_exists": False, "after_value": None}
        return {"status": "applied", "reason": "insert_applied", "doc": cloned, "before_exists": False, "before_value": None, "after_exists": True, "after_value": copy.deepcopy(new_value)}

    if operation == "append":
        if not exists or not isinstance(cur_val, list):
            return {"status": "blocked", "reason": "append_requires_existing_array", "doc": cloned, "before_exists": exists, "before_value": before_val, "after_exists": exists, "after_value": before_val}
        coerc = _detect_type_coercion(None, declared_type, new_value)
        if coerc is not None:
            return {"status": "blocked", "reason": coerc, "doc": cloned, "before_exists": True, "before_value": before_val, "after_exists": True, "after_value": before_val}
        cur_val.append(copy.deepcopy(new_value))
        return {"status": "applied", "reason": "append_applied", "doc": cloned, "before_exists": True, "before_value": before_val, "after_exists": True, "after_value": copy.deepcopy(cur_val)}

    return {"status": "blocked", "reason": "unsupported_operation", "doc": cloned, "before_exists": exists, "before_value": before_val, "after_exists": exists, "after_value": before_val}


def apply_plan_atomic_file(
    target_path: str | Path,
    *,
    report: Mapping[str, Any],
    source_kwargs: Mapping[str, Any],
    new_content: str,
) -> dict[str, Any]:
    """Optional offline scratch atomic replace requiring verified plan-bound consent.

    Never writes unless:
    1. ``report`` seal verifies and re-derivation matches ``source_kwargs``;
    2. ``verdict == "edit_plan_complete_verified"`` and consent is bound to ``plan_digest``;
    3. On-disk SHA-256 equals the planned ``source_digest`` (else stale — refuses write).
    """
    rep = _require_mapping(report, "report")
    chk = verify_report_seal(rep, source_kwargs=source_kwargs)
    if not chk["seal_valid"] or not chk["source_binding_verified"]:
        raise SelectorEditPlanFailure("Refusing write: forged or mismatched edit plan report")
    if rep.get("verdict") != "edit_plan_complete_verified":
        raise SelectorEditPlanFailure(f"Refusing write: edit plan verdict is {rep.get('verdict')!r}")
    if not rep.get("consent_bound"):
        raise SelectorEditPlanFailure("Refusing write: plan-bound consent missing")

    p = Path(target_path)
    if not p.exists():
        raise SelectorEditPlanFailure("Refusing write: target file does not exist")
    disk_dig = compute_text_digest(p.read_text(encoding="utf-8"))
    docs = rep.get("document_results") or []
    if len(docs) != 1 or docs[0].get("source_digest") != disk_dig:
        raise SelectorEditPlanFailure("Refusing write: source file changed since plan (stale)")

    # Verify serialized new_content matches planned after_digest!
    after_dig = compute_text_digest(new_content)
    if docs[0].get("after_digest") != after_dig:
        raise SelectorEditPlanFailure("Refusing write: new_content digest does not match planned after_digest")

    fd, tmp_name = tempfile.mkstemp(dir=str(p.parent), prefix=".sep_atomic_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(new_content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, p)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return {"written": True, "after_digest": after_dig, "absence_claimable": False}


# ---------------------------------------------------------------------------
# Record builders (deterministic, sealed)
# ---------------------------------------------------------------------------


def build_format_record(
    *,
    format_id: str,
    plan_id: str,
    format_name: str,
    recorded_at_utc: str,
    parser_kind: str = "stdlib",
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": FORMAT_SCHEMA,
        "format_id": _require_str(format_id, "format_id", max_len=128),
        "query_id": _require_str(plan_id, "plan_id", max_len=128),
        "format_name": _require_str(format_name, "format_name", max_len=64),
        "parser_kind": _require_str(parser_kind, "parser_kind", max_len=32),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["format_seal"] = compute_format_seal(rec)
    return rec


def build_source_digest_record(
    *,
    digest_id: str,
    plan_id: str,
    document_id: str,
    source_digest: str,
    observed_digest: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": SOURCE_DIGEST_SCHEMA,
        "digest_id": _require_str(digest_id, "digest_id", max_len=128),
        "plan_id": _require_str(plan_id, "plan_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "source_digest": _require_str(source_digest, "source_digest", max_len=128),
        "observed_digest": _require_str(observed_digest, "observed_digest", max_len=128),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["digest_seal"] = compute_source_digest_seal(rec)
    return rec


def build_document_record(
    *,
    document_id: str,
    plan_id: str,
    label: str,
    format_id: str,
    format_name: str,
    source_text: str,
    source_digest: str | None = None,
    expected_digest: str | None = None,
    declared_after_digest: str | None = None,
    claimed_label: str | None = None,
    rationale_text: str = "Document edit plan preview verified and reconciled for declared format.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    computed = compute_text_digest(source_text)
    sd = computed if source_digest is None else _require_str(source_digest, "source_digest", max_len=128)
    ed = computed if expected_digest is None else _require_str(expected_digest, "expected_digest", max_len=128)
    rec = {
        "schema": DOCUMENT_SCHEMA,
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "plan_id": _require_str(plan_id, "plan_id", max_len=128),
        "label": _require_str(label, "label", max_len=128),
        "format_id": _require_str(format_id, "format_id", max_len=128),
        "format_name": _require_str(format_name, "format_name", max_len=64),
        "source_text": _require_str(source_text, "source_text", allow_empty=True, max_len=65536),
        "source_digest": sd,
        "expected_digest": ed,
        "declared_after_digest": _opt_str(declared_after_digest, "declared_after_digest", max_len=128),
        "claimed_label": _opt_str(claimed_label, "claimed_label", max_len=128),
        "rationale_text": _require_str(rationale_text, "rationale_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["document_seal"] = compute_document_seal(rec)
    return rec


def build_edit_op_record(
    *,
    edit_id: str,
    plan_id: str,
    document_id: str,
    order: int,
    operation: str,
    selector_expr: str,
    target_path: str,
    recorded_at_utc: str,
    declared_type: str | None = None,
    has_new_value: bool = False,
    new_value: Any = None,
    claimed_status: str | None = None,
    rationale_text: str = "Edit plan operation verified and bound to declared selector.",
    expected_present: bool = True,
) -> dict[str, Any]:
    _check_finite_numbers(new_value, "new_value")
    rec = {
        "schema": EDIT_OP_SCHEMA,
        "edit_id": _require_str(edit_id, "edit_id", max_len=128),
        "plan_id": _require_str(plan_id, "plan_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "order": _require_int(order, "order", lo=1, hi=10_000),
        "operation": _require_str(operation, "operation", max_len=64),
        "selector_expr": _require_str(selector_expr, "selector_expr", max_len=512),
        "target_path": _require_str(target_path, "target_path", max_len=256),
        "declared_type": _opt_str(declared_type, "declared_type", max_len=32),
        "has_new_value": _require_bool(has_new_value, "has_new_value"),
        "new_value": new_value if has_new_value else None,
        "claimed_status": _opt_str(claimed_status, "claimed_status", max_len=64),
        "rationale_text": _require_str(rationale_text, "rationale_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["edit_seal"] = compute_edit_op_seal(rec)
    return rec


def build_target_path_record(
    *,
    path_id: str,
    plan_id: str,
    document_id: str,
    edit_id: str,
    target_path: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": TARGET_PATH_SCHEMA,
        "path_id": _require_str(path_id, "path_id", max_len=128),
        "plan_id": _require_str(plan_id, "plan_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "edit_id": _require_str(edit_id, "edit_id", max_len=128),
        "target_path": _require_str(target_path, "target_path", max_len=256),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["path_seal"] = compute_target_path_seal(rec)
    return rec


def build_value_snapshot_record(
    *,
    snapshot_id: str,
    plan_id: str,
    document_id: str,
    edit_id: str,
    role: str,
    exists: bool,
    value_type: str,
    value_digest: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": VALUE_SNAPSHOT_SCHEMA,
        "snapshot_id": _require_str(snapshot_id, "snapshot_id", max_len=128),
        "plan_id": _require_str(plan_id, "plan_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "edit_id": _require_str(edit_id, "edit_id", max_len=128),
        "role": _require_str(role, "role", max_len=16),
        "exists": _require_bool(exists, "exists"),
        "value_type": _require_str(value_type, "value_type", max_len=32),
        "value_digest": _require_str(value_digest, "value_digest", max_len=128),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["snapshot_seal"] = compute_value_snapshot_seal(rec)
    return rec


def build_changed_path_record(
    *,
    change_id: str,
    plan_id: str,
    document_id: str,
    path: str,
    operation: str,
    before_type: str,
    after_type: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": CHANGED_PATH_SCHEMA,
        "change_id": _require_str(change_id, "change_id", max_len=128),
        "plan_id": _require_str(plan_id, "plan_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "path": _require_str(path, "path", max_len=256),
        "operation": _require_str(operation, "operation", max_len=64),
        "before_type": _require_str(before_type, "before_type", max_len=32),
        "after_type": _require_str(after_type, "after_type", max_len=32),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["change_seal"] = compute_changed_path_seal(rec)
    return rec


def build_unchanged_remainder_record(
    *,
    remainder_id: str,
    plan_id: str,
    document_id: str,
    paths: Sequence[str],
    remainder_digest: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    plist = sorted(_require_str(p, "paths[]", max_len=256) for p in paths)
    rec = {
        "schema": UNCHANGED_REMAINDER_SCHEMA,
        "remainder_id": _require_str(remainder_id, "remainder_id", max_len=128),
        "plan_id": _require_str(plan_id, "plan_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "path_count": len(plist),
        "remainder_digest": _require_str(remainder_digest, "remainder_digest", max_len=128),
        "paths": plist,
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["remainder_seal"] = compute_unchanged_remainder_seal(rec)
    return rec


def build_conflict_record(
    *,
    conflict_id: str,
    plan_id: str,
    document_id: str,
    path: str,
    edit_ids: Sequence[str],
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": CONFLICT_SCHEMA,
        "conflict_id": _require_str(conflict_id, "conflict_id", max_len=128),
        "plan_id": _require_str(plan_id, "plan_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "path": _require_str(path, "path", max_len=256),
        "edit_ids": sorted(_require_str(e, "edit_ids[]", max_len=128) for e in edit_ids),
        "reason_text": _require_str(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["conflict_seal"] = compute_conflict_seal(rec)
    return rec


def build_apply_step_record(
    *,
    step_id: str,
    plan_id: str,
    edit_id: str,
    status: str,
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": APPLY_STEP_SCHEMA,
        "step_id": _require_str(step_id, "step_id", max_len=128),
        "plan_id": _require_str(plan_id, "plan_id", max_len=128),
        "edit_id": _require_str(edit_id, "edit_id", max_len=128),
        "status": _require_str(status, "status", max_len=32),
        "reason_text": _require_str(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["step_seal"] = compute_apply_step_seal(rec)
    return rec


def build_consent_record(
    *,
    consent_id: str,
    plan_id: str,
    plan_digest: str,
    approver_id: str,
    approved: bool,
    recorded_at_utc: str,
    rationale_text: str = "Consent approved and bound to declared plan digest.",
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": CONSENT_SCHEMA,
        "consent_id": _require_str(consent_id, "consent_id", max_len=128),
        "plan_id": _require_str(plan_id, "plan_id", max_len=128),
        "plan_digest": _require_str(plan_digest, "plan_digest", max_len=128),
        "approver_id": _require_str(approver_id, "approver_id", max_len=128),
        "approved": _require_bool(approved, "approved"),
        "rationale_text": _require_str(rationale_text, "rationale_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["consent_seal"] = compute_consent_seal(rec)
    return rec


def build_stale_plan_record(
    *,
    stale_id: str,
    plan_id: str,
    document_id: str,
    source_digest: str,
    observed_digest: str,
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    rec = {
        "schema": STALE_PLAN_SCHEMA,
        "stale_id": _require_str(stale_id, "stale_id", max_len=128),
        "plan_id": _require_str(plan_id, "plan_id", max_len=128),
        "document_id": _require_str(document_id, "document_id", max_len=128),
        "source_digest": _require_str(source_digest, "source_digest", max_len=128),
        "observed_digest": _require_str(observed_digest, "observed_digest", max_len=128),
        "reason_text": _require_str(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "expected_present": _require_bool(expected_present, "expected_present"),
    }
    rec["stale_seal"] = compute_stale_plan_seal(rec)
    return rec


def build_inventory_record(
    *,
    inventory_id: str,
    plan_id: str,
    recorded_at_utc: str,
    expected_document_ids: Sequence[str] | None = None,
    expected_format_ids: Sequence[str] | None = None,
    expected_source_digest_ids: Sequence[str] | None = None,
    expected_ast_node_ids: Sequence[str] | None = None,
    expected_edit_op_ids: Sequence[str] | None = None,
    expected_target_path_ids: Sequence[str] | None = None,
    expected_before_value_ids: Sequence[str] | None = None,
    expected_after_value_ids: Sequence[str] | None = None,
    expected_changed_path_ids: Sequence[str] | None = None,
    expected_unchanged_remainder_ids: Sequence[str] | None = None,
    expected_conflicting_edit_ids: Sequence[str] | None = None,
    expected_applied_ids: Sequence[str] | None = None,
    expected_unapplied_ids: Sequence[str] | None = None,
    expected_consent_bound_ids: Sequence[str] | None = None,
    expected_stale_plan_ids: Sequence[str] | None = None,
    zero_changes_expected: bool = False,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_str(inventory_id, "inventory_id", max_len=128),
        "plan_id": _require_str(plan_id, "plan_id", max_len=128),
        "inventory_label": _opt_str(inventory_label, "inventory_label", max_len=128),
        "recorded_at_utc": _require_str(recorded_at_utc, "recorded_at_utc", max_len=64),
        "zero_changes_expected": _require_bool(zero_changes_expected, "zero_changes_expected"),
    }
    vals = {
        "expected_document_ids": expected_document_ids,
        "expected_format_ids": expected_format_ids,
        "expected_source_digest_ids": expected_source_digest_ids,
        "expected_ast_node_ids": expected_ast_node_ids,
        "expected_edit_op_ids": expected_edit_op_ids,
        "expected_target_path_ids": expected_target_path_ids,
        "expected_before_value_ids": expected_before_value_ids,
        "expected_after_value_ids": expected_after_value_ids,
        "expected_changed_path_ids": expected_changed_path_ids,
        "expected_unchanged_remainder_ids": expected_unchanged_remainder_ids,
        "expected_conflicting_edit_ids": expected_conflicting_edit_ids,
        "expected_applied_ids": expected_applied_ids,
        "expected_unapplied_ids": expected_unapplied_ids,
        "expected_consent_bound_ids": expected_consent_bound_ids,
        "expected_stale_plan_ids": expected_stale_plan_ids,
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
# Core evaluator (pure preview + optional recorded apply reconciliation)
# ---------------------------------------------------------------------------


def evaluate_selector_edit_plan(
    *,
    plan_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    formats: Sequence[Mapping[str, Any]] | None = None,
    source_digests: Sequence[Mapping[str, Any]] | None = None,
    ast_nodes: Sequence[Mapping[str, Any]] | None = None,
    documents: Sequence[Mapping[str, Any]] | None = None,
    edit_ops: Sequence[Mapping[str, Any]] | None = None,
    target_paths: Sequence[Mapping[str, Any]] | None = None,
    before_values: Sequence[Mapping[str, Any]] | None = None,
    after_values: Sequence[Mapping[str, Any]] | None = None,
    changed_paths: Sequence[Mapping[str, Any]] | None = None,
    unchanged_remainders: Sequence[Mapping[str, Any]] | None = None,
    conflicting_edits: Sequence[Mapping[str, Any]] | None = None,
    applied_records: Sequence[Mapping[str, Any]] | None = None,
    unapplied_records: Sequence[Mapping[str, Any]] | None = None,
    consent_records: Sequence[Mapping[str, Any]] | None = None,
    stale_plan_records: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    absence_claimed: bool = False,
    apply_requested: bool = False,
) -> dict[str, Any]:
    """Evaluate a selector-bound edit plan preview and (if requested) recorded apply state."""
    eff_policy = _validate_policy(policy, "policy")
    if reference_policy is not None:
        ref_pol = _validate_policy(reference_policy, "reference_policy")
        if eff_policy["min_document_count"] < ref_pol["min_document_count"]:
            raise SelectorEditPlanFailure("policy.min_document_count weaker than reference_policy")
        if eff_policy["max_records"] > ref_pol["max_records"]:
            raise SelectorEditPlanFailure("policy.max_records weaker than reference_policy")
        if eff_policy["max_edits"] > ref_pol["max_edits"]:
            raise SelectorEditPlanFailure("policy.max_edits weaker than reference_policy")
        if eff_policy["max_ast_depth"] > ref_pol["max_ast_depth"]:
            raise SelectorEditPlanFailure("policy.max_ast_depth weaker than reference_policy")

    pid = _opt_str(plan_id, "plan_id", max_len=128) or "unknown-plan"
    abs_claim = _require_bool(absence_claimed, "absence_claimed")
    apply_req = _require_bool(apply_requested, "apply_requested")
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

    # Redact identifier-shaped labels (incl. home paths) on EVERY verdict!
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

    def _as_seq(raw: Any, label: str, *, max_len: int | None = None) -> list[Mapping[str, Any]]:
        if raw is None:
            return []
        if not isinstance(raw, (list, tuple)):
            raise SelectorEditPlanFailure(f"{label} must be a list/tuple or None")
        lim = eff_policy["max_records"] if max_len is None else max_len
        if len(raw) > lim:
            raise SelectorEditPlanFailure(f"{label} exceeds limit ({lim})")
        out: list[Mapping[str, Any]] = []
        for idx, item in enumerate(raw):
            m = _require_mapping(item, f"{label}[{idx}]")
            _check_finite_numbers(m, f"{label}[{idx}]")
            out.append(m)
        return out

    fmt_raw = _as_seq(formats, "formats")
    sdg_raw = _as_seq(source_digests, "source_digests")
    ast_raw = _as_seq(ast_nodes, "ast_nodes")
    doc_raw = _as_seq(documents, "documents")
    edt_raw = _as_seq(edit_ops, "edit_ops", max_len=eff_policy["max_edits"])
    tpt_raw = _as_seq(target_paths, "target_paths")
    bef_raw = _as_seq(before_values, "before_values")
    aft_raw = _as_seq(after_values, "after_values")
    chg_raw = _as_seq(changed_paths, "changed_paths")
    rem_raw = _as_seq(unchanged_remainders, "unchanged_remainders")
    cnf_raw = _as_seq(conflicting_edits, "conflicting_edits")
    app_raw = _as_seq(applied_records, "applied_records")
    una_raw = _as_seq(unapplied_records, "unapplied_records")
    cns_raw = _as_seq(consent_records, "consent_records")
    stl_raw = _as_seq(stale_plan_records, "stale_plan_records")

    missing_inv_count = 0
    unsealed_count = 0
    unsupported_format_count = 0
    unsupported_selector_count = 0
    ambiguous_polarity_count = 0
    label_only_inv = False
    zero_changes_expected = False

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

    def _check_owner(rec: Mapping[str, Any], owner_key: str, label: str) -> bool:
        if rec.get(owner_key) != pid:
            refusals.append("cross_plan_replay_refused")
            contradictions.append(f"cross_plan_owner:{label}")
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

    # Inventory validation (all 15 inventories)
    inv_map: dict[str, Any] | None = None
    if inventory is None:
        missing_inv_count += 1
        reasons.append("missing_inventory")
    else:
        inv_raw = _require_mapping(inventory, "inventory")
        _check_allowed_keys(inv_raw, _INVENTORY_KEYS, "inventory")
        _check_finite_numbers(inv_raw, "inventory")
        if inv_raw.get("schema") != INVENTORY_SCHEMA:
            raise SelectorEditPlanFailure(f"inventory.schema must be {INVENTORY_SCHEMA}")
        inv_map = dict(inv_raw)
        _check_seal(inv_map, "inventory_seal", compute_inventory_seal, "inventory")
        _check_owner(inv_map, "plan_id", "inventory")
        if inv_map.get("inventory_label") is not None:
            ilbl = _require_str(inv_map["inventory_label"], "inventory.inventory_label")
            _scan_text(ilbl, "inventory_label")
            _, ilbl_red = _shared_redact_identifier_label(ilbl)
            if ilbl_red:
                inv_map["inventory_label"] = "[REDACTED_IDENTIFIER_LABEL]"
                refusals.append("identifier_label_refused")
                contradictions.append("identifier_label_redacted:inventory_label")
        zero_changes_expected = _require_bool(inv_map.get("zero_changes_expected", False), "inventory.zero_changes_expected")
        for list_k, cnt_k in _INV_PAIRS:
            lst = inv_map.get(list_k)
            cnt = inv_map.get(cnt_k)
            if lst is None or cnt is None:
                label_only_inv = True
                reasons.append("label_only_inventory_unverified")
                caveats.append(f"inventory_missing:{list_k}")
                continue
            if not isinstance(lst, (list, tuple)):
                raise SelectorEditPlanFailure(f"inventory.{list_k} must be a list")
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
                    contradictions.append(f"author_inventory_smaller_than_reference:{list_k}")

    def _load_aux(
        raw_list: list[Mapping[str, Any]],
        allowed_keys: frozenset[str],
        schema: str,
        id_field: str,
        owner_field: str,
        seal_field: str,
        seal_fn: Any,
        label: str,
    ) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for idx, m in enumerate(raw_list):
            _check_allowed_keys(m, allowed_keys, f"{label}[{idx}]")
            if m.get("schema") != schema:
                raise SelectorEditPlanFailure(f"{label}[{idx}].schema must be {schema}")
            rid = _require_str(m.get(id_field), f"{label}[{idx}].{id_field}", max_len=128)
            _scan_text(rid, f"{label}:{rid}")
            _check_seal(m, seal_field, seal_fn, f"{label}:{rid}")
            _check_owner(m, owner_field, f"{label}:{rid}")
            _check_ts(m, f"{label}[{idx}].recorded_at_utc")
            _require_bool(m.get("expected_present"), f"{label}[{idx}].expected_present")
            if rid in out:
                refusals.append(f"duplicate_{label}_refused")
                contradictions.append(f"duplicate:{label}:{rid}")
                continue
            out[rid] = dict(m)
        return out

    fmt_map = _load_aux(fmt_raw, _FORMAT_ALLOWED_KEYS, FORMAT_SCHEMA, "format_id", "query_id", "format_seal", compute_format_seal, "formats")
    for fid, fm in fmt_map.items():
        fname = _norm_format(_require_str(fm.get("format_name"), f"formats[{fid}].format_name", max_len=64))
        fm["_norm_format"] = fname
        if fname in NON_STDLIB_DESCOPED_FORMATS:
            unsupported_format_count += 1
            reasons.append("unsupported_non_stdlib_format")
            caveats.append(f"non_stdlib_format:{fname}:{fid}")
        elif fname not in STDLIB_FORMATS:
            unsupported_format_count += 1
            reasons.append("undeclared_format")
            caveats.append(f"undeclared_format:{fid}")

    sdg_map = _load_aux(sdg_raw, _SRC_DIG_ALLOWED_KEYS, SOURCE_DIGEST_SCHEMA, "digest_id", "plan_id", "digest_seal", compute_source_digest_seal, "source_digests")
    ast_map = _load_aux(ast_raw, _AST_NODE_ALLOWED_KEYS, AST_NODE_SCHEMA, "node_id", "query_id", "node_seal", compute_ast_node_seal, "ast_nodes")
    for nid, am in ast_map.items():
        akind = _pg_normalize_surface(_require_str(am.get("kind"), f"ast_nodes[{nid}].kind", max_len=32))
        if akind not in AST_NODE_KINDS:
            unsupported_selector_count += 1
            reasons.append("out_of_inventory_ast_node_kind")
            contradictions.append(f"invalid_ast_kind:{nid}")
        am["_kind"] = akind

    tpt_map = _load_aux(tpt_raw, _TARGET_PATH_ALLOWED_KEYS, TARGET_PATH_SCHEMA, "path_id", "plan_id", "path_seal", compute_target_path_seal, "target_paths")
    bef_map = _load_aux(bef_raw, _VALUE_SNAP_ALLOWED_KEYS, VALUE_SNAPSHOT_SCHEMA, "snapshot_id", "plan_id", "snapshot_seal", compute_value_snapshot_seal, "before_values")
    aft_map = _load_aux(aft_raw, _VALUE_SNAP_ALLOWED_KEYS, VALUE_SNAPSHOT_SCHEMA, "snapshot_id", "plan_id", "snapshot_seal", compute_value_snapshot_seal, "after_values")
    chg_map = _load_aux(chg_raw, _CHANGED_PATH_ALLOWED_KEYS, CHANGED_PATH_SCHEMA, "change_id", "plan_id", "change_seal", compute_changed_path_seal, "changed_paths")
    rem_map = _load_aux(rem_raw, _UNCHANGED_ALLOWED_KEYS, UNCHANGED_REMAINDER_SCHEMA, "remainder_id", "plan_id", "remainder_seal", compute_unchanged_remainder_seal, "unchanged_remainders")
    cnf_map = _load_aux(cnf_raw, _CONFLICT_ALLOWED_KEYS, CONFLICT_SCHEMA, "conflict_id", "plan_id", "conflict_seal", compute_conflict_seal, "conflicting_edits")
    app_map = _load_aux(app_raw, _APPLY_STEP_ALLOWED_KEYS, APPLY_STEP_SCHEMA, "step_id", "plan_id", "step_seal", compute_apply_step_seal, "applied_records")
    una_map = _load_aux(una_raw, _APPLY_STEP_ALLOWED_KEYS, APPLY_STEP_SCHEMA, "step_id", "plan_id", "step_seal", compute_apply_step_seal, "unapplied_records")
    cns_map = _load_aux(cns_raw, _CONSENT_ALLOWED_KEYS, CONSENT_SCHEMA, "consent_id", "plan_id", "consent_seal", compute_consent_seal, "consent_records")
    stl_map = _load_aux(stl_raw, _STALE_ALLOWED_KEYS, STALE_PLAN_SCHEMA, "stale_id", "plan_id", "stale_seal", compute_stale_plan_seal, "stale_plan_records")

    # Load documents & parse cleanly (never mutating source!)
    doc_map: dict[str, dict[str, Any]] = {}
    parsed_docs: dict[str, Any] = {}
    working_docs: dict[str, Any] = {}
    doc_before_leaves: dict[str, dict[str, Any]] = {}
    detected_stale_docs: set[str] = set()
    doc_fav_claimed = False
    doc_labels_echo: dict[str, str] = {}

    for idx, m in enumerate(doc_raw):
        _check_allowed_keys(m, _DOC_ALLOWED_KEYS, f"documents[{idx}]")
        if m.get("schema") != DOCUMENT_SCHEMA:
            raise SelectorEditPlanFailure(f"documents[{idx}].schema must be {DOCUMENT_SCHEMA}")
        did = _require_str(m.get("document_id"), f"documents[{idx}].document_id", max_len=128)
        _scan_text(did, f"document:{did}")
        _check_seal(m, "document_seal", compute_document_seal, f"document:{did}")
        _check_owner(m, "plan_id", f"document:{did}")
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
            doc_labels_echo[did] = str(safe_dlbl)
        else:
            doc_labels_echo[did] = lbl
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

        if fmt_id not in fmt_map:
            missing_inv_count += 1
            reasons.append("ghost_format_ref")
        elif fmt_map[fmt_id]["_norm_format"] != fmt_norm:
            refusals.append("substituted_format_refused")
            contradictions.append(f"format_mismatch:{did}")

        actual_text_dig = compute_text_digest(src_text)
        if actual_text_dig != src_dig:
            refusals.append("source_text_digest_mismatch_refused")
            contradictions.append(f"source_text_digest_mismatch:{did}")
        if src_dig != exp_dig or actual_text_dig != exp_dig:
            detected_stale_docs.add(did)
            reasons.append("stale_plan_source_digest")

        # Polarity check on rationale_text (closed set, strict_affirmed)
        r_pol = analyze_closed_polarity(
            rtxt,
            role="generic",
            extra_allowed_terms=_SEP_EXTRA_AFFIRMED_TERMS + (did, lbl),
            strict_affirmed=True,
        )
        if r_pol.polarity == "negated":
            refusals.append("negated_edit_plan_rationale_refused")
            contradictions.append(f"negated_rationale:{did}")
        elif r_pol.polarity == "degenerate":
            refusals.append("degenerate_rationale_refused")
            contradictions.append(f"degenerate_rationale:{did}")
        elif r_pol.polarity != "affirmed":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_edit_plan_polarity")
            caveats.append(f"rationale_polarity:{did}:{r_pol.shape}")

        if fmt_norm in NON_STDLIB_DESCOPED_FORMATS:
            unsupported_format_count += 1
            reasons.append("unsupported_non_stdlib_format")
        elif fmt_norm not in STDLIB_FORMATS:
            unsupported_format_count += 1
            reasons.append("undeclared_format")
        else:
            pdoc, dups_found, parse_err, xml_meta = _parse_document(fmt_norm, src_text)
            if xml_meta.get("redacted_attribute_count", 0) > 0:
                refusals.append("secret_shape_detected_refused")
                contradictions.append(f"secret_shape:xml_attr:{did}")
            if dups_found:
                refusals.append("duplicate_keys_in_source_refused")
                contradictions.append(f"duplicate_keys:{did}")
            if parse_err is not None:
                reasons.append("document_parse_failure")
                caveats.append(f"parse_failure:{did}:{parse_err}")
            else:
                parsed_docs[did] = pdoc
                working_docs[did] = copy.deepcopy(pdoc)
                doc_before_leaves[did] = flatten_leaf_paths(pdoc)
        doc_map[did] = dict(m)

    # Load edit_ops (sorted by recorded order!)
    edit_map: dict[str, dict[str, Any]] = {}
    for idx, m in enumerate(edt_raw):
        _check_allowed_keys(m, _EDIT_OP_ALLOWED_KEYS, f"edit_ops[{idx}]")
        if m.get("schema") != EDIT_OP_SCHEMA:
            raise SelectorEditPlanFailure(f"edit_ops[{idx}].schema must be {EDIT_OP_SCHEMA}")
        eid = _require_str(m.get("edit_id"), f"edit_ops[{idx}].edit_id", max_len=128)
        _scan_text(eid, f"edit:{eid}")
        _check_seal(m, "edit_seal", compute_edit_op_seal, f"edit:{eid}")
        _check_owner(m, "plan_id", f"edit:{eid}")
        _check_ts(m, f"edit_ops[{idx}].recorded_at_utc")
        _require_bool(m.get("expected_present"), f"edit_ops[{idx}].expected_present")
        if eid in edit_map:
            refusals.append("duplicate_edit_op_refused")
            contradictions.append(f"duplicate_edit:{eid}")
            continue
        raw_op = _require_str(m.get("operation"), f"edit_ops[{idx}].operation", max_len=64)
        op_norm = _norm_operation(raw_op)
        if op_norm not in EDIT_OPERATIONS:
            refusals.append("undeclared_operation_refused")
            contradictions.append(f"undeclared_operation:{eid}:{op_norm}")
        rtxt = _require_str(m.get("rationale_text"), f"edit_ops[{idx}].rationale_text", max_len=512)
        _scan_text(rtxt, f"edit_rationale:{eid}")
        if _pg_is_degenerate_text(rtxt):
            refusals.append("degenerate_rationale_refused")
            contradictions.append(f"degenerate_edit_rationale:{eid}")
        e_pol = analyze_closed_polarity(
            rtxt,
            role="generic",
            extra_allowed_terms=_SEP_EXTRA_AFFIRMED_TERMS + (eid, op_norm),
            strict_affirmed=True,
        )
        if e_pol.polarity == "negated":
            refusals.append("negated_edit_plan_rationale_refused")
            contradictions.append(f"negated_edit_rationale:{eid}")
        elif e_pol.polarity == "degenerate":
            refusals.append("degenerate_rationale_refused")
            contradictions.append(f"degenerate_edit_rationale:{eid}")
        elif e_pol.polarity != "affirmed":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_edit_plan_polarity")
            caveats.append(f"edit_rationale_polarity:{eid}:{e_pol.shape}")
        edit_map[eid] = {**dict(m), "_norm_op": op_norm}

    ordered_edits = sorted(edit_map.values(), key=lambda x: (int(x["order"]), str(x["edit_id"])))
    plan_digest = compute_plan_digest(plan_id=pid, documents=list(doc_map.values()), edit_ops=ordered_edits)

    # Detect conflicting edits (same path or parent/child overlap within same document)
    detected_conflict_eids: set[str] = set()
    detected_conflict_pairs: list[tuple[str, str, list[str]]] = []
    for i in range(len(ordered_edits)):
        ea = ordered_edits[i]
        for j in range(i + 1, len(ordered_edits)):
            eb = ordered_edits[j]
            if ea["document_id"] == eb["document_id"] and _paths_conflict(str(ea["target_path"]), str(eb["target_path"])):
                detected_conflict_eids.add(str(ea["edit_id"]))
                detected_conflict_eids.add(str(eb["edit_id"]))
                detected_conflict_pairs.append(
                    (str(ea["document_id"]), str(ea["target_path"]), sorted([str(ea["edit_id"]), str(eb["edit_id"])]))
                )
    if detected_conflict_eids:
        refusals.append("conflicting_edits_refused")
        contradictions.append(f"conflicting_edits:{sorted(detected_conflict_eids)}")

    # Plan-bound consent verification (separate recorded step bound to exact plan_digest!)
    consent_bound = False
    for cid, cm in cns_map.items():
        if not _DIGEST_RE.match(str(cm.get("plan_digest", ""))):
            refusals.append("invalid_consent_digest_refused")
            contradictions.append(f"invalid_consent_digest:{cid}")
            continue
        if cm.get("plan_digest") != plan_digest:
            refusals.append("consent_plan_digest_mismatch_refused")
            contradictions.append(f"consent_digest_mismatch:{cid}")
            continue
        c_pol = analyze_closed_polarity(
            str(cm.get("rationale_text", "")),
            role="generic",
            extra_allowed_terms=_SEP_EXTRA_AFFIRMED_TERMS + (cid,),
            strict_affirmed=True,
        )
        if c_pol.polarity == "negated":
            refusals.append("negated_consent_rationale_refused")
            contradictions.append(f"negated_consent:{cid}")
        elif c_pol.polarity != "affirmed":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_consent_polarity")
            caveats.append(f"consent_polarity:{cid}:{c_pol.shape}")
        if _require_bool(cm.get("approved"), f"consent_records[{cid}].approved"):
            consent_bound = True
        else:
            refusals.append("unapproved_consent_refused")
            contradictions.append(f"consent_not_approved:{cid}")

    if apply_req and not consent_bound:
        refusals.append("write_without_plan_bound_consent_refused")
        contradictions.append("apply_requested_without_bound_consent")

    # Apply edits purely in memory & compute exact diff + unchanged remainder digests!
    applied_eids: set[str] = set()
    unapplied_eids: set[str] = set()
    stale_eids: set[str] = set()
    no_op_eids: set[str] = set()
    edit_results: list[dict[str, Any]] = []
    declared_target_paths_by_doc: dict[str, set[str]] = {did: set() for did in doc_map}

    for em in ordered_edits:
        eid = str(em["edit_id"])
        did = str(em["document_id"])
        op = em["_norm_op"]
        tpath = str(em["target_path"])
        sel_expr = str(em["selector_expr"])
        declared_type = em.get("declared_type")
        claimed_st = _norm_status(str(em["claimed_status"])) if em.get("claimed_status") else None

        if did not in doc_map:
            missing_inv_count += 1
            reasons.append("edit_ghost_document_ref")
            unapplied_eids.add(eid)
            continue

        declared_target_paths_by_doc[did].add(tpath)
        parsed_ast, sel_err = parse_selector_ast(sel_expr, query_id=pid, max_depth=eff_policy["max_ast_depth"])
        if sel_err is not None:
            unsupported_selector_count += 1
            reasons.append(f"unsupported_selector:{sel_err}")
            unapplied_eids.add(eid)
            continue

        # Ensure target_path matches canonical AST path (no path/selector drift!).
        derived_path = "$" + "".join(
            f".{n['key']}" if n["kind"] == "dot" else f"[{n['index']}]" if n["kind"] == "index" else ""
            for n in parsed_ast
        )
        if tpath != derived_path:
            refusals.append("target_path_selector_mismatch_refused")
            contradictions.append(f"target_path_mismatch:{eid}:claimed={tpath}:derived={derived_path}")
            unapplied_eids.add(eid)
            continue

        if did in detected_stale_docs:
            stale_eids.add(eid)
            edit_results.append({
                "edit_id": eid, "document_id": did, "order": int(em["order"]),
                "operation": op, "target_path": tpath, "status": "stale",
                "reason": "source_digest_changed_since_plan",
                "before_exists": False, "before_type": "missing", "before_digest": compute_value_digest(None, exists=False),
                "after_exists": False, "after_type": "missing", "after_digest": compute_value_digest(None, exists=False),
                "absence_claimable": False,
            })
            continue

        if eid in detected_conflict_eids:
            edit_results.append({
                "edit_id": eid, "document_id": did, "order": int(em["order"]),
                "operation": op, "target_path": tpath, "status": "conflicting",
                "reason": "conflicting_target_path",
                "before_exists": False, "before_type": "missing", "before_digest": compute_value_digest(None, exists=False),
                "after_exists": False, "after_type": "missing", "after_digest": compute_value_digest(None, exists=False),
                "absence_claimable": False,
            })
            continue

        if did not in working_docs or op not in EDIT_OPERATIONS:
            unapplied_eids.add(eid)
            continue

        res = apply_single_edit_pure(
            working_docs[did],
            operation=op,
            ast_nodes=parsed_ast,
            has_new_value=bool(em.get("has_new_value", False)),
            new_value=em.get("new_value"),
            declared_type=declared_type,
        )
        b_ex = bool(res["before_exists"])
        a_ex = bool(res["after_exists"])
        b_tp = _strict_type_name(res["before_value"]) if b_ex else "missing"
        a_tp = _strict_type_name(res["after_value"]) if a_ex else "missing"
        b_dig = compute_value_digest(res["before_value"], exists=b_ex)
        a_dig = compute_value_digest(res["after_value"], exists=a_ex)

        if res["status"] == "applied":
            working_docs[did] = res["doc"]
            applied_eids.add(eid)
        elif res["status"] == "no_op":
            no_op_eids.add(eid)
            unapplied_eids.add(eid)
            reasons.append("delete_missing_path_no_op")
            if claimed_st in ("applied", "success", "deleted", "complete"):
                refusals.append("delete_missing_claimed_success_refused")
                contradictions.append(f"delete_missing_claimed_applied:{eid}")
        else:
            unapplied_eids.add(eid)
            refusals.append(res["reason"])
            contradictions.append(f"edit_blocked:{eid}:{res['reason']}")

        if claimed_st == "applied" and res["status"] != "applied":
            refusals.append("claimed_applied_contradiction_refused")
            contradictions.append(f"claimed_applied_but_{res['status']}:{eid}")

        edit_results.append({
            "edit_id": eid, "document_id": did, "order": int(em["order"]),
            "operation": op, "target_path": tpath, "status": res["status"],
            "reason": res["reason"],
            "before_exists": b_ex, "before_type": b_tp, "before_digest": b_dig,
            "after_exists": a_ex, "after_type": a_tp, "after_digest": a_dig,
            "absence_claimable": False,
        })

    # Reconcile diff honesty: changed_paths + unchanged_remainder == whole document!
    doc_results: list[dict[str, Any]] = []
    derived_changed_paths: set[tuple[str, str]] = set()
    derived_unchanged_digests: dict[str, tuple[list[str], str]] = {}

    for did, dm in doc_map.items():
        if did not in doc_before_leaves or did not in working_docs:
            doc_results.append({
                "document_id": did, "label": doc_labels_echo[did],
                "format_name": _norm_format(str(dm.get("format_name"))),
                "source_digest": dm.get("source_digest"),
                "after_digest": None, "changed_path_count": 0, "unchanged_path_count": 0,
                "remainder_digest": None, "stale": did in detected_stale_docs,
                "absence_claimable": False,
            })
            continue
        before_leaves = doc_before_leaves[did]
        after_leaves = flatten_leaf_paths(working_docs[did])
        all_paths = sorted(set(before_leaves.keys()) | set(after_leaves.keys()))
        chg_p: list[str] = []
        unchg_map: dict[str, Any] = {}
        for pth in all_paths:
            b_has = pth in before_leaves
            a_has = pth in after_leaves
            if b_has != a_has or (b_has and (type(before_leaves[pth]) is not type(after_leaves[pth]) or before_leaves[pth] != after_leaves[pth])):
                chg_p.append(pth)
                derived_changed_paths.add((did, pth))
                # Diff honesty: ANY change outside declared target paths blocks!
                decl_t = declared_target_paths_by_doc.get(did, set())
                if not any(pth == tp or pth.startswith(tp + ".") or pth.startswith(tp + "[") for tp in decl_t):
                    refusals.append("undeclared_path_modified_refused")
                    contradictions.append(f"change_outside_declared_paths:{did}:{pth}")
            else:
                unchg_map[pth] = before_leaves[pth]
        rem_dig = compute_remainder_digest(unchg_map)
        derived_unchanged_digests[did] = (sorted(unchg_map.keys()), rem_dig)
        after_ser = _canonical_json(working_docs[did])
        after_dig = compute_text_digest(after_ser)
        if did not in detected_stale_docs and dm.get("declared_after_digest") and dm.get("declared_after_digest") != after_dig:
            refusals.append("after_digest_mismatch_refused")
            contradictions.append(f"after_digest_mismatch:{did}")
        doc_results.append({
            "document_id": did, "label": doc_labels_echo[did],
            "format_name": _norm_format(str(dm.get("format_name"))),
            "source_digest": dm.get("source_digest"),
            "after_digest": after_dig,
            "changed_paths": chg_p,
            "changed_path_count": len(chg_p),
            "unchanged_path_count": len(unchg_map),
            "remainder_digest": rem_dig,
            "stale": did in detected_stale_docs,
            "absence_claimable": False,
        })

    # Reconcile supplied changed_paths, unchanged_remainders, conflicts, applied/unapplied, stale!
    supplied_changed = {(str(r["document_id"]), str(r["path"])) for r in chg_map.values()}
    if supplied_changed != derived_changed_paths:
        reasons.append("changed_paths_inventory_mismatch")
        for s_pair in sorted(supplied_changed - derived_changed_paths):
            contradictions.append(f"ghost_changed_path:{s_pair[0]}:{s_pair[1]}")

    for _rid, rrec in rem_map.items():
        r_did = str(rrec["document_id"])
        if r_did not in derived_unchanged_digests:
            reasons.append("unchanged_remainder_mismatch")
            continue
        exp_p, exp_d = derived_unchanged_digests[r_did]
        if sorted(rrec.get("paths") or []) != exp_p or rrec.get("remainder_digest") != exp_d:
            refusals.append("unchanged_remainder_digest_mismatch_refused")
            contradictions.append(f"unchanged_remainder_mismatch:{r_did}")

    # Reconcile before/after value snapshots against derived edit results!
    er_by_id = {er["edit_id"]: er for er in edit_results}
    for sid, srec in bef_map.items():
        if str(srec.get("document_id")) not in parsed_docs:
            continue
        er = er_by_id.get(str(srec["edit_id"]))
        if er is None or srec.get("role") != "before" or srec.get("value_digest") != er["before_digest"] or srec.get("value_type") != er["before_type"]:
            refusals.append("value_snapshot_mismatch_refused")
            contradictions.append(f"before_value_mismatch:{sid}")
    for sid, srec in aft_map.items():
        if str(srec.get("document_id")) not in parsed_docs:
            continue
        er = er_by_id.get(str(srec["edit_id"]))
        if er is None or srec.get("role") != "after" or srec.get("value_digest") != er["after_digest"] or srec.get("value_type") != er["after_type"]:
            refusals.append("value_snapshot_mismatch_refused")
            contradictions.append(f"after_value_mismatch:{sid}")

    # Cross-check target_paths records
    for tpid, tprec in tpt_map.items():
        em = edit_map.get(str(tprec["edit_id"]))
        if em is None or tprec.get("target_path") != em.get("target_path") or tprec.get("document_id") != em.get("document_id"):
            refusals.append("target_path_record_mismatch_refused")
            contradictions.append(f"target_path_record_mismatch:{tpid}")

    # Cross-check applied + unapplied + conflicting + stale == declared edits!
    sup_app = {str(r["edit_id"]) for r in app_map.values()}
    sup_una = {str(r["edit_id"]) for r in una_map.values()}
    sup_cnf = {eid for r in cnf_map.values() for eid in (r.get("edit_ids") or [])}
    sup_stl = {str(r["document_id"]) for r in stl_map.values()}
    if sup_app != applied_eids:
        reasons.append("applied_records_mismatch")
    if sup_una != unapplied_eids:
        reasons.append("unapplied_records_mismatch")
    if sup_cnf != detected_conflict_eids:
        reasons.append("conflicting_edit_records_mismatch")
    if sup_stl != detected_stale_docs:
        reasons.append("stale_plan_records_mismatch")

    declared_edit_count = len(edit_map)
    partition_sum = len(applied_eids) + len(unapplied_eids) + len(detected_conflict_eids) + len(stale_eids)
    edits_reconciled = (declared_edit_count == partition_sum) and not (
        (applied_eids & unapplied_eids) or (applied_eids & detected_conflict_eids) or (applied_eids & stale_eids)
    )
    if not edits_reconciled:
        reasons.append("edit_partition_reconciliation_failed")

    # Verify all 15 declared inventories vs actual deduped IDs
    actual_sets: dict[str, set[str]] = {
        "expected_document_ids": set(doc_map.keys()),
        "expected_format_ids": set(fmt_map.keys()),
        "expected_source_digest_ids": set(sdg_map.keys()),
        "expected_ast_node_ids": set(ast_map.keys()),
        "expected_edit_op_ids": set(edit_map.keys()),
        "expected_target_path_ids": set(tpt_map.keys()),
        "expected_before_value_ids": set(bef_map.keys()),
        "expected_after_value_ids": set(aft_map.keys()),
        "expected_changed_path_ids": set(chg_map.keys()),
        "expected_unchanged_remainder_ids": set(rem_map.keys()),
        "expected_conflicting_edit_ids": set(cnf_map.keys()),
        "expected_applied_ids": set(app_map.keys()),
        "expected_unapplied_ids": set(una_map.keys()),
        "expected_consent_bound_ids": set(cns_map.keys()),
        "expected_stale_plan_ids": set(stl_map.keys()),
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

    # Empty changed-path / conflict set on claimed complete/no-op plan => unknown unless zero_changes_expected
    unverified_empty_changes = False
    if len(derived_changed_paths) == 0 and not detected_conflict_eids and len(doc_map) > 0 and not zero_changes_expected:
        unverified_empty_changes = True
        reasons.append("empty_changed_paths_unverified")

    has_issues = bool(detected_conflict_eids or detected_stale_docs or unapplied_eids or unsupported_format_count or unsupported_selector_count)
    global_fav = _is_favourable_claim(lbl_str) or doc_fav_claimed
    if global_fav and has_issues:
        refusals.append("favourable_label_contradicted_refused")
        contradictions.append("favourable_label_contradicted_by_plan_shape")
    elif global_fav:
        refusals.append("favourable_label_uncontradicted_refused")
        contradictions.append("favourable_label_cannot_stand_uncontradicted")

    if len(doc_map) < eff_policy["min_document_count"]:
        reasons.append("below_min_document_count_floor")

    # Derive verdict strictly from shape (never trusting labels!)
    if refusals:
        verdict = "blocked_edit_plan_violation"
    elif unsupported_format_count > 0:
        verdict = "unknown_unsupported_format"
    elif unsupported_selector_count > 0:
        verdict = "unknown_unsupported_selector"
    elif len(doc_map) == 0:
        verdict = "unknown_empty_documents"
        reasons.append("empty_documents")
    elif detected_stale_docs:
        verdict = "unknown_stale_plan"
    elif (
        missing_inv_count > 0
        or label_only_inv
        or unsealed_count > 0
        or not edits_reconciled
        or "whole_scope_missing_reference_inventory" in reasons
        or "below_min_document_count_floor" in reasons
        or "obfuscated_declared_label" in reasons
        or "future_timestamp" in reasons
        or "changed_paths_inventory_mismatch" in reasons
        or "unchanged_remainder_mismatch" in reasons
        or "applied_records_mismatch" in reasons
        or "unapplied_records_mismatch" in reasons
        or "conflicting_edit_records_mismatch" in reasons
        or "stale_plan_records_mismatch" in reasons
    ):
        verdict = "unknown_incomplete"
    elif unverified_empty_changes:
        verdict = "unknown_unverified_empty_changes"
    elif ambiguous_polarity_count > 0:
        verdict = "unknown_polarity"
    elif len(applied_eids) > 0 and len(unapplied_eids) > 0:
        verdict = "partial_edit_plan"
    elif len(no_op_eids) > 0 and len(applied_eids) == 0 and len(unapplied_eids) == len(no_op_eids):
        verdict = "no_op_edit_plan"
    elif len(derived_changed_paths) == 0 and zero_changes_expected:
        verdict = "no_op_edit_plan"
    else:
        # Gate edit_plan_complete_verified through shared record-binding guard!
        _rbg_res = _rbg_verify(
            _RBG_CONTRACTS["selector_edit_plan"],
            {
                "inventory": inv_map,
                "formats": fmt_raw,
                "ast_nodes": ast_raw,
                "documents": doc_raw,
                "edit_ops": edt_raw,
                "consent_records": cns_raw,
            },
            inventory=inv_map,
            as_of_utc=as_of_utc,
        )
        verdict, _rbg_fs = _rbg_guard_complete(
            surface="selector_edit_plan",
            candidate_verdict="edit_plan_complete_verified",
            complete_verdicts=_RBG_CONTRACTS["selector_edit_plan"].complete_verdicts,
            binding_result=_rbg_res,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_polarity",
            blocked_verdict="blocked_edit_plan_violation",
        )
        for _rf in _rbg_fs:
            reasons.append(f"record_binding_{_rf.axis}_{_rf.reason}")
            if _rf.severity == "block":
                refusals.append(f"record_binding_{_rf.reason}")
                contradictions.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")
            else:
                caveats.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")

    denom = {
        "documents_count": len(doc_map),
        "format_count": len(fmt_map),
        "ast_node_count": len(ast_map),
        "declared_edits": declared_edit_count,
        "applied_count": len(applied_eids),
        "unapplied_count": len(unapplied_eids),
        "no_op_count": len(no_op_eids),
        "conflicting_edit_count": len(detected_conflict_eids),
        "stale_edit_count": len(stale_eids),
        "stale_doc_count": len(detected_stale_docs),
        "changed_path_count": len(derived_changed_paths),
        "edits_reconciled": edits_reconciled,
    }
    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "plan_id": pid,
        "plan_digest": plan_digest,
        "verdict": verdict,
        "complete": verdict == "edit_plan_complete_verified",
        "consent_bound": consent_bound,
        "source_mutated": False,
        "absence_claimable": False,
        "offline_records_only": True,
        "live_probe_executed": False,
        "declared_label": lbl_str,
        "declared_scope": scope_str,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "de_scoped_formats": sorted(NON_STDLIB_DESCOPED_FORMATS),
        "stdlib_formats": sorted(STDLIB_FORMATS),
        "denominator": denom,
        "document_results": doc_results,
        "edit_results": edit_results,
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
        raise SelectorEditPlanFailure("Missing report_seal on selector edit plan report")
    seal_ok = supplied == compute_report_seal(rep)
    source_ok = False
    disagreements: list[str] = []
    if source_kwargs is not None:
        rederived = evaluate_selector_edit_plan(**dict(source_kwargs))
        if rederived["verdict"] != rep.get("verdict"):
            disagreements.append("verdict_mismatch")
        if rederived["denominator"] != rep.get("denominator"):
            disagreements.append("denominator_mismatch")
        if rederived["plan_digest"] != rep.get("plan_digest"):
            disagreements.append("plan_digest_mismatch")
        if rederived["report_seal"] != supplied:
            disagreements.append("report_seal_mismatch")
        source_ok = not disagreements
    return {
        "seal_valid": seal_ok,
        "source_binding_verified": source_ok,
        "disagreements": disagreements,
        "absence_claimable": False,
    }


def export_sep_kg_triples(
    report: Mapping[str, Any],
    *,
    source_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    rep = _require_mapping(report, "report")
    pid = str(rep.get("plan_id") or "unknown-plan")
    subj = f"sep:{pid}"
    chk = verify_report_seal(rep, source_kwargs=source_kwargs)

    if source_kwargs is not None:
        if not chk["seal_valid"] or not chk["source_binding_verified"]:
            raise SelectorEditPlanFailure(
                f"Forged or re-sealed edit plan report refused: {chk['disagreements'] or ['seal_invalid']}"
            )
        verified = evaluate_selector_edit_plan(**dict(source_kwargs))
        verdict = verified["verdict"]
        denom = verified["denominator"]
        consent_bound = bool(verified["consent_bound"])
        mode = "source_rederived"
    else:
        if not chk["seal_valid"]:
            raise SelectorEditPlanFailure("Seal verification failed on no-source edit plan export")
        raw_verdict = str(rep.get("verdict") or "unknown_incomplete")
        eres = rep.get("edit_results")
        denom = rep.get("denominator") if isinstance(rep.get("denominator"), Mapping) else {}
        consent_bound = False
        if not isinstance(eres, list) or len(eres) != denom.get("declared_edits"):
            verdict = "unknown_unverified_no_source"
        elif raw_verdict == "edit_plan_complete_verified":
            verdict = "unknown_unverified_no_source"
        else:
            verdict = raw_verdict
        mode = "seal_only_downgraded"

    triples = [
        {"subject": subj, "predicate": "sep_verdict", "object": verdict},
        {"subject": subj, "predicate": "sep_absence_claimable", "object": "false"},
        {"subject": subj, "predicate": "sep_verification_mode", "object": mode},
        {"subject": subj, "predicate": "sep_consent_bound", "object": "true" if consent_bound else "false"},
        {"subject": subj, "predicate": "sep_declared_edits", "object": str(denom.get("declared_edits", 0))},
        {"subject": subj, "predicate": "sep_applied_count", "object": str(denom.get("applied_count", 0))},
        {"subject": subj, "predicate": "sep_unapplied_count", "object": str(denom.get("unapplied_count", 0))},
        {"subject": subj, "predicate": "sep_conflicting_edit_count", "object": str(denom.get("conflicting_edit_count", 0))},
        {"subject": subj, "predicate": "sep_stale_edit_count", "object": str(denom.get("stale_edit_count", 0))},
        {"subject": subj, "predicate": "sep_changed_path_count", "object": str(denom.get("changed_path_count", 0))},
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
        "plan_id": report.get("plan_id"),
        "verdict": verdict,
        "edit_plan_complete_verified": bool(ok and verdict == "edit_plan_complete_verified"),
        "consent_bound": bool(ok and report.get("consent_bound")),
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
        "plan_id": report.get("plan_id"),
        "verdict": verdict,
        "allow_edit_plan_apply": bool(ok and verdict == "edit_plan_complete_verified" and report.get("consent_bound")),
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
        "plan_id": report.get("plan_id"),
        "verdict": verdict,
        "compile_edit_plan_clean": bool(ok and verdict == "edit_plan_complete_verified"),
        "absence_claimable": False,
        "source_binding_verified": chk["source_binding_verified"],
    }
