"""End-to-end Kubernetes drift, RBAC, sandbox & Prometheus pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .drift_diff import diff_k8s_drift, validate_prometheus_exposition
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text
from .k8s_bundle import export_knowledge_graph_triples, export_sarif_findings, pack_k8s_bundle
from .manifest_parser import load_manifests_file
from .rbac_audit import audit_k8s_resources


def run_k8s_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_k8s_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_k8s_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_k8s_pipeline", path=mp)
    if not manifest.get("desired_manifests"):
        raise TargetFailure("selection", "Manifest missing required desired_manifests", operation="run_k8s_pipeline", path=mp)
    desired = load_manifests_file(base / str(manifest["desired_manifests"]), budgets=b)
    posture_env = audit_k8s_resources(desired, source_label=str(manifest["desired_manifests"]))
    envelopes = [posture_env]

    drift_summary: dict[str, Any] = {}
    if manifest.get("live_manifests"):
        live = load_manifests_file(base / str(manifest["live_manifests"]), budgets=b)
        d_env = diff_k8s_drift(desired, live, source_label=str(manifest["live_manifests"]))
        drift_summary = d_env["facets"]["manifest_drift"]["data"]
        envelopes.append(d_env)

    prom_summary: dict[str, Any] = {}
    if manifest.get("prometheus_text"):
        p_txt = bounded_read_text(base / str(manifest["prometheus_text"]), b.max_bytes, operation="prom_read")
        p_env = validate_prometheus_exposition(p_txt, source_label=str(manifest["prometheus_text"]))
        prom_summary = p_env["facets"]["prometheus_exposition"]["data"]
        envelopes.append(p_env)

    bundle = pack_k8s_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    sarif = export_sarif_findings(bundle)
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "k8s_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "desired_resource_count": len(desired),
        "rbac_findings": posture_env["facets"]["rbac_audit"]["data"]["finding_count"],
        "sandbox_findings": posture_env["facets"]["sandbox_audit"]["data"]["finding_count"],
        "drift_summary": {k: v for k, v in drift_summary.items() if k != "modified"},
        "prometheus_summary": {k: v for k, v in prom_summary.items() if k not in ("errors", "declared_types")},
        "sarif_result_count": len(sarif["runs"][0]["results"]),
        "kg_triples_count": kg_triples["triple_count"],
        "sarif": sarif,
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
