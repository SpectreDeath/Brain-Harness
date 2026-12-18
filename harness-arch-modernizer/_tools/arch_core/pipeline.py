"""End-to-end architecture modernization pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .arch_bundle import export_knowledge_graph_triples, export_mermaid_dag, pack_arch_bundle
from .causal_dag import map_causal_dependency_dag
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .monolith_scanner import scan_monolith_hotspots
from .seam_planner import plan_decomposition_file


def run_arch_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_arch_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_arch_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    target_dir = base / str(manifest.get("target_dir") or ".")
    line_thresh = int(manifest.get("line_threshold", 200))

    hot_env = scan_monolith_hotspots(target_dir, line_threshold=line_thresh, budgets=b)
    dag_env = map_causal_dependency_dag(target_dir, budgets=b)
    envelopes = [hot_env, dag_env]

    split_summary: dict[str, Any] = {}
    if manifest.get("monolith_target"):
        sp_env = plan_decomposition_file(
            base / str(manifest["monolith_target"]),
            characterization_tests=manifest.get("characterization_tests") or [],
            budgets=b,
        )
        split_summary = sp_env["facets"]["decomposition_plan"]["data"]
        envelopes.append(sp_env)

    bundle = pack_arch_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    hot_data = hot_env["facets"]["monolith_hotspots"]["data"]
    dag_data = dag_env["facets"]["causal_dag"]["data"]

    return {
        "schema": "arch_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "hotspot_summary": {k: v for k, v in hot_data.items() if k not in ("hotspots", "modules")},
        "dag_summary": {k: v for k, v in dag_data.items() if k not in ("edges", "nodes")},
        "split_summary": {k: v for k, v in split_summary.items() if k != "clusters"},
        "mermaid": export_mermaid_dag(dag_env),
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
