"""Dataset schema type inference and versioned Open Data Contract drift detection."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import re
from typing import Any

from .envelope import CoverageDeclaration, canonical_json, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text
from .medallion_profiler import parse_tabular_text

_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+|\d+[eE][+-]?\d+|\d+\.\d*[eE][+-]?\d+)$")
_ISO_TS_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?(?:Z|z|[+-]\d{2}:?\d{2})?)?$"
)

_SAFE_WIDENING: frozenset[tuple[str, str]] = frozenset({
    ("integer", "float"),
    ("integer", "string"),
    ("float", "string"),
    ("boolean", "string"),
    ("timestamp", "string"),
    ("json", "string"),
})


def _classify_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "float"
    if isinstance(value, (dict, list)):
        return "json"
    if not isinstance(value, str):
        return "string"

    s = value.strip()
    if s.startswith(("{", "[")):
        try:
            parsed = json.loads(s)
            if isinstance(parsed, (dict, list)):
                return "json"
        except ValueError:
            pass
    if s.lower() in {"true", "false"}:
        return "boolean"
    if _INT_RE.fullmatch(s):
        return "integer"
    if _FLOAT_RE.fullmatch(s):
        return "float"
    if _ISO_TS_RE.fullmatch(s):
        norm = s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s
        try:
            datetime.fromisoformat(norm)
            return "timestamp"
        except ValueError:
            pass
    return "string"


def _merge_inferred_types(observed: set[str]) -> str:
    if not observed:
        return "string"
    if len(observed) == 1:
        return next(iter(observed))
    if observed == {"integer", "float"}:
        return "float"
    return "string"


def infer_dataset_schema(
    rows: list[dict[str, Any]],
    *,
    dataset: str = "dataset",
    owner: str = "unassigned",
    layer: str = "bronze",
    source_label: str = "lake:infer_schema",
) -> dict[str, Any]:
    """Infer an Open Data Contract column schema and logical types from CSV/JSONL rows."""
    if not isinstance(rows, list):
        raise TargetFailure("malformed", "rows must be a list of JSON objects", operation="infer_dataset_schema")

    column_order: list[str] = []
    seen_cols: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            raise TargetFailure("malformed", "Each dataset row must be an object", operation="infer_dataset_schema")
        for col in row:
            key = str(col)
            if key not in seen_cols:
                seen_cols.add(key)
                column_order.append(key)

    total_rows = len(rows)
    columns: list[dict[str, Any]] = []
    for col in column_order:
        observed_types: set[str] = set()
        non_null_values: list[str] = []
        null_count = 0
        for row in rows:
            val = row.get(col)
            if val is None or val == "":
                null_count += 1
                continue
            observed_types.add(_classify_scalar(val))
            non_null_values.append(canonical_json(val) if isinstance(val, (dict, list)) else str(val))

        inferred_type = _merge_inferred_types(observed_types)
        nullable = null_count > 0 or total_rows == 0
        columns.append({
            "name": col,
            "type": inferred_type,
            "required": not nullable,
            "nullable": nullable,
            "non_null_count": total_rows - null_count,
            "null_count": null_count,
            "distinct_count": len(set(non_null_values)),
            "observed_types": sorted(observed_types),
        })

    inferred_contract = {
        "dataset": dataset,
        "owner": owner,
        "layer": layer,
        "sla": {"freshness_minutes": 60},
        "columns": [
            {"name": c["name"], "type": c["type"], "required": c["required"]}
            for c in columns
        ],
    }
    data = {
        "dataset": dataset,
        "row_count": total_rows,
        "column_count": len(columns),
        "columns": columns,
        "inferred_contract": inferred_contract,
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="inferred_data_contract",
        facets={
            "inferred_schema": make_facet(
                "inferred_schema",
                data,
                coverage=CoverageDeclaration.complete("data_contract"),
                item_count=len(columns),
            )
        },
        signatures=[
            make_signature(
                "schema_inference",
                dataset,
                {"column_count": len(columns), "row_count": total_rows},
            )
        ],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(inferred_contract)),
    )


def _index_columns(contract: dict[str, Any], *, label: str) -> dict[str, dict[str, Any]]:
    if not isinstance(contract, dict):
        raise TargetFailure("malformed", f"{label} contract must be a JSON object", operation="detect_contract_drift")
    cols = contract.get("columns")
    if not isinstance(cols, list):
        raise TargetFailure("malformed", f"{label} contract missing columns list", operation="detect_contract_drift")
    indexed: dict[str, dict[str, Any]] = {}
    for col in cols:
        if isinstance(col, dict) and isinstance(col.get("name"), str):
            indexed[col["name"]] = col
    return indexed


def detect_contract_drift(
    old_contract: dict[str, Any],
    new_contract: dict[str, Any],
    *,
    source_label: str = "lake:contract_drift",
) -> dict[str, Any]:
    """Compare two Open Data Contracts and classify breaking vs non-breaking schema drift."""
    old_cols = _index_columns(old_contract, label="old")
    new_cols = _index_columns(new_contract, label="new")

    changes: list[dict[str, Any]] = []
    for name in sorted(set(old_cols) | set(new_cols)):
        if name not in new_cols:
            changes.append({
                "column": name,
                "kind": "removed_column",
                "breaking": True,
                "from": old_cols[name].get("type"),
                "to": None,
                "detail": f"Column `{name}` removed from contract.",
            })
            continue
        if name not in old_cols:
            req = bool(new_cols[name].get("required"))
            changes.append({
                "column": name,
                "kind": "added_required_column" if req else "added_nullable_column",
                "breaking": req,
                "from": None,
                "to": new_cols[name].get("type"),
                "detail": f"Required column `{name}` added." if req else f"Optional column `{name}` added.",
            })
            continue

        old_c = old_cols[name]
        new_c = new_cols[name]
        old_t = str(old_c.get("type") or "string")
        new_t = str(new_c.get("type") or "string")
        if old_t != new_t:
            widened = (old_t, new_t) in _SAFE_WIDENING
            changes.append({
                "column": name,
                "kind": "type_widened" if widened else "type_incompatible",
                "breaking": not widened,
                "from": old_t,
                "to": new_t,
                "detail": f"Column `{name}` type changed `{old_t}` -> `{new_t}`.",
            })

        old_req = bool(old_c.get("required"))
        new_req = bool(new_c.get("required"))
        if old_req != new_req:
            changes.append({
                "column": name,
                "kind": "required_tightened" if new_req else "required_relaxed",
                "breaking": new_req,
                "from": old_req,
                "to": new_req,
                "detail": f"Column `{name}` required changed {old_req} -> {new_req}.",
            })

        old_uniq = bool(old_c.get("unique"))
        new_uniq = bool(new_c.get("unique"))
        if old_uniq != new_uniq:
            changes.append({
                "column": name,
                "kind": "unique_added" if new_uniq else "unique_removed",
                "breaking": new_uniq,
                "from": old_uniq,
                "to": new_uniq,
                "detail": f"Column `{name}` unique constraint changed {old_uniq} -> {new_uniq}.",
            })

    breaking_count = sum(1 for c in changes if c["breaking"])
    dataset = str(new_contract.get("dataset") or old_contract.get("dataset") or "dataset")
    data = {
        "dataset": dataset,
        "compatible": breaking_count == 0,
        "change_count": len(changes),
        "breaking_change_count": breaking_count,
        "non_breaking_change_count": len(changes) - breaking_count,
        "changes": changes,
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="contract_schema_drift",
        facets={
            "contract_drift": make_facet(
                "contract_drift",
                data,
                coverage=CoverageDeclaration.complete("data_contract"),
                item_count=len(changes),
            )
        },
        signatures=[
            make_signature(
                "contract_drift",
                "compatible" if breaking_count == 0 else "breaking",
                {"breaking_changes": breaking_count, "total_changes": len(changes)},
            )
        ],
        source_mode="derived",
        sha256=sha256_hex(canonical_json({"old": old_contract, "new": new_contract})),
    )


def infer_dataset_schema_file(
    dataset_path: str | Path,
    *,
    dataset: str | None = None,
    owner: str = "unassigned",
    layer: str = "bronze",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Bounded read wrapper around ``infer_dataset_schema`` for CSV, JSONL, and typed records/1 JSON files."""
    b = budgets or Budgets()
    p = Path(dataset_path)
    if p.suffix.lower() == ".json":
        raw = bounded_read_json(p, b.max_bytes, operation="infer_schema")
        if isinstance(raw, dict) and isinstance(raw.get("records"), list):
            rows = [r for r in raw["records"][: b.max_rows] if isinstance(r, dict)]
            dataset = dataset or (str(raw.get("source")) if raw.get("source") else None)
        elif isinstance(raw, list):
            rows = [r for r in raw[: b.max_rows] if isinstance(r, dict)]
        else:
            raise TargetFailure("malformed", "JSON dataset file must be a list of objects or records/1 dict", operation="infer_schema")
    else:
        fmt = "jsonl" if p.suffix.lower() == ".jsonl" else "csv"
        rows, _ = parse_tabular_text(bounded_read_text(p, b.max_bytes, operation="infer_schema"), fmt=fmt, max_rows=b.max_rows)
    return infer_dataset_schema(
        rows,
        dataset=dataset or p.stem,
        owner=owner,
        layer=layer,
        source_label=str(p),
    )


def detect_contract_drift_file(
    old_contract_path: str | Path,
    new_contract_path: str | Path,
    *,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Bounded read wrapper around ``detect_contract_drift`` for JSON contract files."""
    b = budgets or Budgets()
    old_doc = bounded_read_json(old_contract_path, b.max_bytes, operation="diff_contracts_old")
    new_doc = bounded_read_json(new_contract_path, b.max_bytes, operation="diff_contracts_new")
    return detect_contract_drift(old_doc, new_doc, source_label=f"{old_contract_path}->{new_contract_path}")
