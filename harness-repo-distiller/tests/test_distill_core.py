"""Standalone tests for pure-stdlib `_tools/distill_core` and `distill_cli.py`."""

from __future__ import annotations

import json
from pathlib import Path
import sys

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_DIR = HARNESS_ROOT / ".agents" / "skills" / "repo-triad-forge" / "scripts"
for p in (TOOLS_DIR, CLI_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import distill_cli  # noqa: E402
from distill_core import (  # noqa: E402
    TargetFailure,
    export_knowledge_graph_triples,
    inspect_distill_bundle,
    run_distill_pipeline,
    stage_dual_ki_bundle,
    verify_verbatim_quotes,
)


def test_quotes_trajectory_and_dual_ki_stage() -> None:
    report = run_distill_pipeline(HARNESS_ROOT / "fixtures" / "distill_manifest.json")
    assert report["schema"] == "distill_core.pipeline_report/1"
    assert report["quotes_summary"]["isnad_verified"] is True
    assert report["trajectory_summary"]["recovery_count"] == 1
    assert report["ki_stage_summary"]["isnad_status"] == "VERIFIED"
    assert report["ki_stage_summary"]["staged_only"] is True
    assert inspect_distill_bundle(report["bundle"], verify=True)["envelope_count"] == 3
    assert export_knowledge_graph_triples(report["bundle"])["triple_count"] == 3

    miss = verify_verbatim_quotes(
        HARNESS_ROOT / "fixtures" / "sources" / "raw",
        [{"file": "sample_repo.md", "quote": "Fabricated paraphrase not in raw capture"}],
    )
    assert miss["facets"]["verbatim_quotes"]["data"]["isnad_verified"] is False

    pending = stage_dual_ki_bundle(
        {"ki_id": "ki-test", "title": "Draft", "summary": "Test summary", "sources": ["a.md"]},
        isnad_verified=False,
    )
    assert pending["facets"]["dual_ki_stage"]["data"]["isnad_status"] == "PENDING_REVIEW"

    try:
        verify_verbatim_quotes(
            HARNESS_ROOT / "fixtures" / "sources" / "raw",
            [{"file": "../../etc/passwd", "quote": "root"}],
        )
        raise AssertionError("Expected TargetFailure on path traversal")
    except TargetFailure as exc:
        assert exc.failure_kind == "access"


def test_distill_cli_roundtrip(tmp_path: Path) -> None:
    runner = CliRunner()
    out_file = tmp_path / "distill_report.json"
    res = runner.invoke(
        distill_cli.cli,
        ["run-pipeline", str(HARNESS_ROOT / "fixtures" / "distill_manifest.json"), "--detail", "complete", "-o", str(out_file)],
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["bundle"]["bundle_id"].startswith("distillb:")

    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text(json.dumps(payload["bundle"]), encoding="utf-8")
    kg_res = runner.invoke(distill_cli.cli, ["kg-export", str(bundle_file)])
    assert kg_res.exit_code == 0, kg_res.output
    assert json.loads(kg_res.output)["triple_count"] == 3


def test_stage_dual_ki_bundle_defaults_unverified() -> None:
    from distill_core.dual_ki_stage import stage_dual_ki_bundle

    env = stage_dual_ki_bundle({"ki_id": "ki_test", "title": "Test KI", "summary": "Grounded note", "sources": ["bogus_src"]})
    assert env["facets"]["dual_ki_stage"]["data"]["isnad_status"] == "PENDING_REVIEW"


def test_stage_ki_cli_defaults_pending_and_verified_opt_in(tmp_path: Path) -> None:
    ki_file = tmp_path / "ki.json"
    ki_file.write_text(
        json.dumps({"ki_id": "ki_cli_test", "title": "Draft", "summary": "Grounded summary", "sources": ["bogus_src"]}),
        encoding="utf-8",
    )
    runner = CliRunner()
    default_res = runner.invoke(distill_cli.cli, ["stage-ki", str(ki_file)])
    assert default_res.exit_code == 0, default_res.output
    assert json.loads(default_res.output)["facets"]["dual_ki_stage"]["data"]["isnad_status"] == "PENDING_REVIEW"

    verified_res = runner.invoke(distill_cli.cli, ["stage-ki", str(ki_file), "--verified"])
    assert verified_res.exit_code == 0, verified_res.output
    assert json.loads(verified_res.output)["facets"]["dual_ki_stage"]["data"]["isnad_status"] == "VERIFIED"
