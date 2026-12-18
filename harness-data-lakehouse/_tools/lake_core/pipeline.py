"""End-to-end data lakehouse pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .data_contract import validate_data_contract
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text
from .lake_bundle import export_knowledge_graph_triples, pack_lake_bundle
from .medallion_profiler import parse_tabular_text, profile_medallion_dataset
from .sql_dag_verifier import verify_sql_dag


def run_lake_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_lake_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_lake_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []

    rows: list[dict[str, Any]] = []
    omitted_rows = 0
    if manifest.get("dataset_path"):
        ds_path = base / str(manifest["dataset_path"])
        fmt = str(manifest.get("dataset_format") or ("jsonl" if ds_path.suffix.lower() == ".jsonl" else "csv"))
        rows, omitted_rows = parse_tabular_text(bounded_read_text(ds_path, b.max_bytes, operation="dataset_read"), fmt=fmt, max_rows=b.max_rows)

    contract_summary: dict[str, Any] = {}
    if manifest.get("contract_path"):
        contract = bounded_read_json(base / str(manifest["contract_path"]), b.max_bytes, operation="contract_read")
        c_env = validate_data_contract(contract, sample_rows=rows or None, source_label=str(manifest["contract_path"]))
        contract_summary = c_env["facets"]["data_contract"]["data"]
        envelopes.append(c_env)

    profile_summary: dict[str, Any] = {}
    if rows:
        p_env = profile_medallion_dataset(
            rows,
            key_field=str(manifest.get("key_field") or "entity_id"),
            omitted_rows=omitted_rows,
            source_label=str(manifest.get("dataset_path") or f"{case_id}:dataset"),
        )
        profile_summary = p_env["facets"]["medallion_profile"]["data"]
        envelopes.append(p_env)

    dag_summary: dict[str, Any] = {}
    if manifest.get("sql_dag_path"):
        queries = bounded_read_json(base / str(manifest["sql_dag_path"]), b.max_bytes, operation="sql_dag_read")
        d_env = verify_sql_dag(queries, budgets=b, source_label=str(manifest["sql_dag_path"]))
        dag_summary = d_env["facets"]["sql_dag"]["data"]
        envelopes.append(d_env)

    bundle = pack_lake_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "lake_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "contract_summary": contract_summary,
        "profile_summary": {k: v for k, v in profile_summary.items() if k != "columns"},
        "sql_dag_summary": dag_summary,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
