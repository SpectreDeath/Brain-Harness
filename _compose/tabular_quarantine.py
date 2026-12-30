"""Tabular schema quarantine: invalid rows preserved as evidence (Pylibs #6).

Concept mined from KDnuggets 12 Python libraries 2027 / ``Dataframely``
(``pylibs-mining-2026-12-26.md`` #6):
- Independent pure-stdlib implementation using ``csv`` and ``json`` only;
  no Polars dependency, no code copied, no library adopted. All schemas,
  tabular inputs (CSV/JSONL), prior records, and policies are parsed strictly
  as inert data and are NEVER executed.
- Schemas are declared as versioned, sealed data (``tqsc:``); every row and
  column receives a deterministic verdict. Invalid rows are quarantined as
  evidence with exact rule codes, ``presence_kind`` (``present``/``null``/
  ``missing``/``empty_string``), and SHA-256 ``value_digest`` ONLY — raw
  quarantined values are NEVER exported into reports, projections, or KG
  triples.
- Denominator honesty:
  ``valid_row_count + quarantined_row_count + unparseable_row_count == total_row_count``.
  Any quarantined or unparseable row forces ``partial: true``, ``complete: false``,
  ``claim_blocked: true``, and ``valid_subset_is_whole: false``.
- Strict type handling:
  - In JSONL, string numbers, string bools (``"false"`` truthy trap), bool-as-int,
    float-as-int, ``NaN``/``Infinity``, literal ``"null"``, empty strings, and
    missing keys are strictly distinguished and quarantined or unparseable
    (silent coercion blocked).
  - In CSV, wire cells arrive as text; canonical text matching the declared
    column type parses strictly and is explicitly flagged
    (``coercion_flagged: true``). Non-canonical bool/int/float strings,
    ``NaN``/``Infinity``, ``"null"`` literals, empty strings, and wrong-arity
    rows are quarantined or unparseable — never coerced to ``0``/``False``/``None``.
- Schema changes are versioned: editing a schema under the same version raises
  ``schema_version_conflict``; downgrading raises ``schema_version_downgrade``;
  bumping a version preserves prior verdicts verbatim without retroactive
  relabelling (``prior_verdict_relabelled: false``), and weakening rules flags
  ``schema_weakened_from_prior: true`` and blocks completion.
- Policy floors: unknown keys at every level block fail-closed; ``policy=None``
  uses bounded defaults (never weaker); strict types throughout (no
  string-bools, bool-as-int, floats/NaN/Infinity, negative/zero/huge bounds).
- Unkeyed SHA-256 seals (``tqpl:``, ``tqsc:``, ``tqev:``) are tamper-evident
  checksums against accidental edits and inconsistent re-seals, not keyed
  cryptographic signatures. No-source verify, KG export, and all projections
  cross-check summary counts and denominators against per-row ``row_audits``
  and reject disagreements, missing seals (never raw ``KeyError``), raw value
  smuggling, and favourable-label/scope contradictions.
- ``absence_claimable`` is strictly ``False`` on every verdict, row audit,
  projection, and KG triple.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import math
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "tabular_quarantine.policy/1"
TABLE_SCHEMA = "tabular_quarantine.schema/1"
EVALUATION_SCHEMA = "tabular_quarantine.evaluation/1"
KG_TRIPLES_SCHEMA = "tabular_quarantine.kg_triples/1"

POLICY_SEAL_PREFIX = "tqpl:"
SCHEMA_SEAL_PREFIX = "tqsc:"
EVAL_SEAL_PREFIX = "tqev:"

WIRED_SURFACES: tuple[str, ...] = (
    "corpus_ingest",
    "knowledge_image",
    "budget_ledger",
)
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_polars_runtime",
    "live_dataframely_library",
    "live_parquet_streaming_engine",
    "live_sql_database_connector",
)
VALID_SURFACES: tuple[str, ...] = WIRED_SURFACES + ("generic_fixture",)

FORMAT_KINDS: tuple[str, ...] = ("csv", "jsonl")
COLUMN_TYPES: tuple[str, ...] = ("str", "int", "float", "bool", "iso_utc", "id")
PATTERN_NAMES: tuple[str, ...] = ("ascii_id", "iso_utc", "hex_sha256")
PRESENCE_KINDS: tuple[str, ...] = ("present", "null", "missing", "empty_string")
ROW_STATUSES: tuple[str, ...] = ("valid", "quarantined", "unparseable")

VERDICTS: tuple[str, ...] = (
    "complete_valid",
    "partial_quarantined",
    "partial_unparseable",
    "unknown_empty_dataset",
    "stale_record",
    "incomplete",
)

PARSE_RULES: frozenset[str] = frozenset(
    {
        "jsonl_malformed_json",
        "jsonl_non_object_row",
        "jsonl_duplicate_key",
        "jsonl_non_finite_constant",
        "csv_column_count_mismatch",
        "row_exceeds_max_cell_chars",
    }
)

VIOLATION_RULES: frozenset[str] = PARSE_RULES | frozenset(
    {
        "missing_required_column",
        "null_not_allowed",
        "empty_string_not_allowed",
        "unexpected_column",
        "type_mismatch_string_bool",
        "type_mismatch_string_number",
        "type_mismatch_bool_as_int",
        "type_mismatch_float_as_int",
        "type_mismatch_wrong_type",
        "non_finite_float",
        "non_finite_literal",
        "string_null_literal",
        "non_canonical_bool_text",
        "non_canonical_number_text",
        "out_of_bounds_number",
        "out_of_bounds_length",
        "invalid_enum_value",
        "invalid_timestamp",
        "invalid_identifier",
        "invalid_sha256_hex",
        "duplicate_primary_key",
        "duplicate_row",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "complete",
        "valid",
        "ok",
        "allvalid",
        "noerrors",
    }
)
FLEET_WHOLE_SCOPES: frozenset[str] = frozenset(
    {
        "fleet",
        "whole",
        "wholefleet",
        "all",
        "allrows",
        "alltables",
        "alldatasets",
        "allsurfaces",
        "everything",
        "entire",
        "fleetwide",
        "global",
        "sitewide",
        "complete",
        "full",
        "universe",
        "entirefleet",
        "wholesystem",
    }
)

TABULAR_QUARANTINE_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (tqpl:/tqsc:/tqev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Recorded tabular datasets, schemas, and timestamps are provenance claims, not live database/warehouse attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, row audit, projection, and KG triple; a valid subset never proves the whole dataset or upstream source is clean, and empty input reads unknown_empty_dataset (never clean).",
    "Pure-stdlib csv/jsonl validator only (no Polars dependency); live_polars_runtime, live_dataframely_library, live_parquet_streaming_engine, and live_sql_database_connector are de-scoped pending a separate dependency/bounds decision.",
    "Quarantined rows and unparseable lines are preserved by rule code, presence_kind, and SHA-256 digest only (quarantined_values_exported=false); raw invalid cell contents are never emitted into reports, projections, or KG triples.",
    "In CSV mode, every cell arrives as wire text: canonical text matching the declared column type is parsed strictly and explicitly flagged (coercion_flagged=true); silent coercion is blocked, and non-canonical strings, NaN/Infinity, 'null' literals, and empty strings are quarantined.",
    "max_record_age_seconds is bounded to [60, 604800] (1 minute to 7 days); callers choosing a higher value within that ceiling accept older recorded claims.",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_SAFE_COL_RX = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
_POLICY_SEAL_RX = re.compile(r"^tqpl:[0-9a-f]{64}$")
_SCHEMA_SEAL_RX = re.compile(r"^tqsc:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^tqev:[0-9a-f]{64}$")
_SHA256_REF_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_HEX64_RX = re.compile(r"^[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_CANON_INT_RX = re.compile(r"^-?(?:0|[1-9][0-9]*)$")
_CANON_FLOAT_RX = re.compile(r"^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$")
_NULL_LITERALS: frozenset[str] = frozenset({"null", "none", "nil", "n/a", "na"})
_NON_FINITE_LITERALS: frozenset[str] = frozenset({"nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"})

MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 604_800  # 7 days
MAX_ROWS_CEILING = 100_000
MAX_COLUMNS_CEILING = 500
MAX_CELL_CHARS_CEILING = 65_536
MAX_ABS_INT = 10**18
MAX_ABS_FLOAT = 1e18

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_drop_invalid_rows": False,
    "allow_silent_coercion": False,
    "allow_duplicate_rows": False,
    "allow_schema_weakening": False,
    "allow_quarantined_value_export": False,
    "allow_subset_as_whole": False,
    "skip_stale_check": False,
    "trust_label": False,
    "max_rows": 10_000,
    "max_columns": 100,
    "max_cell_chars": 4_096,
    "max_record_age_seconds": 86_400,
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_SCHEMA_KEYS: frozenset[str] = frozenset(
    {"schema", "schema_id", "schema_version", "primary_key", "allow_extra_columns", "columns", "schema_seal"}
)
ALLOWED_COLUMN_SPEC_KEYS: frozenset[str] = frozenset(
    {"type", "required", "nullable", "allow_empty_string", "min_value", "max_value", "min_length", "max_length", "allowed_values", "pattern_name"}
)
REQUIRED_VIOLATION_KEYS: frozenset[str] = frozenset({"column", "rule", "presence_kind", "value_digest"})
REQUIRED_ROW_AUDIT_KEYS: frozenset[str] = frozenset(
    {"row_index", "row_digest", "status", "coercion_flagged", "primary_key_digest", "violations"}
)
REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "total_row_count",
        "valid_row_count",
        "quarantined_row_count",
        "unparseable_row_count",
        "duplicate_row_count",
        "coercion_flagged_row_count",
        "null_cell_count",
        "missing_cell_count",
        "empty_string_cell_count",
        "dropped_row_count",
    }
)
REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "fleet_id",
        "format_kind",
        "schema_id",
        "schema_version",
        "schema_seal",
        "as_of_utc",
        "captured_at_utc",
        "policy",
        "policy_hash",
        "verdict",
        "partial",
        "complete",
        "claim_blocked",
        "valid_subset_is_whole",
        "quarantined_values_exported",
        "prior_schema_version",
        "prior_evaluation_seal",
        "prior_verdict_preserved",
        "schema_changed_from_prior",
        "schema_weakened_from_prior",
        "prior_verdict_relabelled",
        "denominator",
        "row_audits",
        "quarantined_row_indices",
        "unparseable_row_indices",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
        "reasons",
        "contradictions",
        "label_contradicts_shape",
        "wired_surfaces",
        "de_scoped_surfaces",
        "unwired_surfaces_status",
        "limitations",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)


class TabularQuarantineFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, duplicate, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise TabularQuarantineFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
    if isinstance(data, Mapping):
        for k, v in data.items():
            _assert_finite(v, f"{path}.{k}")
    elif isinstance(data, (list, tuple)):
        for idx, item in enumerate(data):
            _assert_finite(item, f"{path}[{idx}]")


def canonical_json(data: Any) -> str:
    _assert_finite(data)
    try:
        return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except ValueError as exc:
        raise TabularQuarantineFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _digest_ref(tag: str, raw: str) -> str:
    return f"sha256:{sha256_hex(f'{tag}:{raw}')}"


def _digest_value(val: Any, presence_kind: str) -> str:
    if presence_kind == "missing":
        return _digest_ref("missing", "")
    if presence_kind == "null":
        return _digest_ref("null", "")
    if presence_kind == "empty_string":
        return _digest_ref("empty_string", "")
    if isinstance(val, float) and not math.isfinite(val):
        return _digest_ref("non_finite", repr(val))
    return _digest_ref(type(val).__name__, repr(val))


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise TabularQuarantineFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise TabularQuarantineFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise TabularQuarantineFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise TabularQuarantineFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except TabularQuarantineFailure:
        raise
    except Exception as exc:
        raise TabularQuarantineFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_strict_num(val: Any) -> bool:
    if isinstance(val, bool):
        return False
    if isinstance(val, int):
        return abs(val) <= MAX_ABS_INT
    if isinstance(val, float):
        return math.isfinite(val) and abs(val) <= MAX_ABS_FLOAT
    return False


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int) -> int:
    if not _is_strict_int(val):
        raise TabularQuarantineFailure("type_error", f"{field} must be a strict int (got {type(val).__name__})")
    if val < lo or val > hi:
        raise TabularQuarantineFailure("out_of_bounds", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise TabularQuarantineFailure("type_error", f"{field} must be a strict bool (got {type(val).__name__})")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise TabularQuarantineFailure("invalid_identifier", f"{field} must match strict ASCII identifier pattern")
    return val


def _check_col_name(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_COL_RX.match(val):
        raise TabularQuarantineFailure("invalid_column_name", f"{field} must match strict column name pattern")
    return val


def _check_text_opt(val: Any, field: str, *, max_len: int = 256) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise TabularQuarantineFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars) or null")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise TabularQuarantineFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise TabularQuarantineFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise TabularQuarantineFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_schema_seal(table_schema: Mapping[str, Any]) -> str:
    body = {k: v for k, v in table_schema.items() if k != "schema_seal"}
    return f"{SCHEMA_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy uses bounded defaults; unknown keys & flips block."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise TabularQuarantineFailure("type_error", "policy must be an object or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise TabularQuarantineFailure("unknown_policy_key", f"Unknown policy key(s) blocked: {unknown}")
    for k, v in policy.items():
        if v is None:
            raise TabularQuarantineFailure("null_policy_field", f"policy.{k} cannot be null (cannot weaken bounded defaults)")
    if policy.get("schema", POLICY_SCHEMA) != POLICY_SCHEMA:
        raise TabularQuarantineFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    for bkey in (
        "allow_drop_invalid_rows",
        "allow_silent_coercion",
        "allow_duplicate_rows",
        "allow_schema_weakening",
        "allow_quarantined_value_export",
        "allow_subset_as_whole",
        "skip_stale_check",
        "trust_label",
    ):
        bval = _require_strict_bool(policy.get(bkey, False), f"policy.{bkey}")
        if bval is not False:
            raise TabularQuarantineFailure("policy_floor_violation", f"policy.{bkey} cannot be enabled (must be false)")

    return {
        "schema": POLICY_SCHEMA,
        "allow_drop_invalid_rows": False,
        "allow_silent_coercion": False,
        "allow_duplicate_rows": False,
        "allow_schema_weakening": False,
        "allow_quarantined_value_export": False,
        "allow_subset_as_whole": False,
        "skip_stale_check": False,
        "trust_label": False,
        "max_rows": _require_strict_int(
            policy.get("max_rows", DEFAULT_POLICY["max_rows"]),
            "policy.max_rows",
            lo=1,
            hi=MAX_ROWS_CEILING,
        ),
        "max_columns": _require_strict_int(
            policy.get("max_columns", DEFAULT_POLICY["max_columns"]),
            "policy.max_columns",
            lo=1,
            hi=MAX_COLUMNS_CEILING,
        ),
        "max_cell_chars": _require_strict_int(
            policy.get("max_cell_chars", DEFAULT_POLICY["max_cell_chars"]),
            "policy.max_cell_chars",
            lo=1,
            hi=MAX_CELL_CHARS_CEILING,
        ),
        "max_record_age_seconds": _require_strict_int(
            policy.get("max_record_age_seconds", DEFAULT_POLICY["max_record_age_seconds"]),
            "policy.max_record_age_seconds",
            lo=MAX_RECORD_AGE_FLOOR,
            hi=MAX_RECORD_AGE_CEILING,
        ),
    }


def _normalize_column_spec(name: str, raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise TabularQuarantineFailure("type_error", f"columns.{name} must be an object")
    uk = sorted(set(raw.keys()) - ALLOWED_COLUMN_SPEC_KEYS)
    if uk:
        raise TabularQuarantineFailure("unknown_key", f"Unknown key(s) in columns.{name}: {uk}")
    ctype = raw.get("type")
    if not isinstance(ctype, str) or ctype not in COLUMN_TYPES:
        raise TabularQuarantineFailure("invalid_column_type", f"columns.{name}.type must be one of {COLUMN_TYPES}")
    req = _require_strict_bool(raw.get("required", True), f"columns.{name}.required")
    nullable = _require_strict_bool(raw.get("nullable", False), f"columns.{name}.nullable")
    allow_empty = _require_strict_bool(raw.get("allow_empty_string", False), f"columns.{name}.allow_empty_string")
    min_v = raw.get("min_value")
    max_v = raw.get("max_value")
    if min_v is not None:
        if ctype == "int":
            min_v = _require_strict_int(min_v, f"columns.{name}.min_value", lo=-MAX_ABS_INT, hi=MAX_ABS_INT)
        elif ctype == "float":
            if not _is_strict_num(min_v):
                raise TabularQuarantineFailure("type_error", f"columns.{name}.min_value must be finite number")
            min_v = float(min_v)
        else:
            raise TabularQuarantineFailure("invalid_column_spec", f"columns.{name}.min_value only valid for int/float")
    if max_v is not None:
        if ctype == "int":
            max_v = _require_strict_int(max_v, f"columns.{name}.max_value", lo=-MAX_ABS_INT, hi=MAX_ABS_INT)
        elif ctype == "float":
            if not _is_strict_num(max_v):
                raise TabularQuarantineFailure("type_error", f"columns.{name}.max_value must be finite number")
            max_v = float(max_v)
        else:
            raise TabularQuarantineFailure("invalid_column_spec", f"columns.{name}.max_value only valid for int/float")
    if min_v is not None and max_v is not None and min_v > max_v:
        raise TabularQuarantineFailure("invalid_column_spec", f"columns.{name}.min_value > max_value")

    min_len = raw.get("min_length")
    max_len = raw.get("max_length")
    if min_len is not None:
        min_len = _require_strict_int(min_len, f"columns.{name}.min_length", lo=0, hi=MAX_CELL_CHARS_CEILING)
    if max_len is not None:
        max_len = _require_strict_int(max_len, f"columns.{name}.max_length", lo=0, hi=MAX_CELL_CHARS_CEILING)
    if min_len is not None and max_len is not None and min_len > max_len:
        raise TabularQuarantineFailure("invalid_column_spec", f"columns.{name}.min_length > max_length")

    allowed_vals = raw.get("allowed_values")
    norm_allowed: list[Any] | None = None
    if allowed_vals is not None:
        if not isinstance(allowed_vals, list) or not allowed_vals:
            raise TabularQuarantineFailure("invalid_column_spec", f"columns.{name}.allowed_values must be a non-empty list")
        norm_allowed = []
        for item in allowed_vals:
            if ctype == "int" and not _is_strict_int(item):
                raise TabularQuarantineFailure("type_error", f"columns.{name}.allowed_values contains non-int")
            if ctype == "bool" and not isinstance(item, bool):
                raise TabularQuarantineFailure("type_error", f"columns.{name}.allowed_values contains non-bool")
            if ctype in ("str", "id", "iso_utc") and not isinstance(item, str):
                raise TabularQuarantineFailure("type_error", f"columns.{name}.allowed_values contains non-str")
            if ctype == "float" and not _is_strict_num(item):
                raise TabularQuarantineFailure("type_error", f"columns.{name}.allowed_values contains invalid float")
            norm_allowed.append(item)

    pat = raw.get("pattern_name")
    if pat is not None and (not isinstance(pat, str) or pat not in PATTERN_NAMES):
        raise TabularQuarantineFailure("invalid_column_spec", f"columns.{name}.pattern_name must be one of {PATTERN_NAMES} or null")

    return {
        "type": ctype,
        "required": req,
        "nullable": nullable,
        "allow_empty_string": allow_empty,
        "min_value": min_v,
        "max_value": max_v,
        "min_length": min_len,
        "max_length": max_len,
        "allowed_values": norm_allowed,
        "pattern_name": pat,
    }


def build_table_schema(
    *,
    schema_id: str,
    schema_version: int,
    columns: Mapping[str, Mapping[str, Any]],
    primary_key: Sequence[str] = (),
    allow_extra_columns: bool = False,
) -> dict[str, Any]:
    """Construct and seal a versioned tabular schema as inert data."""
    sid = _check_clean_id(schema_id, "schema_id")
    sver = _require_strict_int(schema_version, "schema_version", lo=1, hi=1_000_000)
    allow_extra = _require_strict_bool(allow_extra_columns, "allow_extra_columns")
    if not isinstance(columns, Mapping) or not columns:
        raise TabularQuarantineFailure("invalid_schema", "columns must be a non-empty object")
    if len(columns) > MAX_COLUMNS_CEILING:
        raise TabularQuarantineFailure("out_of_bounds", f"columns exceeds {MAX_COLUMNS_CEILING}")
    norm_cols: dict[str, dict[str, Any]] = {}
    for cname, cspec in sorted(columns.items()):
        clean_name = _check_col_name(cname, "column name")
        norm_cols[clean_name] = _normalize_column_spec(clean_name, cspec)
    if not isinstance(primary_key, Sequence) or isinstance(primary_key, (str, bytes)):
        raise TabularQuarantineFailure("type_error", "primary_key must be a list of column names")
    pk_list: list[str] = []
    seen_pk: set[str] = set()
    for pk in primary_key:
        pk_c = _check_col_name(pk, "primary_key")
        if pk_c not in norm_cols:
            raise TabularQuarantineFailure("invalid_primary_key", f"primary_key column {pk_c!r} missing from columns")
        if pk_c in seen_pk:
            raise TabularQuarantineFailure("duplicate_primary_key_column", f"Duplicate column in primary_key: {pk_c!r}")
        seen_pk.add(pk_c)
        pk_list.append(pk_c)
    rec: dict[str, Any] = {
        "schema": TABLE_SCHEMA,
        "schema_id": sid,
        "schema_version": sver,
        "primary_key": pk_list,
        "allow_extra_columns": allow_extra,
        "columns": norm_cols,
    }
    rec["schema_seal"] = compute_schema_seal(rec)
    return rec


def _normalize_table_schema_raw(raw: Mapping[str, Any], *, max_columns: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise TabularQuarantineFailure("type_error", "table_schema must be an object or null")
    uk = sorted(set(raw.keys()) - ALLOWED_SCHEMA_KEYS)
    if uk:
        raise TabularQuarantineFailure("unknown_key", f"Unknown key(s) in table_schema: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != TABLE_SCHEMA:
        raise TabularQuarantineFailure("invalid_schema", f"table_schema.schema must be {TABLE_SCHEMA!r}")
    sid = _check_clean_id(raw.get("schema_id"), "table_schema.schema_id")
    sver = _require_strict_int(raw.get("schema_version"), "table_schema.schema_version", lo=1, hi=1_000_000)
    allow_extra = _require_strict_bool(raw.get("allow_extra_columns", False), "table_schema.allow_extra_columns")
    raw_cols = raw.get("columns")
    if not isinstance(raw_cols, Mapping) or not raw_cols:
        raise TabularQuarantineFailure("invalid_schema", "table_schema.columns must be a non-empty object")
    if len(raw_cols) > max_columns:
        raise TabularQuarantineFailure("out_of_bounds", f"table_schema.columns exceeds max_columns={max_columns}")
    norm_cols = {_check_col_name(k, "column name"): _normalize_column_spec(k, v) for k, v in sorted(raw_cols.items())}
    pk_raw = raw.get("primary_key", [])
    if not isinstance(pk_raw, Sequence) or isinstance(pk_raw, (str, bytes)):
        raise TabularQuarantineFailure("type_error", "table_schema.primary_key must be a list")
    pk_list: list[str] = []
    seen_pk: set[str] = set()
    for pk in pk_raw:
        pk_c = _check_col_name(pk, "table_schema.primary_key")
        if pk_c not in norm_cols:
            raise TabularQuarantineFailure("invalid_primary_key", f"primary_key column {pk_c!r} missing from columns")
        if pk_c in seen_pk:
            raise TabularQuarantineFailure("duplicate_primary_key_column", f"Duplicate column in primary_key: {pk_c!r}")
        seen_pk.add(pk_c)
        pk_list.append(pk_c)
    norm: dict[str, Any] = {
        "schema": TABLE_SCHEMA,
        "schema_id": sid,
        "schema_version": sver,
        "primary_key": pk_list,
        "allow_extra_columns": allow_extra,
        "columns": norm_cols,
    }
    seal = raw.get("schema_seal")
    seal_ok = False
    if seal is not None:
        if not isinstance(seal, str) or not _SCHEMA_SEAL_RX.match(seal):
            raise TabularQuarantineFailure("invalid_schema_seal", "table_schema.schema_seal malformed")
        if compute_schema_seal(norm) != seal:
            raise TabularQuarantineFailure("forged_schema_seal", "table_schema.schema_seal mismatch")
        seal_ok = True
    norm["schema_seal"] = seal
    return norm, seal_ok


def _is_schema_weakened(prior: Mapping[str, Any], current: Mapping[str, Any]) -> bool:
    """Detect caller rule weakening across a version bump."""
    if not prior["allow_extra_columns"] and current["allow_extra_columns"]:
        return True
    p_cols = prior["columns"]
    c_cols = current["columns"]
    for cname, p_spec in p_cols.items():
        if cname not in c_cols:
            return True
        c_spec = c_cols[cname]
        if p_spec["required"] and not c_spec["required"]:
            return True
        if not p_spec["nullable"] and c_spec["nullable"]:
            return True
        if not p_spec["allow_empty_string"] and c_spec["allow_empty_string"]:
            return True
        if p_spec["min_value"] is not None and (c_spec["min_value"] is None or c_spec["min_value"] < p_spec["min_value"]):
            return True
        if p_spec["max_value"] is not None and (c_spec["max_value"] is None or c_spec["max_value"] > p_spec["max_value"]):
            return True
        if p_spec["min_length"] is not None and (c_spec["min_length"] is None or c_spec["min_length"] < p_spec["min_length"]):
            return True
        if p_spec["max_length"] is not None and (c_spec["max_length"] is None or c_spec["max_length"] > p_spec["max_length"]):
            return True
        if p_spec["allowed_values"] is not None:
            if c_spec["allowed_values"] is None or not set(c_spec["allowed_values"]).issubset(set(p_spec["allowed_values"])):
                return True
        if p_spec["pattern_name"] is not None and c_spec["pattern_name"] != p_spec["pattern_name"]:
            return True
    if set(prior["primary_key"]) - set(current["primary_key"]):
        return True
    return False


def _make_violation(column: str, rule: str, presence_kind: str, value_digest: str) -> dict[str, str]:
    return {
        "column": column,
        "rule": rule,
        "presence_kind": presence_kind,
        "value_digest": value_digest,
    }


def _check_pattern(val: str, pattern_name: str | None) -> str | None:
    if pattern_name is None:
        return None
    if pattern_name == "ascii_id" and not _SAFE_ID_RX.match(val):
        return "invalid_identifier"
    if pattern_name == "iso_utc":
        try:
            parse_iso_utc(val, "cell")
        except TabularQuarantineFailure:
            return "invalid_timestamp"
    if pattern_name == "hex_sha256" and not _HEX64_RX.match(val):
        return "invalid_sha256_hex"
    return None


def _validate_cell_common(cname: str, spec: Mapping[str, Any], parsed_val: Any) -> list[dict[str, str]]:
    viols: list[dict[str, str]] = []
    ctype = spec["type"]
    vdig = _digest_value(parsed_val, "present")

    if ctype == "int":
        if spec["min_value"] is not None and parsed_val < spec["min_value"]:
            viols.append(_make_violation(cname, "out_of_bounds_number", "present", vdig))
        if spec["max_value"] is not None and parsed_val > spec["max_value"]:
            viols.append(_make_violation(cname, "out_of_bounds_number", "present", vdig))
    elif ctype == "float":
        if spec["min_value"] is not None and parsed_val < spec["min_value"]:
            viols.append(_make_violation(cname, "out_of_bounds_number", "present", vdig))
        if spec["max_value"] is not None and parsed_val > spec["max_value"]:
            viols.append(_make_violation(cname, "out_of_bounds_number", "present", vdig))
    elif ctype in ("str", "id", "iso_utc"):
        if spec["min_length"] is not None and len(parsed_val) < spec["min_length"]:
            viols.append(_make_violation(cname, "out_of_bounds_length", "present", vdig))
        if spec["max_length"] is not None and len(parsed_val) > spec["max_length"]:
            viols.append(_make_violation(cname, "out_of_bounds_length", "present", vdig))
        if ctype == "id" and not _SAFE_ID_RX.match(parsed_val):
            viols.append(_make_violation(cname, "invalid_identifier", "present", vdig))
        if ctype == "iso_utc":
            try:
                parse_iso_utc(parsed_val, cname)
            except TabularQuarantineFailure:
                viols.append(_make_violation(cname, "invalid_timestamp", "present", vdig))
        pat_err = _check_pattern(parsed_val, spec["pattern_name"])
        if pat_err is not None:
            viols.append(_make_violation(cname, pat_err, "present", vdig))

    if spec["allowed_values"] is not None:
        # Strict match preventing bool/int equality (True == 1) trap!
        if not any(type(parsed_val) is type(a) and parsed_val == a for a in spec["allowed_values"]):
            viols.append(_make_violation(cname, "invalid_enum_value", "present", vdig))
    return viols


def _validate_jsonl_cell(cname: str, spec: Mapping[str, Any], raw_val: Any, *, max_cell_chars: int) -> tuple[Any, list[dict[str, str]], dict[str, int]]:
    counters = {"null": 0, "empty": 0}
    if raw_val is None:
        counters["null"] = 1
        if spec["nullable"]:
            return None, [], counters
        return None, [_make_violation(cname, "null_not_allowed", "null", _digest_value(None, "null"))], counters

    vdig = _digest_value(raw_val, "present")
    if isinstance(raw_val, str) and len(raw_val) > max_cell_chars:
        return None, [_make_violation(cname, "row_exceeds_max_cell_chars", "present", vdig)], counters

    ctype = spec["type"]
    if ctype == "bool":
        if isinstance(raw_val, bool):
            return raw_val, _validate_cell_common(cname, spec, raw_val), counters
        if isinstance(raw_val, str):
            return None, [_make_violation(cname, "type_mismatch_string_bool", "present", vdig)], counters
        return None, [_make_violation(cname, "type_mismatch_wrong_type", "present", vdig)], counters

    if ctype == "int":
        if isinstance(raw_val, bool):
            return None, [_make_violation(cname, "type_mismatch_bool_as_int", "present", vdig)], counters
        if isinstance(raw_val, float):
            if not math.isfinite(raw_val):
                return None, [_make_violation(cname, "non_finite_float", "present", vdig)], counters
            return None, [_make_violation(cname, "type_mismatch_float_as_int", "present", vdig)], counters
        if isinstance(raw_val, str):
            return None, [_make_violation(cname, "type_mismatch_string_number", "present", vdig)], counters
        if not isinstance(raw_val, int):
            return None, [_make_violation(cname, "type_mismatch_wrong_type", "present", vdig)], counters
        if abs(raw_val) > MAX_ABS_INT:
            return None, [_make_violation(cname, "out_of_bounds_number", "present", vdig)], counters
        return raw_val, _validate_cell_common(cname, spec, raw_val), counters

    if ctype == "float":
        if isinstance(raw_val, bool):
            return None, [_make_violation(cname, "type_mismatch_bool_as_int", "present", vdig)], counters
        if isinstance(raw_val, str):
            if raw_val.strip().lower() in _NON_FINITE_LITERALS:
                return None, [_make_violation(cname, "non_finite_literal", "present", vdig)], counters
            return None, [_make_violation(cname, "type_mismatch_string_number", "present", vdig)], counters
        if not isinstance(raw_val, (int, float)):
            return None, [_make_violation(cname, "type_mismatch_wrong_type", "present", vdig)], counters
        if isinstance(raw_val, float) and not math.isfinite(raw_val):
            return None, [_make_violation(cname, "non_finite_float", "present", vdig)], counters
        if abs(raw_val) > MAX_ABS_FLOAT:
            return None, [_make_violation(cname, "out_of_bounds_number", "present", vdig)], counters
        fval = float(raw_val)
        return fval, _validate_cell_common(cname, spec, fval), counters

    # str / id / iso_utc
    if not isinstance(raw_val, str):
        return None, [_make_violation(cname, "type_mismatch_wrong_type", "present", vdig)], counters
    if raw_val == "":
        counters["empty"] = 1
        if spec["allow_empty_string"] and ctype == "str":
            return raw_val, _validate_cell_common(cname, spec, raw_val), counters
        return None, [_make_violation(cname, "empty_string_not_allowed", "empty_string", _digest_value("", "empty_string"))], counters
    if ctype != "str" and raw_val.strip().lower() in _NULL_LITERALS:
        return None, [_make_violation(cname, "string_null_literal", "present", vdig)], counters
    return raw_val, _validate_cell_common(cname, spec, raw_val), counters


def _validate_csv_cell(cname: str, spec: Mapping[str, Any], raw_text: str, *, max_cell_chars: int) -> tuple[Any, list[dict[str, str]], bool, dict[str, int]]:
    counters = {"null": 0, "empty": 0}
    if len(raw_text) > max_cell_chars:
        return None, [_make_violation(cname, "row_exceeds_max_cell_chars", "present", _digest_value(raw_text, "present"))], False, counters
    ctype = spec["type"]
    if raw_text == "":
        counters["empty"] = 1
        if spec["allow_empty_string"] and ctype == "str":
            return "", _validate_cell_common(cname, spec, ""), False, counters
        return None, [_make_violation(cname, "empty_string_not_allowed", "empty_string", _digest_value("", "empty_string"))], False, counters

    vdig = _digest_value(raw_text, "present")
    low_strip = raw_text.strip().lower()
    if low_strip in _NULL_LITERALS and ctype != "str":
        return None, [_make_violation(cname, "string_null_literal", "present", vdig)], False, counters
    if low_strip in _NON_FINITE_LITERALS and ctype in ("int", "float"):
        return None, [_make_violation(cname, "non_finite_literal", "present", vdig)], False, counters

    if ctype == "bool":
        if raw_text == "true":
            return True, _validate_cell_common(cname, spec, True), True, counters
        if raw_text == "false":
            return False, _validate_cell_common(cname, spec, False), True, counters
        return None, [_make_violation(cname, "non_canonical_bool_text", "present", vdig)], False, counters

    if ctype == "int":
        if not _CANON_INT_RX.match(raw_text):
            return None, [_make_violation(cname, "non_canonical_number_text", "present", vdig)], False, counters
        # Guard against huge integer DoS (e.g. 10**400 digits).
        if len(raw_text.lstrip("-")) > 19:
            return None, [_make_violation(cname, "out_of_bounds_number", "present", vdig)], False, counters
        ival = int(raw_text)
        if abs(ival) > MAX_ABS_INT:
            return None, [_make_violation(cname, "out_of_bounds_number", "present", vdig)], False, counters
        return ival, _validate_cell_common(cname, spec, ival), True, counters

    if ctype == "float":
        if not _CANON_FLOAT_RX.match(raw_text):
            return None, [_make_violation(cname, "non_canonical_number_text", "present", vdig)], False, counters
        fval = float(raw_text)
        if not math.isfinite(fval) or abs(fval) > MAX_ABS_FLOAT:
            return None, [_make_violation(cname, "out_of_bounds_number", "present", vdig)], False, counters
        return fval, _validate_cell_common(cname, spec, fval), True, counters

    # str / id / iso_utc
    return raw_text, _validate_cell_common(cname, spec, raw_text), False, counters


def _audit_parsed_rows(
    raw_text: str,
    format_kind: str,
    table_schema: Mapping[str, Any],
    *,
    max_rows: int,
    max_cell_chars: int,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    row_audits: list[dict[str, Any]] = []
    cols = table_schema["columns"]
    pk_cols = table_schema["primary_key"]
    allow_extra = table_schema["allow_extra_columns"]

    seen_pks: set[str] = set()
    seen_row_digests: set[str] = set()
    dup_count = 0
    coerced_count = 0
    null_cells = 0
    missing_cells = 0
    empty_cells = 0

    def _finalize_row(
        row_index: int,
        row_digest: str,
        violations: list[dict[str, str]],
        coercion_flagged: bool,
        pk_digest: str | None,
        *,
        is_unparseable: bool = False,
    ) -> None:
        nonlocal dup_count, coerced_count
        if is_unparseable:
            status = "unparseable"
            coercion_flagged = False
        elif violations:
            status = "quarantined"
        else:
            status = "valid"
        if any(v["rule"] in ("duplicate_primary_key", "duplicate_row") for v in violations):
            dup_count += 1
        if coercion_flagged and status == "valid":
            coerced_count += 1
        row_audits.append(
            {
                "row_index": row_index,
                "row_digest": row_digest,
                "status": status,
                "coercion_flagged": bool(coercion_flagged and status == "valid"),
                "primary_key_digest": pk_digest,
                "violations": violations,
            }
        )

    if format_kind == "jsonl":
        lines = raw_text.splitlines()
        non_empty = [ln for ln in lines if ln.strip() != ""]
        if len(non_empty) > max_rows:
            raise TabularQuarantineFailure("out_of_bounds", f"dataset rows ({len(non_empty)}) exceed max_rows={max_rows}")
        for idx, line in enumerate(non_empty, start=1):
            rdig = _digest_ref("jsonl_row", line)
            try:
                obj = strict_loads(line, max_bytes=max(MAX_JSON_BYTES, max_cell_chars * 4))
            except TabularQuarantineFailure as exc:
                rule_map = {
                    "duplicate_json_key": "jsonl_duplicate_key",
                    "non_finite_json": "jsonl_non_finite_constant",
                }
                rule = rule_map.get(exc.code, "jsonl_malformed_json")
                _finalize_row(idx, rdig, [_make_violation("*", rule, "present", rdig)], False, None, is_unparseable=True)
                continue
            if not isinstance(obj, dict):
                _finalize_row(idx, rdig, [_make_violation("*", "jsonl_non_object_row", "present", rdig)], False, None, is_unparseable=True)
                continue

            viols: list[dict[str, str]] = []
            parsed_vals: dict[str, Any] = {}
            if not allow_extra:
                for extra_k in sorted(set(obj.keys()) - set(cols.keys())):
                    viols.append(_make_violation(str(extra_k)[:64] or "*", "unexpected_column", "present", _digest_value(obj[extra_k], "present")))
            for cname, spec in cols.items():
                if cname not in obj:
                    missing_cells += 1
                    if spec["required"]:
                        viols.append(_make_violation(cname, "missing_required_column", "missing", _digest_value(None, "missing")))
                    continue
                pval, cviols, cnt = _validate_jsonl_cell(cname, spec, obj[cname], max_cell_chars=max_cell_chars)
                null_cells += cnt["null"]
                empty_cells += cnt["empty"]
                viols.extend(cviols)
                if not cviols:
                    parsed_vals[cname] = pval

            pk_dig: str | None = None
            if pk_cols and all(pk in parsed_vals for pk in pk_cols):
                pk_dig = _digest_ref("pk", canonical_json([parsed_vals[pk] for pk in pk_cols]))
                if pk_dig in seen_pks:
                    viols.append(_make_violation(",".join(pk_cols), "duplicate_primary_key", "present", pk_dig))
                else:
                    seen_pks.add(pk_dig)
            elif not pk_cols:
                if rdig in seen_row_digests:
                    viols.append(_make_violation("*", "duplicate_row", "present", rdig))
                else:
                    seen_row_digests.add(rdig)

            _finalize_row(idx, rdig, viols, False, pk_dig)
    else:
        # CSV mode
        stripped = raw_text.strip()
        if not stripped:
            return [], {
                "total_row_count": 0,
                "valid_row_count": 0,
                "quarantined_row_count": 0,
                "unparseable_row_count": 0,
                "duplicate_row_count": 0,
                "coercion_flagged_row_count": 0,
                "null_cell_count": 0,
                "missing_cell_count": 0,
                "empty_string_cell_count": 0,
                "dropped_row_count": 0,
            }
        reader = csv.reader(io.StringIO(raw_text, newline=""))
        try:
            header = next(reader)
        except StopIteration:
            header = []
        if not header or any(not h.strip() for h in header):
            raise TabularQuarantineFailure("invalid_csv_header", "CSV header must be non-empty column names")
        if len(header) != len(set(header)):
            raise TabularQuarantineFailure("duplicate_csv_header", "CSV header contains duplicate column names")
        if len(header) > MAX_COLUMNS_CEILING:
            raise TabularQuarantineFailure("out_of_bounds", "CSV header exceeds MAX_COLUMNS_CEILING")

        data_rows = list(reader)
        if len(data_rows) > max_rows:
            raise TabularQuarantineFailure("out_of_bounds", f"dataset rows ({len(data_rows)}) exceed max_rows={max_rows}")

        header_set = set(header)
        for idx, cells in enumerate(data_rows, start=1):
            rdig = _digest_ref("csv_row", canonical_json(cells))
            if len(cells) != len(header):
                _finalize_row(idx, rdig, [_make_violation("*", "csv_column_count_mismatch", "present", rdig)], False, None, is_unparseable=True)
                continue
            row_map = dict(zip(header, cells, strict=True))
            viols = []
            parsed_vals = {}
            any_csv_parse = False
            if not allow_extra:
                for extra_k in sorted(header_set - set(cols.keys())):
                    viols.append(_make_violation(str(extra_k)[:64] or "*", "unexpected_column", "present", _digest_value(row_map[extra_k], "present")))
            for cname, spec in cols.items():
                if cname not in row_map:
                    missing_cells += 1
                    if spec["required"]:
                        viols.append(_make_violation(cname, "missing_required_column", "missing", _digest_value(None, "missing")))
                    continue
                pval, cviols, was_parsed, cnt = _validate_csv_cell(cname, spec, row_map[cname], max_cell_chars=max_cell_chars)
                empty_cells += cnt["empty"]
                viols.extend(cviols)
                if was_parsed:
                    any_csv_parse = True
                if not cviols:
                    parsed_vals[cname] = pval

            pk_dig = None
            if pk_cols and all(pk in parsed_vals for pk in pk_cols):
                pk_dig = _digest_ref("pk", canonical_json([parsed_vals[pk] for pk in pk_cols]))
                if pk_dig in seen_pks:
                    viols.append(_make_violation(",".join(pk_cols), "duplicate_primary_key", "present", pk_dig))
                else:
                    seen_pks.add(pk_dig)
            elif not pk_cols:
                if rdig in seen_row_digests:
                    viols.append(_make_violation("*", "duplicate_row", "present", rdig))
                else:
                    seen_row_digests.add(rdig)

            _finalize_row(idx, rdig, viols, any_csv_parse, pk_dig)

    valid_c = sum(1 for r in row_audits if r["status"] == "valid")
    quar_c = sum(1 for r in row_audits if r["status"] == "quarantined")
    unp_c = sum(1 for r in row_audits if r["status"] == "unparseable")
    denom = {
        "total_row_count": len(row_audits),
        "valid_row_count": valid_c,
        "quarantined_row_count": quar_c,
        "unparseable_row_count": unp_c,
        "duplicate_row_count": dup_count,
        "coercion_flagged_row_count": coerced_count,
        "null_cell_count": null_cells,
        "missing_cell_count": missing_cells,
        "empty_string_cell_count": empty_cells,
        "dropped_row_count": 0,
    }
    return row_audits, denom


def evaluate_tabular_quarantine(
    *,
    run_id: str | None = None,
    surface: str | None = "generic_fixture",
    fleet_id: str | None = "fleet-gov-1",
    format_kind: str | None = None,
    raw_text: str | None = None,
    table_schema: Mapping[str, Any] | None = None,
    prior_schema: Mapping[str, Any] | None = None,
    prior_evaluation: Mapping[str, Any] | None = None,
    captured_at_utc: str | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Validate CSV/JSONL rows against a versioned schema, quarantining invalid rows without leaking raw values."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_surf: str | None = None
    if surface is not None:
        eff_surf = _check_clean_id(surface, "surface")
        if eff_surf not in VALID_SURFACES:
            raise TabularQuarantineFailure("unsupported_surface", f"Unsupported surface {eff_surf!r}")
    eff_fleet = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    eff_fmt: str | None = None
    if format_kind is not None:
        if not isinstance(format_kind, str) or format_kind not in FORMAT_KINDS:
            raise TabularQuarantineFailure("unsupported_format", f"format_kind must be one of {FORMAT_KINDS}")
        eff_fmt = format_kind
    if raw_text is not None:
        if not isinstance(raw_text, str):
            raise TabularQuarantineFailure("type_error", "raw_text must be str or null")
        if len(raw_text.encode("utf-8")) > MAX_JSON_BYTES:
            raise TabularQuarantineFailure("payload_too_large", f"raw_text exceeds {MAX_JSON_BYTES} bytes")

    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)
    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    if as_of_dt is not None and as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        raise TabularQuarantineFailure("future_timestamp", "as_of_utc exceeds current UTC time")
    cap_dt = parse_iso_utc(captured_at_utc, "captured_at_utc") if captured_at_utc is not None else None

    reasons: list[str] = []
    contradictions: list[str] = []

    is_stale = False
    if as_of_dt is not None and cap_dt is not None:
        age_s = (as_of_dt - cap_dt).total_seconds()
        if age_s < -MAX_FUTURE_SKEW_SECONDS:
            raise TabularQuarantineFailure("future_timestamp", "captured_at_utc exceeds as_of_utc")
        if age_s > eff_policy["max_record_age_seconds"]:
            is_stale = True
            reasons.append("stale_record")

    fleet_scope_claim = is_fleet_whole_scope(eff_scope)
    if fleet_scope_claim:
        contradictions.append("subset_presented_as_fleet_whole")
        reasons.append("subset_presented_as_fleet_whole")

    norm_schema: dict[str, Any] | None = None
    schema_sealed = False
    if table_schema is not None:
        norm_schema, schema_sealed = _normalize_table_schema_raw(table_schema, max_columns=eff_policy["max_columns"])

    prior_schema_ver: int | None = None
    prior_eval_seal: str | None = None
    prior_verdict_preserved = False
    schema_changed = False
    schema_weakened = False

    if prior_schema is not None:
        norm_prior, prior_sealed = _normalize_table_schema_raw(prior_schema, max_columns=eff_policy["max_columns"])
        prior_schema_ver = norm_prior["schema_version"]
        if norm_schema is not None:
            if norm_prior["schema_id"] != norm_schema["schema_id"]:
                raise TabularQuarantineFailure("schema_id_mismatch", "prior_schema.schema_id disagrees with table_schema.schema_id")
            if norm_schema["schema_version"] < norm_prior["schema_version"]:
                raise TabularQuarantineFailure("schema_version_downgrade", "schema_version cannot downgrade from prior_schema")
            if norm_schema["schema_version"] == norm_prior["schema_version"]:
                if norm_schema["schema_seal"] != norm_prior["schema_seal"] or not prior_sealed:
                    raise TabularQuarantineFailure("schema_version_conflict", "Schema modified without bumping schema_version")
            else:
                schema_changed = True
                reasons.append("schema_version_changed_from_prior")
                if _is_schema_weakened(norm_prior, norm_schema):
                    schema_weakened = True
                    reasons.append("schema_weakened_from_prior")

    if prior_evaluation is not None:
        _verify_report_internal_consistency(prior_evaluation)
        prior_eval_seal = prior_evaluation["evaluation_seal"]
        prior_verdict_preserved = True
        if prior_schema_ver is None:
            prior_schema_ver = prior_evaluation["schema_version"]
        if norm_schema is not None and (
            prior_evaluation["schema_seal"] != norm_schema["schema_seal"]
            or prior_evaluation["schema_version"] != norm_schema["schema_version"]
        ):
            schema_changed = True
            if "schema_version_changed_from_prior" not in reasons:
                reasons.append("schema_version_changed_from_prior")

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_surf is None:
        reasons.append("missing_surface")
    if eff_fmt is None:
        reasons.append("missing_format_kind")
    if raw_text is None:
        reasons.append("missing_raw_text")
    if norm_schema is None:
        reasons.append("missing_table_schema")
    elif not schema_sealed:
        reasons.append("unsealed_table_schema")
    if as_of_dt is None:
        reasons.append("missing_as_of_utc")
    if cap_dt is None:
        reasons.append("missing_captured_at_utc")

    missing_top = (
        eff_rid is None
        or eff_surf is None
        or eff_fmt is None
        or raw_text is None
        or norm_schema is None
        or not schema_sealed
        or as_of_dt is None
        or cap_dt is None
    )

    row_audits: list[dict[str, Any]] = []
    denom = {k: 0 for k in REQUIRED_DENOMINATOR_KEYS}

    if missing_top or fleet_scope_claim or schema_weakened:
        verdict = "incomplete"
        partial, complete, claim_blocked = True, False, True
    elif is_stale:
        verdict = "stale_record"
        partial, complete, claim_blocked = True, False, True
    else:
        assert raw_text is not None and eff_fmt is not None and norm_schema is not None
        row_audits, denom = _audit_parsed_rows(
            raw_text,
            eff_fmt,
            norm_schema,
            max_rows=eff_policy["max_rows"],
            max_cell_chars=eff_policy["max_cell_chars"],
        )
        if denom["total_row_count"] == 0:
            verdict = "unknown_empty_dataset"
            partial, complete, claim_blocked = True, False, True
            reasons.append("empty_dataset")
        elif denom["unparseable_row_count"] > 0:
            verdict = "partial_unparseable"
            partial, complete, claim_blocked = True, False, True
            reasons.append("unparseable_rows_present")
            if denom["quarantined_row_count"] > 0:
                reasons.append("quarantined_rows_present")
        elif denom["quarantined_row_count"] > 0:
            verdict = "partial_quarantined"
            partial, complete, claim_blocked = True, False, True
            reasons.append("quarantined_rows_present")
        else:
            verdict = "complete_valid"
            partial, complete, claim_blocked = False, True, False

    if eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS and verdict != "complete_valid":
        contradictions.append(f"favourable_label_{_norm_key(eff_lbl)}_contradicts_{verdict}")

    quar_idx = [r["row_index"] for r in row_audits if r["status"] == "quarantined"]
    unp_idx = [r["row_index"] for r in row_audits if r["status"] == "unparseable"]

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="tabular_quarantine",
        candidate_verdict=verdict,
        records={"format_kind": format_kind, "raw_text": raw_text, "table_schema": table_schema},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
    )
    if _rbg_lbl_red and type(declared_label) is str:
        declared_label = _rbg_safe_lbl
    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "unnamed-run",
        "surface": eff_surf or "unknown",
        "fleet_id": eff_fleet or "unknown",
        "format_kind": eff_fmt or "unknown",
        "schema_id": norm_schema["schema_id"] if norm_schema is not None else "unknown",
        "schema_version": norm_schema["schema_version"] if norm_schema is not None else None,
        "schema_seal": norm_schema["schema_seal"] if norm_schema is not None else None,
        "as_of_utc": as_of_utc,
        "captured_at_utc": captured_at_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "partial": partial,
        "complete": complete,
        "claim_blocked": claim_blocked,
        "valid_subset_is_whole": False,
        "quarantined_values_exported": False,
        "prior_schema_version": prior_schema_ver,
        "prior_evaluation_seal": prior_eval_seal,
        "prior_verdict_preserved": prior_verdict_preserved,
        "schema_changed_from_prior": schema_changed,
        "schema_weakened_from_prior": schema_weakened,
        "prior_verdict_relabelled": False,
        "denominator": denom,
        "row_audits": row_audits,
        "quarantined_row_indices": quar_idx,
        "unparseable_row_indices": unp_idx,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "reasons": sorted(set(reasons)),
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": bool(contradictions),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(TABULAR_QUARANTINE_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    """Cross-check seal, policy, schema fields, row audits, denominators, label/scope contradictions, and absence invariants."""
    if not isinstance(report, Mapping):
        raise TabularQuarantineFailure("type_error", "report must be a mapping")
    unknown_keys = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown_keys:
        raise TabularQuarantineFailure("unknown_key", f"Unknown key(s) in evaluation report: {unknown_keys}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise TabularQuarantineFailure("missing_report_fields", f"Evaluation report missing required field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise TabularQuarantineFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "valid_subset_is_whole", "quarantined_values_exported", "prior_verdict_relabelled", "fleet_wide_verified"):
        if report[must_false] is not False:
            raise TabularQuarantineFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in ("seals_are_unkeyed_tamper_evidence", "records_are_claims_not_attestation"):
        if report[must_true] is not True:
            raise TabularQuarantineFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise TabularQuarantineFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise TabularQuarantineFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise TabularQuarantineFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise TabularQuarantineFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if not isinstance(report["limitations"], list) or not report["limitations"] or not all(
        isinstance(x, str) and x.strip() for x in report["limitations"]
    ):
        raise TabularQuarantineFailure("missing_report_fields", "report.limitations must be a non-empty list of strings")
    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise TabularQuarantineFailure("missing_report_fields", "report.wired_surfaces must match WIRED_SURFACES")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise TabularQuarantineFailure("missing_report_fields", "report.de_scoped_surfaces must match DE_SCOPED_SURFACES")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise TabularQuarantineFailure("missing_report_fields", "report.unwired_surfaces_status must map de-scoped surfaces to unknown")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise TabularQuarantineFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")

    for bf in ("partial", "complete", "claim_blocked", "prior_verdict_preserved", "schema_changed_from_prior", "schema_weakened_from_prior", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise TabularQuarantineFailure("type_error", f"report.{bf} must be a strict bool")

    for sf in ("run_id", "surface", "fleet_id", "schema_id", "format_kind"):
        if not isinstance(report[sf], str) or not report[sf].strip():
            raise TabularQuarantineFailure("type_error", f"report.{sf} must be a non-empty str")
    if report["surface"] in DE_SCOPED_SURFACES:
        raise TabularQuarantineFailure("unsupported_surface", f"report.surface cannot be de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES:
        if report["surface"] != "unknown" or verdict == "complete_valid" or "missing_surface" not in report["reasons"]:
            raise TabularQuarantineFailure("unsupported_surface", f"report.surface invalid: {report['surface']!r}")
    if report["format_kind"] not in FORMAT_KINDS:
        if report["format_kind"] != "unknown" or verdict == "complete_valid" or "missing_format_kind" not in report["reasons"]:
            raise TabularQuarantineFailure("unsupported_format", f"report.format_kind invalid: {report['format_kind']!r}")

    if report["schema_version"] is not None:
        _require_strict_int(report["schema_version"], "report.schema_version", lo=1, hi=1_000_000)
    if report["schema_seal"] is not None and (not isinstance(report["schema_seal"], str) or not _SCHEMA_SEAL_RX.match(report["schema_seal"])):
        raise TabularQuarantineFailure("invalid_schema_seal", "report.schema_seal malformed")
    if report["prior_evaluation_seal"] is not None and (not isinstance(report["prior_evaluation_seal"], str) or not _EVAL_SEAL_RX.match(report["prior_evaluation_seal"])):
        raise TabularQuarantineFailure("invalid_evaluation_seal", "report.prior_evaluation_seal malformed")
    if report["prior_schema_version"] is not None:
        _require_strict_int(report["prior_schema_version"], "report.prior_schema_version", lo=1, hi=1_000_000)

    if not isinstance(report["reasons"], list) or not all(isinstance(x, str) and x.strip() for x in report["reasons"]):
        raise TabularQuarantineFailure("type_error", "report.reasons must be a list of non-empty strings")
    if not isinstance(report["contradictions"], list) or not all(isinstance(x, str) and x.strip() for x in report["contradictions"]):
        raise TabularQuarantineFailure("type_error", "report.contradictions must be a list of non-empty strings")

    as_of_dt: datetime | None = None
    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise TabularQuarantineFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")
    if report["captured_at_utc"] is not None:
        cap_dt = parse_iso_utc(report["captured_at_utc"], "report.captured_at_utc")
        if as_of_dt is not None and (cap_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
            raise TabularQuarantineFailure("future_timestamp", "report.captured_at_utc exceeds as_of_utc")

    # Cross-check per-row audits against denominator & summary lists!
    row_audits = report["row_audits"]
    if not isinstance(row_audits, list):
        raise TabularQuarantineFailure("type_error", "report.row_audits must be a list")
    v_cnt = q_cnt = u_cnt = dup_cnt = coer_cnt = 0
    null_v_cnt = miss_v_cnt = empty_v_cnt = 0
    quar_idx: list[int] = []
    unp_idx: list[int] = []
    for pos, r in enumerate(row_audits, start=1):
        if not isinstance(r, Mapping) or set(r.keys()) != REQUIRED_ROW_AUDIT_KEYS:
            raise TabularQuarantineFailure("missing_report_fields", "Invalid row_audit schema (no extra/raw-value keys allowed)")
        if r["row_index"] != pos or not _is_strict_int(r["row_index"]):
            raise TabularQuarantineFailure("rederivation_mismatch", "row_audits row_index must be contiguous 1..N strict ints")
        if not isinstance(r["row_digest"], str) or not _SHA256_REF_RX.match(r["row_digest"]):
            raise TabularQuarantineFailure("rederivation_mismatch", "row_audit.row_digest must be sha256:<64 hex>")
        st = r["status"]
        if not isinstance(st, str) or st not in ROW_STATUSES:
            raise TabularQuarantineFailure("rederivation_mismatch", f"Invalid row_audit.status: {st!r}")
        if not isinstance(r["coercion_flagged"], bool):
            raise TabularQuarantineFailure("type_error", "row_audit.coercion_flagged must be strict bool")
        pkd = r["primary_key_digest"]
        if pkd is not None and (not isinstance(pkd, str) or not _SHA256_REF_RX.match(pkd)):
            raise TabularQuarantineFailure("rederivation_mismatch", "row_audit.primary_key_digest must be sha256:<64 hex> or null")
        viols = r["violations"]
        if not isinstance(viols, list):
            raise TabularQuarantineFailure("type_error", "row_audit.violations must be a list")
        for v in viols:
            if not isinstance(v, Mapping) or set(v.keys()) != REQUIRED_VIOLATION_KEYS:
                raise TabularQuarantineFailure("missing_report_fields", "Invalid violation schema (no extra/raw-value keys allowed)")
            if not isinstance(v["column"], str) or not v["column"].strip():
                raise TabularQuarantineFailure("rederivation_mismatch", "violation.column must be non-empty str")
            if v["rule"] not in VIOLATION_RULES:
                raise TabularQuarantineFailure("rederivation_mismatch", f"Unknown violation.rule: {v['rule']!r}")
            if v["presence_kind"] not in PRESENCE_KINDS:
                raise TabularQuarantineFailure("rederivation_mismatch", f"Invalid violation.presence_kind: {v['presence_kind']!r}")
            if not isinstance(v["value_digest"], str) or not _SHA256_REF_RX.match(v["value_digest"]):
                raise TabularQuarantineFailure("rederivation_mismatch", "violation.value_digest must be sha256:<64 hex>")
            if v["presence_kind"] == "null":
                null_v_cnt += 1
            elif v["presence_kind"] == "missing":
                miss_v_cnt += 1
            elif v["presence_kind"] == "empty_string":
                empty_v_cnt += 1

        if st == "valid":
            if viols:
                raise TabularQuarantineFailure("rederivation_mismatch", "valid row cannot carry violations")
            v_cnt += 1
            if r["coercion_flagged"]:
                coer_cnt += 1
        elif st == "quarantined":
            if not viols or any(v["rule"] in PARSE_RULES for v in viols):
                raise TabularQuarantineFailure("rederivation_mismatch", "quarantined row must carry non-parse violations")
            if r["coercion_flagged"]:
                raise TabularQuarantineFailure("rederivation_mismatch", "quarantined row cannot set coercion_flagged")
            q_cnt += 1
            quar_idx.append(pos)
        else:
            if not viols or not all(v["rule"] in PARSE_RULES for v in viols):
                raise TabularQuarantineFailure("rederivation_mismatch", "unparseable row must carry parse-error violations only")
            if r["coercion_flagged"]:
                raise TabularQuarantineFailure("rederivation_mismatch", "unparseable row cannot set coercion_flagged")
            u_cnt += 1
            unp_idx.append(pos)
        if any(v["rule"] in ("duplicate_primary_key", "duplicate_row") for v in viols):
            dup_cnt += 1

    if report["quarantined_row_indices"] != quar_idx:
        raise TabularQuarantineFailure("rederivation_mismatch", "quarantined_row_indices disagrees with row_audits")
    if report["unparseable_row_indices"] != unp_idx:
        raise TabularQuarantineFailure("rederivation_mismatch", "unparseable_row_indices disagrees with row_audits")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise TabularQuarantineFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        if not _is_strict_int(dv) or dv < 0:
            raise TabularQuarantineFailure("type_error", f"denominator.{dk} must be non-negative strict int")
    if denom["dropped_row_count"] != 0:
        raise TabularQuarantineFailure("rederivation_mismatch", "dropped_row_count must be 0")
    if denom["total_row_count"] != len(row_audits):
        raise TabularQuarantineFailure("rederivation_mismatch", "denominator.total_row_count disagrees with row_audits")
    if denom["valid_row_count"] != v_cnt:
        raise TabularQuarantineFailure("rederivation_mismatch", "denominator.valid_row_count disagrees with row_audits")
    if denom["quarantined_row_count"] != q_cnt:
        raise TabularQuarantineFailure("rederivation_mismatch", "denominator.quarantined_row_count disagrees with row_audits")
    if denom["unparseable_row_count"] != u_cnt:
        raise TabularQuarantineFailure("rederivation_mismatch", "denominator.unparseable_row_count disagrees with row_audits")
    if v_cnt + q_cnt + u_cnt != denom["total_row_count"]:
        raise TabularQuarantineFailure("rederivation_mismatch", "valid + quarantined + unparseable != total")
    if denom["duplicate_row_count"] != dup_cnt:
        raise TabularQuarantineFailure("rederivation_mismatch", "denominator.duplicate_row_count disagrees with row_audits")
    if denom["coercion_flagged_row_count"] != coer_cnt:
        raise TabularQuarantineFailure("rederivation_mismatch", "denominator.coercion_flagged_row_count disagrees with row_audits")
    if denom["null_cell_count"] < null_v_cnt or denom["null_cell_count"] > denom["total_row_count"] * eff_policy["max_columns"]:
        raise TabularQuarantineFailure("rederivation_mismatch", "denominator.null_cell_count inconsistent with row_audits")
    if denom["missing_cell_count"] < miss_v_cnt or denom["missing_cell_count"] > denom["total_row_count"] * eff_policy["max_columns"]:
        raise TabularQuarantineFailure("rederivation_mismatch", "denominator.missing_cell_count inconsistent with row_audits")
    if denom["empty_string_cell_count"] < empty_v_cnt or denom["empty_string_cell_count"] > denom["total_row_count"] * eff_policy["max_columns"]:
        raise TabularQuarantineFailure("rederivation_mismatch", "denominator.empty_string_cell_count inconsistent with row_audits")
    if denom["total_row_count"] > eff_policy["max_rows"]:
        raise TabularQuarantineFailure("rederivation_mismatch", "denominator.total_row_count exceeds policy.max_rows")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise TabularQuarantineFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")
    decl_scope = report["declared_scope"]
    scope_is_fleet = is_fleet_whole_scope(decl_scope)
    if scope_is_fleet and "subset_presented_as_fleet_whole" not in report["contradictions"]:
        raise TabularQuarantineFailure("rederivation_mismatch", "dropped subset_presented_as_fleet_whole contradiction")
    decl_lbl = report["declared_label"]
    if isinstance(decl_lbl, str) and _norm_key(decl_lbl) in FAVOURABLE_LABELS and verdict != "complete_valid":
        expected_c = f"favourable_label_{_norm_key(decl_lbl)}_contradicts_{verdict}"
        if expected_c not in report["contradictions"]:
            raise TabularQuarantineFailure("rederivation_mismatch", f"dropped label contradiction {expected_c!r}")

    if verdict == "complete_valid":
        if (
            report["partial"] is not False
            or report["complete"] is not True
            or report["claim_blocked"] is not False
            or report["schema_weakened_from_prior"] is not False
            or denom["total_row_count"] <= 0
            or denom["quarantined_row_count"] != 0
            or denom["unparseable_row_count"] != 0
            or report["schema_seal"] is None
            or report["schema_version"] is None
            or report["as_of_utc"] is None
            or report["captured_at_utc"] is None
            or scope_is_fleet
        ):
            raise TabularQuarantineFailure("rederivation_mismatch", "complete_valid invariants violated")
    else:
        if report["partial"] is not True or report["complete"] is not False or report["claim_blocked"] is not True:
            raise TabularQuarantineFailure("rederivation_mismatch", f"non-complete verdict {verdict!r} must be partial=true, complete=false, claim_blocked=true")
        if not report["reasons"]:
            raise TabularQuarantineFailure("rederivation_mismatch", f"non-complete verdict {verdict!r} cannot drop reasons")
        if verdict == "partial_quarantined" and (q_cnt <= 0 or u_cnt != 0):
            raise TabularQuarantineFailure("rederivation_mismatch", "partial_quarantined requires quarantined > 0 and unparseable == 0")
        if verdict == "partial_unparseable" and u_cnt <= 0:
            raise TabularQuarantineFailure("rederivation_mismatch", "partial_unparseable requires unparseable > 0")
        if verdict == "unknown_empty_dataset" and denom["total_row_count"] != 0:
            raise TabularQuarantineFailure("rederivation_mismatch", "unknown_empty_dataset requires total_row_count == 0")


def verify_tabular_quarantine(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    format_kind: str | None = None,
    raw_text: str | None = None,
    table_schema: Mapping[str, Any] | None = None,
    prior_schema: Mapping[str, Any] | None = None,
    prior_evaluation: Mapping[str, Any] | None = None,
    captured_at_utc: str | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source audit cross-checks, replay bindings, and full source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = raw_text is not None or table_schema is not None
    if not source_supplied:
        for field, expected in (("run_id", run_id), ("surface", surface), ("fleet_id", fleet_id), ("as_of_utc", as_of_utc), ("captured_at_utc", captured_at_utc)):
            if expected is not None and report[field] != expected:
                raise TabularQuarantineFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": "unknown",
            "reported_verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "source_records_not_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    rederived = evaluate_tabular_quarantine(
        run_id=run_id,
        surface=surface if surface is not None else "generic_fixture",
        fleet_id=fleet_id if fleet_id is not None else "fleet-gov-1",
        format_kind=format_kind,
        raw_text=raw_text,
        table_schema=table_schema,
        prior_schema=prior_schema,
        prior_evaluation=prior_evaluation,
        captured_at_utc=captured_at_utc,
        as_of_utc=as_of_utc,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise TabularQuarantineFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed report disagrees with re-derived row verdicts/counts from source records",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _verify_for_export(
    report: Mapping[str, Any],
    verify_source: Mapping[str, Any] | None,
) -> str:
    _verify_report_internal_consistency(report)
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise TabularQuarantineFailure("type_error", "verify_source must be a mapping or null")
        verify_tabular_quarantine(report, **verify_source)
        return "source_rederived"
    return "seal_and_shape_only_not_source_rederived"


def export_tabular_quarantine_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + row-audit cross-checks (and source re-derivation when supplied) before KG export; never emits raw quarantined values."""
    export_verification = _verify_for_export(report, verify_source)
    subj = str(report["evaluation_seal"])
    prov = f"tabular_quarantine:{report['run_id']}"
    triples: list[dict[str, Any]] = []

    def _add(subject: str, predicate: str, obj: str) -> None:
        triples.append({"subject": subject, "predicate": predicate, "object": obj, "provenance": prov, "inferred": False})

    d = report["denominator"]
    _add(subj, "tq_run_id", str(report["run_id"]))
    _add(subj, "tq_surface", str(report["surface"]))
    _add(subj, "tq_format_kind", str(report["format_kind"]))
    _add(subj, "tq_schema_id", str(report["schema_id"]))
    if report["schema_version"] is not None:
        _add(subj, "tq_schema_version", str(report["schema_version"]))
    _add(subj, "tq_verdict", str(report["verdict"]))
    _add(subj, "tq_partial", str(bool(report["partial"])).lower())
    _add(subj, "tq_complete", str(bool(report["complete"])).lower())
    _add(subj, "tq_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "tq_valid_subset_is_whole", "false")
    _add(subj, "tq_quarantined_values_exported", "false")
    _add(subj, "tq_schema_weakened_from_prior", str(bool(report["schema_weakened_from_prior"])).lower())
    _add(subj, "tq_prior_verdict_relabelled", "false")
    for k in (
        "total_row_count",
        "valid_row_count",
        "quarantined_row_count",
        "unparseable_row_count",
        "duplicate_row_count",
        "coercion_flagged_row_count",
        "null_cell_count",
        "missing_cell_count",
        "empty_string_cell_count",
        "dropped_row_count",
    ):
        _add(subj, f"tq_{k}", str(d[k]))
    for r in report["row_audits"]:
        if r["status"] != "valid":
            row_subj = f"{subj}#row={r['row_index']}"
            _add(row_subj, "tq_row_status", str(r["status"]))
            _add(row_subj, "tq_row_digest", str(r["row_digest"]))
            for v in r["violations"]:
                _add(row_subj, "tq_quarantine_rule", f"{v['column']}:{v['rule']}:{v['presence_kind']}:{v['value_digest']}")
    _add(subj, "tq_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    for c in report["contradictions"]:
        _add(subj, "tq_contradiction", str(c))
    _add(subj, "tq_export_verification", export_verification)
    _add(subj, "tq_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": subj,
        "triple_count": len(triples),
        "quarantined_values_exported": False,
        "absence_claimable": False,
        "triples": triples,
    }


def project_to_corpus_ingest(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project row-level quarantine gate (valid subset never presented as whole) to ``corpus_ingest``."""
    export_verification = _verify_for_export(report, verify_source)
    d = report["denominator"]
    return {
        "schema": "tabular_quarantine.corpus_ingest_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "complete": report["complete"],
        "partial": report["partial"],
        "claim_blocked": report["claim_blocked"],
        "total_row_count": d["total_row_count"],
        "valid_row_count": d["valid_row_count"],
        "quarantined_row_count": d["quarantined_row_count"],
        "unparseable_row_count": d["unparseable_row_count"],
        "valid_subset_is_whole": False,
        "quarantined_values_exported": False,
        "export_verification": export_verification,
        "absence_claimable": False,
    }


def project_to_knowledge_image(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project schema version & denominator honesty (``claim_proven: false``) to ``knowledge_image``."""
    export_verification = _verify_for_export(report, verify_source)
    d = report["denominator"]
    return {
        "schema": "tabular_quarantine.knowledge_image_projection/1",
        "run_id": report["run_id"],
        "schema_id": report["schema_id"],
        "schema_version": report["schema_version"],
        "verdict": report["verdict"],
        "complete": report["complete"],
        "claim_blocked": report["claim_blocked"],
        "total_row_count": d["total_row_count"],
        "valid_row_count": d["valid_row_count"],
        "quarantined_row_count": d["quarantined_row_count"],
        "unparseable_row_count": d["unparseable_row_count"],
        "prior_verdict_relabelled": False,
        "claim_proven": False,
        "quarantined_values_exported": False,
        "export_verification": export_verification,
        "absence_claimable": False,
    }


def project_to_budget_ledger(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project strict numeric coercion flags & unknown/missing cell counts to ``budget_ledger``."""
    export_verification = _verify_for_export(report, verify_source)
    d = report["denominator"]
    return {
        "schema": "tabular_quarantine.budget_ledger_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "complete": report["complete"],
        "claim_blocked": report["claim_blocked"],
        "coercion_flagged_row_count": d["coercion_flagged_row_count"],
        "null_cell_count": d["null_cell_count"],
        "missing_cell_count": d["missing_cell_count"],
        "empty_string_cell_count": d["empty_string_cell_count"],
        "duplicate_row_count": d["duplicate_row_count"],
        "dropped_row_count": d["dropped_row_count"],
        "quarantined_values_exported": False,
        "export_verification": export_verification,
        "absence_claimable": False,
    }
