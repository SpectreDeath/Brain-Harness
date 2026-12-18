"""End-to-end documentation architecture pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .ast_doc_sync import check_ast_doc_sync
from .diagram_topo import validate_architecture_diagram
from .diataxis_lint import lint_diataxis_docs
from .doc_bundle import export_knowledge_graph_triples, pack_doc_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_json


def run_doc_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_doc_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_doc_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []

    ast_summary: dict[str, Any] = {}
    if manifest.get("python_sources") and manifest.get("reference_docs"):
        py_files = [base / str(p) for p in manifest["python_sources"]]
        doc_files = [base / str(d) for d in manifest["reference_docs"]]
        a_env = check_ast_doc_sync(py_files, doc_files, budgets=b, source_label=f"{case_id}:ast_sync")
        ast_summary = a_env["facets"]["ast_doc_sync"]["data"]
        envelopes.append(a_env)

    diataxis_summary: dict[str, Any] = {}
    if manifest.get("docs_dir"):
        openapi = base / str(manifest["openapi_spec"]) if manifest.get("openapi_spec") else None
        d_env = lint_diataxis_docs(base / str(manifest["docs_dir"]), openapi_path=openapi, budgets=b)
        diataxis_summary = d_env["facets"]["diataxis_lint"]["data"]
        envelopes.append(d_env)

    diagram_summary: dict[str, Any] = {}
    if manifest.get("diagram_spec"):
        spec = bounded_read_json(base / str(manifest["diagram_spec"]), b.max_bytes, operation="diagram_read")
        g_env = validate_architecture_diagram(spec, budgets=b, source_label=str(manifest["diagram_spec"]))
        diagram_summary = g_env["facets"]["diagram_topo"]["data"]
        envelopes.append(g_env)

    if not envelopes:
        raise TargetFailure("selection", "Manifest must declare at least one documentation stage", operation="run_doc_pipeline", path=mp)

    bundle = pack_doc_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "doc_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "ast_sync_summary": {k: v for k, v in ast_summary.items() if k not in ("missing_docstring_symbols",)},
        "diataxis_summary": {k: v for k, v in diataxis_summary.items() if k not in ("broken_links", "heading_skips")},
        "diagram_summary": {k: v for k, v in diagram_summary.items() if k != "mermaid"},
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
