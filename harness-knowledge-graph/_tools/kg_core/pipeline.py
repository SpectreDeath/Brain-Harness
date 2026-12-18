"""End-to-end Knowledge Graph pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .cypher_etl import generate_idempotent_cypher_plan, lint_cypher_file
from .graph_fusion import fuse_triple_envelopes
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .kg_bundle import export_mermaid_graph, pack_kg_bundle
from .ontology_gruber import validate_ontology_file
from .sql_cte_verifier import analyze_sql_file, verify_hierarchy_in_sqlite
from .triple_ingest import ingest_triples_file


def run_kg_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Run full KG pipeline from a ``kg_manifest.json`` file."""
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_kg_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_kg_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    as_of = manifest.get("as_of")

    triple_envs = [ingest_triples_file(base / rel, budgets=b) for rel in (manifest.get("triple_sources") or [])]
    fused_env = fuse_triple_envelopes(triple_envs, as_of=as_of, source_label=case_id, budgets=b)
    fused_data = fused_env["facets"]["fused_graph"]["data"]
    fused_triples = fused_data["triples"]

    all_envs: list[dict[str, Any]] = [*triple_envs, fused_env]

    ont_summary: dict[str, Any] = {}
    if manifest.get("ontology_spec"):
        ont_env = validate_ontology_file(base / str(manifest["ontology_spec"]), triples=fused_triples, budgets=b)
        ont_summary = ont_env["facets"]["gruber_validation"]["data"]
        all_envs.append(ont_env)

    cypher_lint_summary: dict[str, Any] = {}
    if manifest.get("cypher_query"):
        c_env = lint_cypher_file(base / str(manifest["cypher_query"]), budgets=b)
        cypher_lint_summary = c_env["facets"]["cypher_lint"]["data"]
        all_envs.append(c_env)

    etl_env = generate_idempotent_cypher_plan(fused_triples, source_label=f"{case_id}:cypher_etl")
    all_envs.append(etl_env)

    sql_static_summary: dict[str, Any] = {}
    if manifest.get("sql_cte"):
        s_env = analyze_sql_file(base / str(manifest["sql_cte"]), budgets=b)
        sql_static_summary = s_env["facets"]["sql_cte_static_audit"]["data"]
        all_envs.append(s_env)

    sqlite_env = verify_hierarchy_in_sqlite(
        fused_triples,
        root_node=manifest.get("cte_root"),
        max_depth=int(manifest.get("cte_max_depth", 6)),
        source_label=f"{case_id}:sqlite_cte",
    )
    sql_exec_summary = sqlite_env["facets"]["sql_cte_execution"]["data"]
    all_envs.append(sqlite_env)

    bundle = pack_kg_bundle(all_envs, case_id=case_id, notes=str(manifest.get("notes") or ""))
    mermaid = export_mermaid_graph(fused_env)

    return {
        "schema": "kg_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "fusion_summary": {k: v for k, v in fused_data.items() if k != "triples"},
        "communities_count": fused_env["facets"]["communities"]["data"]["community_count"],
        "ontology_summary": {k: v for k, v in ont_summary.items() if k != "findings"},
        "cypher_lint_summary": {k: v for k, v in cypher_lint_summary.items() if k != "diagnostics"},
        "cypher_etl_chunks": etl_env["facets"]["cypher_etl_plan"]["data"]["chunk_count"],
        "sql_cte_static_summary": {k: v for k, v in sql_static_summary.items() if k != "diagnostics"},
        "sql_cte_summary": {k: v for k, v in sql_exec_summary.items() if k != "paths"},
        "mermaid": mermaid,
        "bundle": bundle,
    }
