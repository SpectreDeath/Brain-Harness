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
