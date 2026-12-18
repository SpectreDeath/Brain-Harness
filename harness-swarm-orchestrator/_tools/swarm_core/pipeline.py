"""End-to-end swarm orchestration pipeline."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .consensus_voting import evaluate_swarm_consensus
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .swarm_bundle import export_knowledge_graph_triples, pack_swarm_bundle
from .textual_backprop import run_textual_backprop
from .turn_scheduler import schedule_orca_turns


def run_swarm_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_swarm_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_swarm_pipeline", path=mp)

    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []

    turn_summary: dict[str, Any] = {}
    if manifest.get("tasks"):
        t_env = schedule_orca_turns(
            manifest["tasks"],
            swarm_id=case_id,
            max_hop_depth=int(manifest.get("max_hop_depth", 4)),
            budgets=b,
        )
        turn_summary = t_env["facets"]["turn_schedule"]["data"]
        envelopes.append(t_env)

    consensus_summary: dict[str, Any] = {}
    if manifest.get("ballots"):
        c_env = evaluate_swarm_consensus(
            manifest["ballots"],
            weights=manifest.get("weights"),
            source_label=f"{case_id}:consensus",
        )
        consensus_summary = c_env["facets"]["consensus_vote"]["data"]
        envelopes.append(c_env)

    backprop_summary: dict[str, Any] = {}
    if manifest.get("ann_dag"):
        dag = manifest["ann_dag"]
        edges = [(str(e[0]), str(e[1])) for e in (dag.get("edges") or [])]
        b_env = run_textual_backprop(
            dag["nodes"],
            edges,
            dag.get("terminal_losses") or {},
            momentum=float(dag.get("momentum", 0.7)),
            source_label=f"{case_id}:backprop",
        )
        backprop_summary = b_env["facets"]["textual_backprop"]["data"]
        envelopes.append(b_env)

    bundle = pack_swarm_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "swarm_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "turn_summary": {k: v for k, v in turn_summary.items() if k not in ("settled", "violations")},
        "consensus_summary": {k: v for k, v in consensus_summary.items() if k != "rankings"},
        "backprop_summary": {k: v for k, v in backprop_summary.items() if k != "updates"},
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
