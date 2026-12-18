"""End-to-end self-evolution pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

from .compass_r3 import evaluate_compass_r3_candidates
from .endogenous_reflector import reflect_file
from .evo_bundle import export_knowledge_graph_triples, pack_evo_bundle
from .harness_diagnostics import diagnose_harness_directory
from .io_guard import Budgets, TargetFailure, bounded_read_json

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "contracts.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
from _compose.contracts import confine_manifest_path  # noqa: E402


def run_evo_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_evo_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_evo_pipeline", path=mp)

    base = mp.resolve().parent
    harness_root = Path(__file__).resolve().parents[2]
    allowed_root = harness_root if base.is_relative_to(harness_root) else base
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []

    diag_summary: dict[str, Any] = {}
    if manifest.get("target_harness"):
        tgt_path = confine_manifest_path(base, manifest["target_harness"], allowed_root=allowed_root, operation="run_evo_pipeline", error_cls=TargetFailure)
        d_env = diagnose_harness_directory(tgt_path)
        diag_summary = d_env["facets"]["harness_diagnostics"]["data"]
        envelopes.append(d_env)

    compass_summary: dict[str, Any] = {}
    if manifest.get("compass_candidates"):
        c_env = evaluate_compass_r3_candidates(manifest["compass_candidates"], source_label=f"{case_id}:compass")
        compass_summary = c_env["facets"]["compass_r3"]["data"]
        envelopes.append(c_env)

    reflection_summary: dict[str, Any] = {}
    if manifest.get("trajectories_file"):
        traj_path = confine_manifest_path(base, manifest["trajectories_file"], allowed_root=allowed_root, operation="run_evo_pipeline", error_cls=TargetFailure)
        r_env = reflect_file(traj_path, budgets=b)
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
