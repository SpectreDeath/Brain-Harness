"""Standalone tests for pure-stdlib `_tools/rpf_core` and `rpf_cli.py`."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_DIR = HARNESS_ROOT / ".agents" / "skills" / "external-repo-bridge-forge" / "scripts"
for p in (TOOLS_DIR, CLI_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import rpf_cli  # noqa: E402
from rpf_core import (  # noqa: E402
    TargetFailure,
    export_knowledge_graph_triples,
    inspect_rpf_bundle,
    run_four_axis_audit,
    run_rpf_pipeline,
    validate_sandbox_plugin,
)


def test_four_axis_plugin_validator_and_bridge_pruning(tmp_path: Path) -> None:
    manifest_src = HARNESS_ROOT / "fixtures" / "rpf_manifest.json"
    work_dir = tmp_path / "rpf_ws"
    work_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        HARNESS_ROOT / "fixtures" / "sample_repo",
        work_dir / "sample_repo",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"),
    )
    manifest_copy = work_dir / "rpf_manifest.json"
    manifest_copy.write_text(manifest_src.read_text(encoding="utf-8"), encoding="utf-8")

    report = run_rpf_pipeline(manifest_copy)
    assert report["schema"] == "rpf_core.pipeline_report/1"
    assert report["audit_summary"]["composite_score"] == 1.0
    assert report["audit_summary"]["pruned_count"] == 1
    assert report["plugin_summary"]["compliant"] is True
    assert report["bridge_summary"]["pruned_count"] == 2
    assert report["bridge_summary"]["architecture_commits"] == ["abc1234"]
    assert inspect_rpf_bundle(report["bundle"], verify=True)["envelope_count"] == 3
    assert export_knowledge_graph_triples(report["bundle"])["triple_count"] == 3

    bad_plugin = validate_sandbox_plugin({"name": "bad-fork", "fork_from": "upstream", "service_keys": []})
    assert bad_plugin["facets"]["plugin_validator"]["data"]["compliant"] is False

    try:
        run_four_axis_audit(tmp_path / "missing_repo")
        raise AssertionError("Expected TargetFailure on missing repo")
    except TargetFailure as exc:
        assert exc.failure_kind == "access"


def test_rpf_cli_roundtrip(tmp_path: Path) -> None:
    runner = CliRunner()
    out_file = tmp_path / "rpf_report.json"
    res = runner.invoke(
        rpf_cli.cli,
        ["run-pipeline", str(HARNESS_ROOT / "fixtures" / "rpf_manifest.json"), "--detail", "complete", "-o", str(out_file)],
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["bundle"]["bundle_id"].startswith("rpfb:")

    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text(json.dumps(payload["bundle"]), encoding="utf-8")
    kg_res = runner.invoke(rpf_cli.cli, ["kg-export", str(bundle_file)])
    assert kg_res.exit_code == 0, kg_res.output
    assert json.loads(kg_res.output)["triple_count"] == 3
