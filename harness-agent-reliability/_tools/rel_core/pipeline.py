"""End-to-end reliability, calibration & uncertainty pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

from .calibration import compute_calibration_report
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .rel_bundle import export_knowledge_graph_triples, pack_rel_bundle
from .reliability_eval import evaluate_5level_reliability, paired_t_test_regression
from .uncertainty_guard import audit_uncertainty_3layer

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "contracts.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
from _compose.contracts import confine_manifest_path  # noqa: E402


def run_rel_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_rel_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_rel_pipeline", path=mp)

    base = mp.resolve().parent
    harness_root = Path(__file__).resolve().parents[2]
    allowed_root = harness_root if base.is_relative_to(harness_root) else base
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []

    cal_summary: dict[str, Any] = {}
    if manifest.get("calibration_file"):
        cal_path = confine_manifest_path(base, manifest["calibration_file"], allowed_root=allowed_root, operation="rel_cal", error_cls=TargetFailure)
        cal = bounded_read_json(cal_path, b.max_bytes, operation="rel_cal")
        c_env = compute_calibration_report(cal["probabilities"], cal["labels"], source_label=str(manifest["calibration_file"]))
        cal_summary = c_env["facets"]["calibration_metrics"]["data"]
        envelopes.append(c_env)

    unc_summary: dict[str, Any] = {}
    if manifest.get("uncertainty_file"):
        unc_path = confine_manifest_path(base, manifest["uncertainty_file"], allowed_root=allowed_root, operation="rel_unc", error_cls=TargetFailure)
        unc = bounded_read_json(unc_path, b.max_bytes, operation="rel_unc")
        u_env = audit_uncertainty_3layer(
            top_probs=unc["top_probs"],
            rollout_answers=unc["rollout_answers"],
            response_text=str(unc.get("response_text") or ""),
            source_label=str(manifest["uncertainty_file"]),
        )
        unc_summary = u_env["facets"]["uncertainty_interception"]["data"]
        envelopes.append(u_env)

    reg_summary: dict[str, Any] = {}
    if manifest.get("regression_file"):
        reg_path = confine_manifest_path(base, manifest["regression_file"], allowed_root=allowed_root, operation="rel_reg", error_cls=TargetFailure)
        reg = bounded_read_json(reg_path, b.max_bytes, operation="rel_reg")
        r_env = paired_t_test_regression(reg["baseline"], reg["candidate"], source_label=str(manifest["regression_file"]))
        reg_summary = r_env["facets"]["paired_regression"]["data"]
        envelopes.append(r_env)

    gate_summary: dict[str, Any] = {}
    if manifest.get("reliability_spec"):
        g_env = evaluate_5level_reliability(manifest["reliability_spec"], source_label=f"{case_id}:gate")
        gate_summary = g_env["facets"]["reliability_gate"]["data"]
        envelopes.append(g_env)

    if not envelopes:
        raise TargetFailure("selection", "Manifest must enable at least one evaluation stage", operation="run_rel_pipeline", path=mp)

    bundle = pack_rel_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "rel_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "calibration_summary": {k: v for k, v in cal_summary.items() if k != "selectivity_curve"},
        "uncertainty_summary": unc_summary,
        "regression_summary": reg_summary,
        "gate_summary": gate_summary,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
        "eval_report": {
            "schema": "rel_core.eval_report/1",
            "source_harness": "harness-agent-reliability",
            "case_id": case_id,
            "candidates": [
                {
                    "candidate_id": f"{case_id}-candidate",
                    "reward_uplift": round(float(reg_summary["mean_delta"]), 6) if "mean_delta" in reg_summary else None,
                    "generalization_score": round(max(0.0, min(1.0, 1.0 - float(cal_summary["ece"]))), 6) if "ece" in cal_summary else None,
                    "measured_envelope_count": len(envelopes),
                    "regression_detected": reg_summary.get("verdict") == "REGRESSION" if reg_summary else None,
                }
            ],
        },
    }
