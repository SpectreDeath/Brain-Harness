"""Open Data Contract validator with SLA, schema, PII, and sample-row verification."""

from __future__ import annotations

from datetime import datetime
import json
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure

VALID_LOGICAL_TYPES = frozenset({"string", "integer", "float", "boolean", "timestamp", "json"})


def _is_valid_iso_timestamp(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    candidate = value.strip()
    if len(candidate) < 10:
        return False
    if candidate.endswith(("Z", "z")):
        candidate = candidate[:-1] + "+00:00"
    try:
        datetime.fromisoformat(candidate)
        return True
    except ValueError:
        return False


def _is_valid_json_container(value: Any) -> bool:
    if isinstance(value, (dict, list)):
        return True
    if not isinstance(value, str):
        return False
    candidate = value.strip()
    if not candidate.startswith(("{", "[")):
        return False
    try:
        parsed = json.loads(candidate)
    except ValueError:
        return False
    return isinstance(parsed, (dict, list))


def _check_type(value: Any, expected: str) -> bool:
    if value is None or value == "":
        return True
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        if isinstance(value, bool):
            return False
        try:
            int(value)
            return True
        except (ValueError, TypeError):
            return False
    if expected == "float":
        if isinstance(value, bool):
            return False
        try:
            float(value)
            return True
        except (ValueError, TypeError):
            return False
    if expected == "boolean":
        return isinstance(value, bool) or str(value).lower() in {"true", "false", "0", "1"}
    if expected == "timestamp":
        return _is_valid_iso_timestamp(value)
    if expected == "json":
        return _is_valid_json_container(value)
    return True


def validate_data_contract(
    contract: dict[str, Any],
    *,
    sample_rows: list[dict[str, Any]] | None = None,
    source_label: str = "lake:contract",
) -> dict[str, Any]:
    """Validate an Open Data Contract structure, SLAs, column definitions, and optional sample rows."""
    if not isinstance(contract, dict):
        raise TargetFailure("malformed", "Data contract must be a JSON object", operation="validate_data_contract")

    dataset = contract.get("dataset")
    owner = contract.get("owner")
    columns = contract.get("columns")
    if not dataset or not owner or not isinstance(columns, list) or not columns:
        raise TargetFailure("malformed", "Contract requires 'dataset', 'owner', and non-empty 'columns'", operation="validate_data_contract")

    violations: list[dict[str, Any]] = []
    pii_columns: list[str] = []
    col_specs: dict[str, dict[str, Any]] = {}
    for col in columns:
        if not isinstance(col, dict) or not col.get("name") or not col.get("type"):
            raise TargetFailure("malformed", "Every column requires 'name' and 'type'", operation="validate_data_contract")
        cname = str(col["name"])
        ctype = str(col["type"]).lower()
        if ctype not in VALID_LOGICAL_TYPES:
            violations.append({"kind": "unsupported_type", "column": cname, "type": ctype})
        if col.get("pii"):
            pii_columns.append(cname)
        col_specs[cname] = {"type": ctype, "required": bool(col.get("required", False)), "unique": bool(col.get("unique", False))}

    sla = contract.get("sla") or {}
    freshness_minutes = sla.get("freshness_minutes")
    if freshness_minutes is not None and int(freshness_minutes) <= 0:
        violations.append({"kind": "invalid_sla", "field": "freshness_minutes", "value": freshness_minutes})

    row_violations: list[dict[str, Any]] = []
    seen_unique: dict[str, set[str]] = {c: set() for c, s in col_specs.items() if s["unique"]}
    rows = sample_rows or []
    for idx, row in enumerate(rows):
        for cname, spec in col_specs.items():
            val = row.get(cname)
            if spec["required"] and (val is None or val == ""):
                row_violations.append({"row": idx, "column": cname, "issue": "missing_required"})
            elif not _check_type(val, spec["type"]):
                row_violations.append({"row": idx, "column": cname, "issue": f"expected_{spec['type']}", "value": val})
            if spec["unique"] and val is not None and val != "":
                key = str(val)
                if key in seen_unique[cname]:
                    row_violations.append({"row": idx, "column": cname, "issue": "duplicate_unique"})
                seen_unique[cname].add(key)

    compliant = not violations and not row_violations
    data = {
        "dataset": str(dataset),
        "owner": str(owner),
        "medallion_layer": str(contract.get("layer") or "silver"),
        "column_count": len(col_specs),
        "pii_columns": sorted(pii_columns),
        "checked_rows": len(rows),
        "schema_violations": violations,
        "row_violations": row_violations,
        "compliant": compliant,
    }
    sigs = [make_signature("data_contract", str(dataset), {"compliant": compliant, "pii_count": len(pii_columns)})]
    return make_envelope(
        target_path=source_label,
        detected_kind="data_contract_validation",
        facets={"data_contract": make_facet("data_contract", data, coverage=CoverageDeclaration.complete("data_contract"), item_count=len(col_specs))},
        signatures=sigs,
        sha256=sha256_hex(f"{dataset}:{len(col_specs)}:{len(row_violations)}"),
    )
