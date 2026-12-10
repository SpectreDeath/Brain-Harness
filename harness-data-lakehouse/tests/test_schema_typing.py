"""Tests for strict timestamp/json data typing, dataset schema inference, and contract drift detection."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from lake_core import (
    detect_contract_drift,
    infer_dataset_schema,
    validate_data_contract,
)


def test_strict_timestamp_and_json_contract_validation() -> None:
    contract = {
        "dataset": "silver.events",
        "owner": "platform-data",
        "layer": "silver",
        "sla": {"freshness_minutes": 15},
        "columns": [
            {"name": "event_id", "type": "integer", "required": True},
            {"name": "occurred_at", "type": "timestamp", "required": True},
            {"name": "payload", "type": "json", "required": False},
        ],
    }

    ok_env = validate_data_contract(
        contract,
        sample_rows=[
            {"event_id": "101", "occurred_at": "2026-05-01T12:30:00Z", "payload": '{"ok": true}'},
            {"event_id": 102, "occurred_at": "2026-05-01", "payload": {"nested": [1, 2]}},
        ],
    )
    assert ok_env["facets"]["data_contract"]["data"]["compliant"] is True
    assert len(ok_env["facets"]["data_contract"]["data"]["row_violations"]) == 0

    bad_env = validate_data_contract(
        contract,
        sample_rows=[
            {"event_id": "103", "occurred_at": "not-a-date", "payload": "plain-scalar"},
            {"event_id": "104", "occurred_at": "2026-05-01T12:00:00+00:00", "payload": "{broken-json"},
        ],
    )
    bad_data = bad_env["facets"]["data_contract"]["data"]
    assert bad_data["compliant"] is False
    assert len(bad_data["row_violations"]) == 3
    cols = {(v["column"], v["row"]) for v in bad_data["row_violations"]}
    assert cols == {("occurred_at", 0), ("payload", 0), ("payload", 1)}


def test_infer_dataset_schema_and_validate_roundtrip() -> None:
    rows = [
        {
            "order_id": "1",
            "amount": "19.50",
            "tax": "2",
            "paid": "true",
            "created_at": "2026-05-01T08:15:00Z",
            "meta": '{"channel": "web"}',
            "notes": "priority",
        },
        {
            "order_id": "2",
            "amount": "42",
            "tax": "3.25",
            "paid": "false",
            "created_at": "2026-05-02T09:00:00+00:00",
            "meta": '{"channel": "erp"}',
            "notes": "",
        },
    ]
    env = infer_dataset_schema(rows, dataset="bronze.orders", owner="revops")
    data = env["facets"]["inferred_schema"]["data"]
    by_col = {c["name"]: c for c in data["columns"]}
    assert by_col["order_id"]["type"] == "integer"
    assert by_col["amount"]["type"] == "float"
    assert by_col["tax"]["type"] == "float"
    assert by_col["paid"]["type"] == "boolean"
    assert by_col["created_at"]["type"] == "timestamp"
    assert by_col["meta"]["type"] == "json"
    assert by_col["notes"]["type"] == "string"
    assert by_col["notes"]["required"] is False
    assert by_col["order_id"]["required"] is True

    # Generated Open Data Contract round-trips through validate_data_contract cleanly.
    check = validate_data_contract(data["inferred_contract"], sample_rows=rows)
    assert check["facets"]["data_contract"]["data"]["compliant"] is True


def test_detect_contract_drift_breaking_and_compatible() -> None:
    v1 = {
        "dataset": "silver.customer_orders",
        "columns": [
            {"name": "entity_id", "type": "string", "required": True},
            {"name": "qty", "type": "integer", "required": True},
            {"name": "coupon", "type": "string", "required": False},
            {"name": "legacy_code", "type": "string", "required": False},
        ],
    }
    v2_compatible = {
        "dataset": "silver.customer_orders",
        "columns": [
            {"name": "entity_id", "type": "string", "required": True},
            {"name": "qty", "type": "float", "required": False},
            {"name": "coupon", "type": "string", "required": False},
            {"name": "legacy_code", "type": "string", "required": False},
            {"name": "region", "type": "string", "required": False},
        ],
    }
    compat_env = detect_contract_drift(v1, v2_compatible)
    compat_data = compat_env["facets"]["contract_drift"]["data"]
    assert compat_data["compatible"] is True
    assert compat_data["breaking_change_count"] == 0
    assert {c["kind"] for c in compat_data["changes"]} == {"type_widened", "required_relaxed", "added_nullable_column"}

    v2_breaking = {
        "dataset": "silver.customer_orders",
        "columns": [
            {"name": "entity_id", "type": "integer", "required": True, "unique": True},
            {"name": "qty", "type": "integer", "required": True},
            {"name": "coupon", "type": "string", "required": True},
            {"name": "channel", "type": "string", "required": True},
        ],
    }
    break_env = detect_contract_drift(v1, v2_breaking)
    break_data = break_env["facets"]["contract_drift"]["data"]
    assert break_data["compatible"] is False
    kinds = {c["kind"] for c in break_data["changes"]}
    assert {
        "removed_column",
        "added_required_column",
        "type_incompatible",
        "required_tightened",
        "unique_added",
    }.issubset(kinds)


def test_lake_cli_infer_schema_and_diff_contracts(tmp_path: Path) -> None:
    cli = HARNESS_ROOT / ".agents" / "skills" / "data-management-architect" / "scripts" / "lake_cli.py"
    sample_csv = tmp_path / "events.csv"
    sample_csv.write_text("id,ts,ok\n1,2026-05-01T10:00:00Z,true\n2,2026-05-01T11:00:00Z,false\n", encoding="utf-8")

    infer_proc = subprocess.run(
        [sys.executable, str(cli), "infer-schema", str(sample_csv), "--owner", "data-eng"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert infer_proc.returncode == 0, infer_proc.stderr
    inferred = json.loads(infer_proc.stdout)
    assert inferred["facets"]["inferred_schema"]["data"]["inferred_contract"]["owner"] == "data-eng"

    old_c = tmp_path / "c1.json"
    new_c = tmp_path / "c2.json"
    old_c.write_text(json.dumps({"dataset": "t", "columns": [{"name": "a", "type": "string", "required": True}]}), encoding="utf-8")
    new_c.write_text(json.dumps({"dataset": "t", "columns": []}), encoding="utf-8")

    diff_proc = subprocess.run(
        [sys.executable, str(cli), "diff-contracts", str(old_c), str(new_c)],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert diff_proc.returncode == 0, diff_proc.stderr
    diff_res = json.loads(diff_proc.stdout)
    assert diff_res["facets"]["contract_drift"]["data"]["compatible"] is False
