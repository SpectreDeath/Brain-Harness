"""End-to-end self-evolution pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .compass_r3 import evaluate_compass_r3_candidates
from .endogenous_reflector import reflect_file
from .evo_bundle import export_knowledge_graph_triples, pack_evo_bundle
from .harness_diagnostics import diagnose_harness_directory
from .io_guard import Budgets, TargetFailure, bounded_read_json


def run_evo_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_evo_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_evo_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "EVO-DEMO-001")
    envelopes: list[dict[str, Any]] = []

    diag_summary: dict[str, Any] = {}
    if manifest.get("target_harness"):
        d_env = diagnose_harness_directory(base / str(manifest["target_harness"]))
        diag_summary = d_env["facets"]["harness_diagnostics"]["data"]
        envelopes.append(d_env)

    compass_summary: dict[str, Any] = {}
    if manifest.get("compass_candidates"):
        c_env = evaluate_compass_r3_candidates(manifest["compass_candidates"], source_label=f"{case_id}:compass")
        compass_summary = c_env["facets"]["compass_r3"]["data"]
        envelopes.append(c_env)

    reflection_summary: dict[str, Any] = {}
    if manifest.get("trajectories_file"):
        r_env = reflect_file(base / str(manifest["trajectories_file"]), budgets=b)
        reflection_summary = r_env["facets"]["endogenous_reflection"]["data"]
        envelopes.append(r_env)

    bundle = pack_evo_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "evo_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "diagnostics_summary": diag_summary,
        "compass_summary": {k: v for k, v in compass_summary.items() if k != "candidates"},
        "reflection_summary": {k: v for k, v in reflection_summary.items() if k != "staged_proposals"},
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
