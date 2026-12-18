"""End-to-end external repo audit, BrainBridge pruning & plugin forge pipeline."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .bridge_pruning import analyze_bridge_trajectory
from .four_axis_audit import run_four_axis_audit
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .plugin_validator import validate_sandbox_plugin
from .rpf_bundle import export_knowledge_graph_triples, pack_rpf_bundle


def run_rpf_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_rpf_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_rpf_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []

    audit_summary: dict[str, Any] = {}
    if manifest.get("repo_dir"):
        a_env = run_four_axis_audit(base / str(manifest["repo_dir"]), budgets=b)
        audit_summary = a_env["facets"]["four_axis_audit"]["data"]
        envelopes.append(a_env)

    plugin_summary: dict[str, Any] = {}
    if isinstance(manifest.get("plugin_spec"), dict):
        p_env = validate_sandbox_plugin(manifest["plugin_spec"], source_label=f"{case_id}:plugin")
        plugin_summary = p_env["facets"]["plugin_validator"]["data"]
        envelopes.append(p_env)

    bridge_summary: dict[str, Any] = {}
    if manifest.get("bridge_paths"):
        b_env = analyze_bridge_trajectory(
            manifest["bridge_paths"],
            commits=manifest.get("commits"),
            source_label=f"{case_id}:bridge",
        )
        bridge_summary = b_env["facets"]["bridge_pruning"]["data"]
        envelopes.append(b_env)

    bundle = pack_rpf_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "rpf_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "audit_summary": audit_summary,
        "plugin_summary": plugin_summary,
        "bridge_summary": {k: v for k, v in bridge_summary.items() if k != "retained_paths"},
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
