"""Standalone tests for pure-stdlib `_tools/lit_core` and `lit_cli.py`."""

from __future__ import annotations

import json
from pathlib import Path
import sys

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_DIR = HARNESS_ROOT / ".agents" / "skills" / "book-to-skill-forge" / "scripts"
for p in (TOOLS_DIR, CLI_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import lit_cli  # noqa: E402
from lit_core import (  # noqa: E402
    TargetFailure,
    build_isnad_vault_item,
    distill_dual_lens_skill,
    export_knowledge_graph_triples,
    inspect_lit_bundle,
    run_lit_pipeline,
)


def test_dual_lens_transcript_vault_and_tfidf() -> None:
    report = run_lit_pipeline(HARNESS_ROOT / "fixtures" / "lit_manifest.json")
    assert report["schema"] == "lit_core.pipeline_report/1"
    assert report["dual_lens_summary"]["skill_name"] == "isnad-chapter-distiller"
    assert report["dual_lens_summary"]["card_ascii"] is True
    assert report["vault_summary"]["isnad_status"] == "VERIFIED"
    assert report["vault_summary"]["verified_count"] == 2
    assert report["tfidf_summary"]["link_count"] == 1
    assert inspect_lit_bundle(report["bundle"], verify=True)["envelope_count"] == 3
    assert export_knowledge_graph_triples(report["bundle"])["triple_count"] == 3

    unverified = build_isnad_vault_item("00:00:01.000 --> 00:00:02.000\nActual spoken text.\n", [{"claim": "Fake", "quote": "Missing quote"}], source_id="mem:vtt")
    assert unverified["facets"]["transcript_vault"]["data"]["isnad_status"] == "UNVERIFIED"

    try:
        distill_dual_lens_skill("   ", skill_name="empty")
        raise AssertionError("Expected TargetFailure on empty source")
    except TargetFailure as exc:
        assert exc.failure_kind == "selection"


def test_lit_cli_roundtrip(tmp_path: Path) -> None:
    runner = CliRunner()
    out_file = tmp_path / "lit_report.json"
    res = runner.invoke(
        lit_cli.cli,
        ["run-pipeline", str(HARNESS_ROOT / "fixtures" / "lit_manifest.json"), "--detail", "complete", "-o", str(out_file)],
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["bundle"]["bundle_id"].startswith("litb:")

    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text(json.dumps(payload["bundle"]), encoding="utf-8")
    kg_res = runner.invoke(lit_cli.cli, ["kg-export", str(bundle_file)])
    assert kg_res.exit_code == 0, kg_res.output
    assert json.loads(kg_res.output)["triple_count"] == 3
