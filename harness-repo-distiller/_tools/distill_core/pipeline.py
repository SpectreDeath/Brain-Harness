"""End-to-end repository & trajectory distillation pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .distill_bundle import export_knowledge_graph_triples, pack_distill_bundle
from .dual_ki_stage import stage_dual_ki_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .trajectory_okf import harvest_trajectory_okf
from .verbatim_quotes import verify_verbatim_quotes


def run_distill_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_distill_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_distill_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []

    quotes_summary: dict[str, Any] = {}
    isnad_ok = False
    if manifest.get("raw_dir") and manifest.get("quotes"):
        q_env = verify_verbatim_quotes(base / str(manifest["raw_dir"]), manifest["quotes"], budgets=b, source_label=f"{case_id}:quotes")
        quotes_summary = q_env["facets"]["verbatim_quotes"]["data"]
        isnad_ok = bool(quotes_summary.get("isnad_verified"))
        envelopes.append(q_env)

    traj_summary: dict[str, Any] = {}
    if manifest.get("trajectory_path"):
        events = bounded_read_json(base / str(manifest["trajectory_path"]), b.max_bytes, operation="trajectory_read")
        t_env = harvest_trajectory_okf(events, budgets=b, source_label=str(manifest["trajectory_path"]))
        traj_summary = t_env["facets"]["trajectory_okf"]["data"]
        envelopes.append(t_env)

    ki_summary: dict[str, Any] = {}
    if isinstance(manifest.get("ki_spec"), dict):
        k_env = stage_dual_ki_bundle(manifest["ki_spec"], isnad_verified=isnad_ok, source_label=f"{case_id}:ki_stage")
        ki_summary = k_env["facets"]["dual_ki_stage"]["data"]
        envelopes.append(k_env)

    bundle = pack_distill_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "distill_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "quotes_summary": {k: v for k, v in quotes_summary.items() if k != "quotes"},
        "trajectory_summary": traj_summary,
        "ki_stage_summary": {k: v for k, v in ki_summary.items() if k not in ("narrative_md", "meta_json")},
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
