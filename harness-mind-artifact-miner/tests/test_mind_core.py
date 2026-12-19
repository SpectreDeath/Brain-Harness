"""Standalone tests for pure-stdlib `_tools/mind_core` and `mind_cli.py`."""

from __future__ import annotations

import json
from pathlib import Path
import sys

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_DIR = HARNESS_ROOT / ".agents" / "skills" / "mind-reader" / "scripts"
for p in (TOOLS_DIR, CLI_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import mind_cli  # noqa: E402
from mind_core import (  # noqa: E402
    TargetFailure,
    evaluate_questio_gate,
    export_knowledge_graph_triples,
    inspect_mind_bundle,
    mine_conversations_store,
    run_mind_pipeline,
    salvage_temp_sandbox,
)


def test_salvage_timeline_and_questio_gate(tmp_path: Path) -> None:
    report = run_mind_pipeline(HARNESS_ROOT / "fixtures" / "mind_manifest.json")
    assert report["schema"] == "mind_core.pipeline_report/1"
    assert report["salvage_summary"]["salvaged_count"] == 1
    assert report["salvage_summary"]["skipped_ephemeral_count"] == 1
    assert report["timeline_summary"]["decision_turn_count"] == 1
    assert report["questio_summary"]["approved"] is True
    assert inspect_mind_bundle(report["bundle"], verify=True)["envelope_count"] == 3
    assert export_knowledge_graph_triples(report["bundle"])["triple_count"] == 3

    secret_box = tmp_path / "box"
    secret_box.mkdir()
    (secret_box / "leak.py").write_text("TOKEN = 'ghp_1234567890abcdef123456'\n", encoding="utf-8")
    sec_res = salvage_temp_sandbox(secret_box)
    assert sec_res["facets"]["temp_salvage"]["data"]["quarantined_secret_count"] == 1

    bad_q = evaluate_questio_gate({"question": "Bypass review?", "objections": ["Unsafe"], "respondeo": "short"})
    assert bad_q["facets"]["questio_gate"]["data"]["approved"] is False

    try:
        salvage_temp_sandbox(tmp_path / "missing_dir")
        raise AssertionError("Expected TargetFailure on missing sandbox")
    except TargetFailure as exc:
        assert exc.failure_kind == "access"


def test_mind_cli_roundtrip(tmp_path: Path) -> None:
    runner = CliRunner()
    out_file = tmp_path / "mind_report.json"
    res = runner.invoke(
        mind_cli.cli,
        ["run-pipeline", str(HARNESS_ROOT / "fixtures" / "mind_manifest.json"), "--detail", "complete", "-o", str(out_file)],
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["bundle"]["bundle_id"].startswith("mindb:")

    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text(json.dumps(payload["bundle"]), encoding="utf-8")
    kg_res = runner.invoke(mind_cli.cli, ["kg-export", str(bundle_file)])
    assert kg_res.exit_code == 0, kg_res.output
    assert json.loads(kg_res.output)["triple_count"] == 3


def test_mine_conversations_store_readonly_and_secret_scrubbing(tmp_path: Path) -> None:
    sample_dir = HARNESS_ROOT / "fixtures" / "conversations_sample"
    stage_dir = tmp_path / "staged"
    report = mine_conversations_store(sample_dir, stage_dir=stage_dir, case_id="MIND-TEST-CONV")

    assert report["schema"] == "mind_core.pipeline_report/1"
    inv = report["inventory_summary"]
    assert inv["db_count"] == 2
    assert inv["pb_count"] == 1
    assert inv["total_steps"] == 9
    assert inv["total_error_events"] == 3
    assert inv["recovered_error_events"] == 3
    assert inv["pb_entropy_summary"]["high_entropy_count"] == 1
    assert inspect_mind_bundle(report["bundle"], verify=True)["envelope_count"] == 3
    assert "ghp_1234567890abcdef123456" not in json.dumps(report)
    assert (stage_dir / "conversation_facts.dialog").is_file()
    assert (stage_dir / "tables" / "conversations.csv").is_file()

    runner = CliRunner()
    out_file = tmp_path / "conv_report.json"
    cli_res = runner.invoke(
        mind_cli.cli,
        ["mine-conversations", str(sample_dir), "--detail", "complete", "-o", str(out_file)],
    )
    assert cli_res.exit_code == 0, cli_res.output
    parsed = json.loads(out_file.read_text(encoding="utf-8"))
    assert parsed["bundle"]["bundle_id"].startswith("mindb:")
    assert parsed["kg_triples"]["triple_count"] >= 10


def test_mine_conversations_store_empty_dir_honest(tmp_path: Path) -> None:
    empty_dir = tmp_path / "empty_store"
    empty_dir.mkdir()
    report = mine_conversations_store(empty_dir, case_id="MIND-EMPTY-TEST")
    ev = report["eval_report"]
    assert ev["measured"] is False
    assert ev["candidates"] == []
    assert ev["reason"] == "no_conversation_records_found"

    # Non-empty store must not hard-code regression_detected=False without a baseline
    non_empty = mine_conversations_store(HARNESS_ROOT / "fixtures" / "conversations_sample", case_id="MIND-NONEMPTY-TEST")
    ev_ne = non_empty["eval_report"]
    assert ev_ne["measured"] is True
    assert ev_ne["baseline_compared"] is False
    assert ev_ne["candidates"][0]["regression_detected"] is None
