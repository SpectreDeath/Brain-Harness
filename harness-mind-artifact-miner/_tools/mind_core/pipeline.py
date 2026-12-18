"""End-to-end IDE brain & sandbox artifact mining pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .brain_timeline import mine_brain_timeline
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .mind_bundle import export_knowledge_graph_triples, pack_mind_bundle
from .questio_gate import evaluate_questio_gate
from .temp_salvage import salvage_temp_sandbox


def run_mind_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_mind_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_mind_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []

    salvage_summary: dict[str, Any] = {}
    if manifest.get("sandbox_dir"):
        s_env = salvage_temp_sandbox(base / str(manifest["sandbox_dir"]), budgets=b)
        salvage_summary = s_env["facets"]["temp_salvage"]["data"]
        envelopes.append(s_env)

    timeline_summary: dict[str, Any] = {}
    if manifest.get("timeline_path"):
        events = bounded_read_json(base / str(manifest["timeline_path"]), b.max_bytes, operation="timeline_read")
        t_env = mine_brain_timeline(events, source_label=str(manifest["timeline_path"]))
        timeline_summary = t_env["facets"]["brain_timeline"]["data"]
        envelopes.append(t_env)

    questio_summary: dict[str, Any] = {}
    if isinstance(manifest.get("questio"), dict):
        q_env = evaluate_questio_gate(manifest["questio"], source_label=f"{case_id}:questio")
        questio_summary = q_env["facets"]["questio_gate"]["data"]
        envelopes.append(q_env)

    bundle = pack_mind_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "mind_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "salvage_summary": {k: v for k, v in salvage_summary.items() if k != "salvaged_artifacts"},
        "timeline_summary": {k: v for k, v in timeline_summary.items() if k != "timeline"},
        "questio_summary": questio_summary,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
