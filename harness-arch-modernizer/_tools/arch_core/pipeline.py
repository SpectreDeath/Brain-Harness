"""End-to-end architecture modernization pipeline orchestration."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .arch_bundle import export_knowledge_graph_triples, export_mermaid_dag, pack_arch_bundle
from .causal_dag import map_causal_dependency_dag
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .monolith_scanner import scan_monolith_hotspots
from .seam_planner import plan_decomposition_file
from .spannercg import SPANNERCG_SCHEMA, SpannercgBudgets, index_code_graph, query_code_graph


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


def _resolve_manifest_subpath(base: Path, rel_value: Any, *, field_name: str, manifest_path: Path) -> Path:
    if not isinstance(rel_value, str) or not rel_value.strip():
        raise TargetFailure("selection", f"Manifest field {field_name!r} must be a non-empty relative path", operation="run_spannercg_pipeline", path=manifest_path)
    rel_path = Path(rel_value.strip())
    if rel_path.is_absolute():
        raise TargetFailure("access", f"Absolute {field_name} not allowed in manifest: {rel_value}", operation="run_spannercg_pipeline", path=manifest_path)
    real_base = Path(os.path.realpath(str(base)))
    resolved = Path(os.path.realpath(str(base / rel_path)))
    if not resolved.is_relative_to(real_base):
        raise TargetFailure("access", f"{field_name} escapes manifest directory: {rel_value}", operation="run_spannercg_pipeline", path=manifest_path)
    return resolved


def run_spannercg_pipeline(
    manifest_path: str | Path,
    *,
    budgets: SpannercgBudgets | None = None,
) -> dict[str, Any]:
    """Run bounded static AST ``spannercg`` indexing and queries from a manifest, emitting a KG-ready bundle."""
    mp = Path(manifest_path)
    io_budgets = Budgets()
    manifest = bounded_read_json(mp, io_budgets.max_bytes, operation="run_spannercg_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_spannercg_pipeline", path=mp)

    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_spannercg_pipeline", path=mp)

    base = mp.parent.resolve()
    root_dir = _resolve_manifest_subpath(base, manifest.get("root_dir"), field_name="root_dir", manifest_path=mp)

    state_path: Path | None = None
    if manifest.get("state_file") is not None:
        state_path = _resolve_manifest_subpath(base, manifest.get("state_file"), field_name="state_file", manifest_path=mp)

    if budgets is not None:
        cg_budgets = budgets
    else:
        raw_limits = manifest.get("limits")
        if raw_limits is None:
            cg_budgets = SpannercgBudgets()
        elif isinstance(raw_limits, dict):
            defaults = SpannercgBudgets()
            cg_budgets = SpannercgBudgets(
                max_files=raw_limits.get("max_files", defaults.max_files),
                max_bytes=raw_limits.get("max_bytes", defaults.max_bytes),
                max_total_bytes=raw_limits.get("max_total_bytes", defaults.max_total_bytes),
                max_nodes=raw_limits.get("max_nodes", defaults.max_nodes),
                max_edges=raw_limits.get("max_edges", defaults.max_edges),
                max_warnings=raw_limits.get("max_warnings", defaults.max_warnings),
            )
        else:
            raise TargetFailure("malformed", "Manifest 'limits' must be a JSON object", operation="run_spannercg_pipeline", path=mp)

    env = index_code_graph(
        root_dir,
        state_path=state_path,
        budgets=cg_budgets,
        root_label=str(manifest.get("root_label") or manifest.get("root_dir")),
    )
    cg_data = env["facets"]["spannercg"]["data"]
    assert cg_data["schema"] == SPANNERCG_SCHEMA

    query_summary: dict[str, Any] = {}
    raw_queries = manifest.get("queries")
    if isinstance(raw_queries, dict) and any(raw_queries.get(k) for k in ("callers", "imports", "symbol")):
        query_summary = query_code_graph(
            env,
            callers=raw_queries.get("callers"),
            imports=raw_queries.get("imports"),
            symbol=raw_queries.get("symbol"),
        )

    bundle = pack_arch_bundle([env], case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "arch_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "spannercg_summary": {
            "root_label": cg_data["root_label"],
            "tree_sha256": cg_data["tree_sha256"],
            "coverage_status": env["facets"]["spannercg"]["coverage"]["status"],
            "absence_claimable": cg_data["absence_claimable"],
            "execution_performed": cg_data["execution_performed"],
            "network_access": cg_data["network_access"],
            "module_count": cg_data["module_count"],
            "parsed_file_count": cg_data["parsed_file_count"],
            "unparsed_file_count": cg_data["unparsed_file_count"],
            "symbol_count": cg_data["symbol_count"],
            "import_edge_count": cg_data["import_edge_count"],
            "call_edge_count": cg_data["call_edge_count"],
            "dynamic_call_count": cg_data["dynamic_call_count"],
            "cdc": cg_data["cdc"],
            "unparsed_files": cg_data["unparsed_files"],
            "queries": query_summary,
        },
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
