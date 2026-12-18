"""End-to-end kernel-plugin-dev pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .dataclass_audit import audit_python_arch_file
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .kernel_driver_bridge import audit_kernel_driver_file
from .kpd_bundle import export_knowledge_graph_triples, pack_kpd_bundle
from .seam_dag import audit_ioc_dag_file, audit_mirror_files
from .shift_left_gate import scan_shift_left_file


def run_kpd_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_kpd_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_kpd_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []

    dag_summary: dict[str, Any] = {}
    if manifest.get("plugin_registry"):
        d_env = audit_ioc_dag_file(base / str(manifest["plugin_registry"]), budgets=b)
        dag_summary = d_env["facets"]["ioc_seam_dag"]["data"]
        envelopes.append(d_env)

    mirror_summary: dict[str, Any] = {}
    if manifest.get("mirror_python") and manifest.get("mirror_manifest"):
        m_env = audit_mirror_files(base / str(manifest["mirror_python"]), base / str(manifest["mirror_manifest"]), budgets=b)
        mirror_summary = m_env["facets"]["ast_mirror"]["data"]
        envelopes.append(m_env)

    arch_violations = 0
    for rel in manifest.get("python_sources") or []:
        a_env = audit_python_arch_file(base / str(rel), budgets=b)
        arch_violations += a_env["facets"]["dataclass_audit"]["data"]["violation_count"]
        envelopes.append(a_env)

    shift_left_findings = 0
    for rel in manifest.get("shift_left_sources") or []:
        s_env = scan_shift_left_file(base / str(rel), budgets=b)
        shift_left_findings += s_env["facets"]["shift_left_gate"]["data"]["finding_count"]
        envelopes.append(s_env)

    driver_summary: dict[str, Any] = {}
    if manifest.get("kernel_driver_facet"):
        k_env = audit_kernel_driver_file(base / str(manifest["kernel_driver_facet"]), budgets=b)
        driver_summary = k_env["facets"]["kernel_driver_policy"]["data"]
        envelopes.append(k_env)

    bundle = pack_kpd_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "kpd_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "dag_summary": dag_summary,
        "mirror_summary": mirror_summary,
        "arch_violations": arch_violations,
        "shift_left_findings": shift_left_findings,
        "driver_summary": {k: v for k, v in driver_summary.items() if k != "warnings"},
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
