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
    build_llms_bundle,
    check_ast_doc_sync,
    export_knowledge_graph_triples,
    inspect_doc_bundle,
    link_markdown_references,
    lint_diataxis_docs,
    ranked_drift_findings,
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


def test_unambiguous_markdown_cross_linker_and_cli(tmp_path: Path) -> None:
    md = (
        "See PR #42 and paper 2610.07447 and `aa-calibrated-keep-rule`.\n"
        "Ambiguous #99 should stay plain.\n"
        "Already linked [#42](https://github.com/org/repo/pull/42) stays untouched.\n"
        "```python\n"
        "# #42 and 2610.07447 inside code fence must stay untouched\n"
        "```\n"
    )
    env = link_markdown_references(
        md,
        related_ids={"aa-calibrated-keep-rule": "./aa-calibrated-keep-rule.md"},
        source_urls=[
            "https://github.com/org/repo/pull/42",
            "https://arxiv.org/abs/2610.07447",
            "https://github.com/org/repo-a/pull/99",
            "https://github.com/org/repo-b/issues/99",
        ],
    )
    cdata = env["facets"]["cross_link_audit"]["data"]
    assert cdata["changed"] is True
    assert cdata["edit_count"] == 3
    assert "#99" in cdata["ambiguous_skipped"]
    linked = cdata["linked_markdown"]
    assert "[#42](https://github.com/org/repo/pull/42)" in linked
    assert "[2610.07447](https://arxiv.org/abs/2610.07447)" in linked
    assert "[aa-calibrated-keep-rule](./aa-calibrated-keep-rule.md)" in linked
    assert "Ambiguous #99 should stay plain." in linked
    assert "# #42 and 2610.07447 inside code fence must stay untouched" in linked

    md_file = tmp_path / "note.md"
    md_file.write_text("Check #42.\n", encoding="utf-8")
    refs_file = tmp_path / "refs.json"
    refs_file.write_text(json.dumps({"source_urls": ["https://github.com/org/repo/pull/42"]}), encoding="utf-8")
    runner = CliRunner()
    res = runner.invoke(doc_cli.cli, ["link-refs", str(md_file), "--refs", str(refs_file)])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["facets"]["cross_link_audit"]["data"]["edit_count"] == 1


def test_llms_bundle_generation_and_ranked_drift_findings(tmp_path: Path) -> None:
    sections = [
        {
            "id": "intro",
            "title": "Intro <v1> & $math$",
            "path": "docs/intro.md",
            "category": "Guides",
            "summary": "<!-- license header -->\nUses `<Tag>` & `{var}` safely.",
            "content": "<!-- stripped license -->\n# Heading\n\nBody text.\n```html\n<!-- kept inside code fence -->\n```",
        },
        {
            "id": "large",
            "title": "Large API",
            "path": "docs/api.md",
            "category": "Reference",
            "content": "\n".join(f"Line {i}: documented detail payload here." for i in range(40)),
        },
    ]
    env = build_llms_bundle(sections, title="Test Index", max_chunk_bytes=512)
    bdata = env["facets"]["llms_bundle"]["data"]
    assert "stripped license" not in bdata["chunks"][0]["content"]
    assert "<!-- kept inside code fence -->" in "".join(c["content"] for c in bdata["chunks"])
    assert "\\<Tag\\>" in bdata["llms_txt"]
    assert "\\$math\\$" in bdata["llms_txt"]
    assert bdata["chunk_count"] >= 2
    assert all(c["byte_size"] <= 512 for c in bdata["chunks"])

    py_mod = tmp_path / "mod.py"
    py_mod.write_text(
        "def documented_no_doc():\n    return 1\n\ndef missing_symbol_and_doc():\n    return 2\n",
        encoding="utf-8",
    )
    doc_md = tmp_path / "api.md"
    doc_md.write_text("# `documented_no_doc`\n\n# `old_removed_symbol`\n", encoding="utf-8")

    drift = ranked_drift_findings([py_mod], [doc_md])["facets"]["ranked_drift"]["data"]
    kinds = [f["finding_kind"] for f in drift["findings"]]
    assert kinds == ["undocumented_public_symbol", "stale_doc_heading", "missing_docstring"]
    assert drift["findings"][0]["symbol"] == "missing_symbol_and_doc"
    assert drift["findings"][0]["evidence"]
