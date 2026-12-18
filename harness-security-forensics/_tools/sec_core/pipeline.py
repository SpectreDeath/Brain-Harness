"""End-to-end security forensics pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .ast_taint import scan_python_file
from .commit_triage import triage_diff_file
from .finding_bundle import export_knowledge_graph_triples, export_sarif_merged, pack_sec_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .net_fault_audit import diagnose_net_snapshot_file
from .redteam_audit import evaluate_redteam_file
from .sarif_ingest import ingest_sarif_file


def run_sec_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_sec_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_sec_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []

    sarif_cnt = 0
    for rel in manifest.get("sarif_sources") or []:
        s_env = ingest_sarif_file(base / str(rel), budgets=b)
        sarif_cnt += s_env["facets"]["sarif_findings"]["data"]["finding_count"]
        envelopes.append(s_env)

    ast_cnt = 0
    for rel in manifest.get("python_sources") or []:
        a_env = scan_python_file(base / str(rel), budgets=b)
        ast_cnt += a_env["facets"]["ast_taint_findings"]["data"]["finding_count"]
        envelopes.append(a_env)

    diff_cnt = 0
    for rel in manifest.get("diff_sources") or []:
        d_env = triage_diff_file(base / str(rel), budgets=b)
        diff_cnt += d_env["facets"]["commit_triage"]["data"]["finding_count"]
        envelopes.append(d_env)

    net_summary: dict[str, Any] = {}
    if manifest.get("network_snapshot"):
        n_env = diagnose_net_snapshot_file(base / str(manifest["network_snapshot"]), budgets=b)
        net_summary = n_env["facets"]["network_fault_audit"]["data"]
        envelopes.append(n_env)

    redteam_summary: dict[str, Any] = {}
    if manifest.get("redteam_suite"):
        r_env = evaluate_redteam_file(base / str(manifest["redteam_suite"]), budgets=b)
        redteam_summary = {k: v for k, v in r_env["facets"]["redteam_containment"]["data"].items() if k != "results"}
        envelopes.append(r_env)

    bundle = pack_sec_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    merged_sarif = export_sarif_merged(bundle)
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "sec_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "total_findings": sarif_cnt + ast_cnt + diff_cnt,
        "breakdown": {"sarif": sarif_cnt, "ast_taint": ast_cnt, "commit_diff": diff_cnt},
        "network_summary": {k: v for k, v in net_summary.items() if k != "tcp_flags_decoded"},
        "redteam_summary": redteam_summary,
        "kg_triples_count": kg_triples["triple_count"],
        "merged_sarif": merged_sarif,
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
