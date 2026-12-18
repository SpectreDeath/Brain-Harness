"""Pure-stdlib ML Ops pipeline emitting pipeline_report/1, bundle/2 & kg_triples/1."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .dataset_compute import assess_compute_budget, plan_dataset_splits
from .deepselect import assess_deepselect_topk
from .io_guard import TargetFailure, bounded_read_json, canonical_json, sha256_hex, utc_now_iso
from .neural_calc import evaluate_mlp_backprop
from .survival import evaluate_survival_cohort


def verify_bundle(payload: dict[str, Any]) -> dict[str, Any]:
    expected = "mlopsb:" + sha256_hex(
        canonical_json({k: v for k, v in payload.items() if k != "bundle_id"})
    )
    bid = payload.get("bundle_id", "")
    if bid != expected:
        raise TargetFailure("integrity", f"Bundle checksum mismatch: {bid} != {expected}", operation="inspect_bundle")
    envelopes = payload.get("envelopes")
    if not isinstance(envelopes, list):
        raise TargetFailure("malformed", "Bundle 'envelopes' must be a list", operation="inspect_bundle")
    if "envelope_count" in payload and payload["envelope_count"] != len(envelopes):
        raise TargetFailure("integrity", "Bundle envelope_count mismatch", operation="inspect_bundle")
    for idx, env in enumerate(envelopes):
        if not isinstance(env, dict) or not str(env.get("evidence_id") or "").startswith("ev:"):
            raise TargetFailure("integrity", f"Envelope {idx} missing valid evidence_id", operation="inspect_bundle")
        exp_ev = "ev:" + sha256_hex(canonical_json({k: v for k, v in env.items() if k != "evidence_id"}))
        if env.get("evidence_id") != exp_ev:
            raise TargetFailure("integrity", f"Envelope {idx} checksum mismatch", operation="inspect_bundle")
    return {"valid": True, "bundle_id": bid, "envelope_count": len(envelopes)}


def export_kg_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    hname = str(bundle.get("harness") or "harness-ml-ops")
    bid = str(bundle.get("bundle_id") or "")
    triples: list[dict[str, Any]] = [
        {"subject": hname, "predicate": "emits_bundle", "object": bid, "provenance": bid, "inferred": False},
        {"subject": hname, "predicate": "domain", "object": "machine_learning", "provenance": bid, "inferred": False},
    ]
    for env in bundle.get("envelopes") or []:
        ev = str(env.get("evidence_id") or "")
        kind = str(env.get("artifact", {}).get("detected_kind") or "")
        triples.append({"subject": bid, "predicate": "contains_evidence", "object": ev, "provenance": ev, "inferred": False})
        triples.append({"subject": ev, "predicate": "has_detected_kind", "object": kind, "provenance": ev, "inferred": False})
        facets = env.get("facets") or {}
        if "mlp_backprop" in facets:
            d = facets["mlp_backprop"]["data"]
            triples.append({"subject": ev, "predicate": "grad_check_passed", "object": str(d["grad_check_passed"]), "provenance": ev, "inferred": False})
        if "deepselect_topk" in facets:
            d = facets["deepselect_topk"]["data"]
            triples.append({"subject": ev, "predicate": "recommended_kernel_variant", "object": d["recommended_variant"], "provenance": ev, "inferred": False})
        if "survival_analysis" in facets:
            d = facets["survival_analysis"]["data"]
            triples.append({"subject": ev, "predicate": "censoring_rate", "object": str(d["overall"]["censoring_rate"]), "provenance": ev, "inferred": False})
        if "dataset_plan" in facets:
            d = facets["dataset_plan"]["data"]
            triples.append({"subject": f"dataset:{d['dataset_name']}", "predicate": "recommended_shards", "object": str(d["recommended_shards"]), "provenance": ev, "inferred": False})
        if "compute_budget" in facets:
            d = facets["compute_budget"]["data"]
            triples.append({"subject": ev, "predicate": "total_vram_gb", "object": str(d["total_vram_gb"]), "provenance": ev, "inferred": False})
    return {"schema": "mlops_core.kg_triples/1", "harness": hname, "triples": triples, "triple_count": len(triples)}


def _load_or_inline(val: Any, base_dir: Path) -> dict[str, Any]:
    if isinstance(val, str):
        return bounded_read_json(base_dir / val)
    if isinstance(val, dict):
        return val
    raise TargetFailure("malformed", "Manifest stage section must be a path or object", operation="run_pipeline")


def run_pipeline(manifest_path: str | Path, *, detail: str = "complete") -> dict[str, Any]:
    mpath = Path(manifest_path).resolve()
    manifest = bounded_read_json(mpath)
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "ML Ops manifest must be a JSON object", operation="run_pipeline")
    base = mpath.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []
    if manifest.get("mlp"):
        envelopes.append(evaluate_mlp_backprop(_load_or_inline(manifest["mlp"], base), target_path=str(manifest["mlp"])))
    if manifest.get("topk"):
        envelopes.append(assess_deepselect_topk(_load_or_inline(manifest["topk"], base), target_path=str(manifest["topk"])))
    if manifest.get("survival"):
        envelopes.append(evaluate_survival_cohort(_load_or_inline(manifest["survival"], base), target_path=str(manifest["survival"])))
    if manifest.get("dataset"):
        envelopes.append(plan_dataset_splits(_load_or_inline(manifest["dataset"], base), target_path=str(manifest["dataset"])))
    if manifest.get("compute"):
        envelopes.append(assess_compute_budget(_load_or_inline(manifest["compute"], base), target_path=str(manifest["compute"])))

    if not envelopes:
        # Support bare manifest with sensible defaults
        envelopes = [evaluate_mlp_backprop({}, target_path=mpath.name), assess_compute_budget({}, target_path=mpath.name)]

    bundle_body = {
        "schema": "mlops_core.bundle/2",
        "evidence_format": 2,
        "harness": "harness-ml-ops",
        "case_id": case_id,
        "created_at_utc": utc_now_iso(),
        "envelope_count": len(envelopes),
        "envelopes": envelopes,
    }
    bundle_id = "mlopsb:" + sha256_hex(canonical_json(bundle_body))
    bundle = {**bundle_body, "bundle_id": bundle_id}
    kg_triples = export_kg_triples(bundle)
    report: dict[str, Any] = {
        "schema": "mlops_core.pipeline_report/1",
        "harness": "harness-ml-ops",
        "case_id": case_id,
        "detail": detail,
        "bundle_id": bundle_id,
        "envelope_count": len(envelopes),
        "triple_count": kg_triples["triple_count"],
        "bundle": bundle,
        "kg_triples": kg_triples,
    }
    return report
