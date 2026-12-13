"""Standalone tests for pure-stdlib `_tools/lake_core` and `lake_cli.py`."""

from __future__ import annotations

import json
from pathlib import Path
import sys

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_DIR = HARNESS_ROOT / ".agents" / "skills" / "data-management-architect" / "scripts"
for p in (TOOLS_DIR, CLI_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import lake_cli  # noqa: E402
from lake_core import (  # noqa: E402
    TargetFailure,
    export_knowledge_graph_triples,
    inspect_lake_bundle,
    parse_tabular_text,
    resolve_golden_records,
    run_lake_pipeline,
    validate_data_contract,
    verify_sql_dag,
    discover_semantic_fks,
    infer_dataset_schema,
    merge_curated_contract,
)


def test_contract_medallion_golden_and_sql_dag(tmp_path: Path) -> None:
    report = run_lake_pipeline(HARNESS_ROOT / "fixtures" / "lake_manifest.json")
    assert report["schema"] == "lake_core.pipeline_report/1"
    assert report["contract_summary"]["compliant"] is True
    assert report["contract_summary"]["pii_columns"] == ["email"]
    assert report["profile_summary"]["row_count"] == 3
    assert report["profile_summary"]["golden_record_count"] == 2
    assert report["profile_summary"]["merged_duplicates"] == 1
    assert report["sql_dag_summary"]["topological_order"] == ["stage_orders", "gold_revenue_daily"]
    assert report["sql_dag_summary"]["has_cycle"] is False
    assert inspect_lake_bundle(report["bundle"], verify=True)["envelope_count"] == 3
    assert export_knowledge_graph_triples(report["bundle"])["triple_count"] == 3

    rows, _ = parse_tabular_text("entity_id,source,email\na,web,\na,erp,a@b.c\n", fmt="csv")
    golden, merged = resolve_golden_records(rows, key_field="entity_id")
    assert merged == 1 and golden[0]["source"] == "erp" and golden[0]["email"] == "a@b.c"

    unsafe_dag = verify_sql_dag([{"name": "bad", "sql": "DROP TABLE gold.daily_revenue;"}])
    assert unsafe_dag["facets"]["sql_dag"]["data"]["compliant"] is False

    try:
        validate_data_contract({"dataset": "x"})
        raise AssertionError("Expected TargetFailure for incomplete contract")
    except TargetFailure as exc:
        assert exc.failure_kind == "malformed"

    tampered = json.loads(json.dumps(report["bundle"]))
    tampered["case_id"] = "TAMPERED"
    try:
        inspect_lake_bundle(tampered, verify=True)
        raise AssertionError("Expected integrity failure")
    except TargetFailure as exc:
        assert exc.failure_kind == "integrity"


def test_lake_cli_roundtrip(tmp_path: Path) -> None:
    runner = CliRunner()
    out_file = tmp_path / "lake_report.json"
    res = runner.invoke(
        lake_cli.cli,
        ["run-pipeline", str(HARNESS_ROOT / "fixtures" / "lake_manifest.json"), "--detail", "complete", "-o", str(out_file)],
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["bundle"]["bundle_id"].startswith("lakeb:")

    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text(json.dumps(payload["bundle"]), encoding="utf-8")
    kg_res = runner.invoke(lake_cli.cli, ["kg-export", str(bundle_file)])
    assert kg_res.exit_code == 0, kg_res.output
    assert json.loads(kg_res.output)["triple_count"] == 3


def test_semantic_fk_coincidence_null_date_and_curated_merge(tmp_path: Path) -> None:
    # 1. Null/dead column, distinct_ratio & date format profiling
    schema_env = infer_dataset_schema(
        [
            {"id": "c1", "joined_on": "2026-01-15", "legacy_empty": ""},
            {"id": "c2", "joined_on": "2026-02-20", "legacy_empty": None},
            {"id": "c3", "joined_on": "2026-03-10", "legacy_empty": ""},
        ],
        dataset="customers",
        owner="revops",
    )
    cols_by_name = {c["name"]: c for c in schema_env["facets"]["inferred_schema"]["data"]["columns"]}
    assert cols_by_name["id"]["distinct_ratio"] == 1.0
    assert cols_by_name["id"]["is_unique_key_candidate"] is True
    assert cols_by_name["joined_on"]["detected_date_format"] == "YYYY-MM-DD"
    assert cols_by_name["legacy_empty"]["all_null"] is True

    # 2. Value-confirmed FK discovery + dense-integer coincidence rejection + fanout risk
    tables = {
        "customers": [{"cust_id": i, "region": "us"} for i in range(1, 51)],
        "orders": [
            {"order_id": 100 + i, "cust_id": (i % 10) + 1, "dept_dup_id": "d1"}
            for i in range(1, 21)
        ],
        "products": [
            {"prod_id": 200 + i, "category_code": (i % 4) + 1}
            for i in range(1, 9)
        ],
        "employees": [
            {"id": 1, "manager_id": 1},
            {"id": 2, "manager_id": 1},
            {"id": 3, "manager_id": 2},
        ],
        "departments": [
            {"dept_code": "d1", "dept_dup_id": "d1"},
            {"dept_code": "d2", "dept_dup_id": "d1"},
        ],
    }
    fk_data = discover_semantic_fks(tables)["facets"]["semantic_fks"]["data"]
    confirmed = {(f["from_table"], f["from_column"], f["to_table"], f["to_column"]): f for f in fk_data["confirmed_fks"]}
    assert ("orders", "cust_id", "customers", "cust_id") in confirmed
    assert ("employees", "manager_id", "employees", "id") in confirmed
    assert confirmed[("employees", "manager_id", "employees", "id")]["self_reference"] is True
    assert ("orders", "dept_dup_id", "departments", "dept_dup_id") in confirmed
    assert confirmed[("orders", "dept_dup_id", "departments", "dept_dup_id")]["fanout_risk"] is True

    rejected_pairs = {(r["from_table"], r["from_column"], r["to_table"], r["to_column"]) for r in fk_data["rejected_coincidences"]}
    assert ("products", "category_code", "customers", "cust_id") in rejected_pairs

    # 3. Curation-preserving schema merge
    existing = {
        "dataset": "orders",
        "owner": "finance-ops",
        "certified": True,
        "table_type": "view",
        "columns": [
            {"name": "order_id", "type": "integer", "required": True, "description": "Primary order key", "certified": True},
            {"name": "amount", "type": "integer", "required": True, "description": "Net order total in USD"},
            {"name": "retired_col", "type": "string", "required": False},
        ],
    }
    refreshed = {
        "dataset": "orders",
        "table_type": "base_table",
        "columns": [
            {"name": "order_id", "type": "integer", "required": True},
            {"name": "amount", "type": "float", "required": True},
            {"name": "currency", "type": "string", "required": False},
        ],
    }
    merged_data = merge_curated_contract(existing, refreshed)["facets"]["curated_merge"]["data"]
    merged_cols = {c["name"]: c for c in merged_data["merged_contract"]["columns"]}
    assert merged_cols["amount"]["type"] == "float"
    assert merged_cols["amount"]["description"] == "Net order total in USD"
    assert merged_cols["order_id"]["certified"] is True
    assert merged_data["merged_contract"]["owner"] == "finance-ops"
    assert merged_data["added_columns"] == ["currency"]
    assert merged_data["removed_columns"] == ["retired_col"]

    # 4. CLI smoke tests for discover-fks and merge-contract
    runner = CliRunner()
    tables_file = tmp_path / "tables.json"
    tables_file.write_text(json.dumps(tables), encoding="utf-8")
    fk_res = runner.invoke(lake_cli.cli, ["discover-fks", str(tables_file)])
    assert fk_res.exit_code == 0, fk_res.output
    assert json.loads(fk_res.output)["facets"]["semantic_fks"]["data"]["confirmed_fk_count"] >= 2

    ex_file = tmp_path / "existing.json"
    rf_file = tmp_path / "refreshed.json"
    ex_file.write_text(json.dumps(existing), encoding="utf-8")
    rf_file.write_text(json.dumps(refreshed), encoding="utf-8")
    mg_res = runner.invoke(lake_cli.cli, ["merge-contract", str(ex_file), str(rf_file)])
    assert mg_res.exit_code == 0, mg_res.output
    assert json.loads(mg_res.output)["facets"]["curated_merge"]["data"]["preserved_curation_count"] >= 4
