"""Standalone tests for pure-stdlib `_tools/skf_core` and `skf_cli.py`."""

from __future__ import annotations

import json
from pathlib import Path
import sys

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_DIR = HARNESS_ROOT / ".agents" / "skills" / "skill-eval-assurance-runner" / "scripts"
for p in (TOOLS_DIR, CLI_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import skf_cli  # noqa: E402
from skf_core import (  # noqa: E402
    TargetFailure,
    build_skill_scaffold,
    export_knowledge_graph_triples,
    inspect_skf_bundle,
    lint_skill_dir,
    run_skf_pipeline,
    wilson_ci_95,
)


def test_skill_lint_wilson_and_scaffold(tmp_path: Path) -> None:
    report = run_skf_pipeline(HARNESS_ROOT / "fixtures" / "skf_manifest.json")
    assert report["schema"] == "skf_core.pipeline_report/1"
    assert report["lint_summary"]["compliant"] is True
    assert report["lint_summary"]["card_ascii"] is True
    assert report["assurance_summary"]["uplift"] == 0.4
    assert report["assurance_summary"]["pass_gate"] is True
    assert report["scaffold_summary"]["card_ascii"] is True
    assert inspect_skf_bundle(report["bundle"], verify=True)["envelope_count"] == 3
    assert export_knowledge_graph_triples(report["bundle"])["triple_count"] == 3

    rate, lo, hi = wilson_ci_95(18, 20)
    assert rate == 0.9 and 0.65 < lo < rate < hi < 1.0

    bad_skill = tmp_path / "bad-skill"
    bad_skill.mkdir()
    (bad_skill / "SKILL.md").write_text("---\nname: bad\n---\nNo boundary.\n", encoding="utf-8")
    bad_res = lint_skill_dir(bad_skill)
    assert bad_res["facets"]["skill_lint"]["data"]["compliant"] is False

    try:
        build_skill_scaffold({"name": "too-long", "description": "x" * 241})
        raise AssertionError("Expected TargetFailure for >240-char description")
    except TargetFailure as exc:
        assert exc.failure_kind == "malformed"


def test_skf_cli_roundtrip(tmp_path: Path) -> None:
    runner = CliRunner()
    out_file = tmp_path / "skf_report.json"
    res = runner.invoke(
        skf_cli.cli,
        ["run-pipeline", str(HARNESS_ROOT / "fixtures" / "skf_manifest.json"), "--detail", "complete", "-o", str(out_file)],
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["bundle"]["bundle_id"].startswith("skfb:")

    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text(json.dumps(payload["bundle"]), encoding="utf-8")
    kg_res = runner.invoke(skf_cli.cli, ["kg-export", str(bundle_file)])
    assert kg_res.exit_code == 0, kg_res.output
    assert json.loads(kg_res.output)["triple_count"] == 3
