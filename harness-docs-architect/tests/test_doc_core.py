"""Standalone tests for pure-stdlib `_tools/doc_core` and `doc_cli.py`."""

from __future__ import annotations

import json
from pathlib import Path
import sys

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_DIR = HARNESS_ROOT / ".agents" / "skills" / "developer-docs-architect" / "scripts"
for p in (TOOLS_DIR, CLI_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import doc_cli  # noqa: E402
from doc_core import (  # noqa: E402
    TargetFailure,
    check_ast_doc_sync,
    export_knowledge_graph_triples,
    inspect_doc_bundle,
    lint_diataxis_docs,
    run_doc_pipeline,
    validate_architecture_diagram,
)


def test_ast_sync_diataxis_and_diagram_topology(tmp_path: Path) -> None:
    report = run_doc_pipeline(HARNESS_ROOT / "fixtures" / "doc_manifest.json")
    assert report["schema"] == "doc_core.pipeline_report/1"
    assert report["ast_sync_summary"]["compliant"] is True
    assert report["ast_sync_summary"]["sync_ratio"] == 1.0
    assert report["diataxis_summary"]["compliant"] is True
    assert report["diagram_summary"]["compliant"] is True
    assert report["diagram_summary"]["has_cycle"] is False
    assert report["kg_triples"]["schema"] == "doc_core.kg_triples/1"

    inspected = inspect_doc_bundle(report["bundle"], verify=True)
    assert inspected["envelope_count"] == 3

    cyclic_spec = {
        "nodes": [{"id": "a"}, {"id": "b"}],
        "edges": [{"source": "a", "target": "b"}, {"source": "b", "target": "a"}],
    }
    cyc = validate_architecture_diagram(cyclic_spec)
    assert cyc["facets"]["diagram_topo"]["data"]["has_cycle"] is True
    assert cyc["facets"]["diagram_topo"]["data"]["compliant"] is False

    bad_py = tmp_path / "broken.py"
    bad_py.write_text("def incomplete(:\n", encoding="utf-8")
    try:
        check_ast_doc_sync([bad_py], [HARNESS_ROOT / "fixtures" / "sample_docs" / "reference.md"])
        raise AssertionError("Expected TargetFailure for malformed Python")
    except TargetFailure as exc:
        assert exc.failure_kind == "malformed"

    missing_lint = lint_diataxis_docs(HARNESS_ROOT / "fixtures" / "sample_docs")
    assert missing_lint["facets"]["diataxis_lint"]["data"]["quadrant_counts"]["tutorial"] >= 1
    assert export_knowledge_graph_triples(report["bundle"])["triple_count"] == 3


def test_doc_cli_roundtrip(tmp_path: Path) -> None:
    runner = CliRunner()
    out_file = tmp_path / "doc_report.json"
    res = runner.invoke(
        doc_cli.cli,
        ["run-pipeline", str(HARNESS_ROOT / "fixtures" / "doc_manifest.json"), "--detail", "complete", "-o", str(out_file)],
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["bundle"]["bundle_id"].startswith("docb:")

    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text(json.dumps(payload["bundle"]), encoding="utf-8")
    kg_res = runner.invoke(doc_cli.cli, ["kg-export", str(bundle_file)])
    assert kg_res.exit_code == 0, kg_res.output
    assert json.loads(kg_res.output)["triple_count"] == 3
