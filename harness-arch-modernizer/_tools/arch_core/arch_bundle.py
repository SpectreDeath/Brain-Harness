"""Tamper-evident arch_core.bundle/2 packing, Mermaid dependency graph & KG triple exports."""

from __future__ import annotations

import html
from pathlib import Path
import sys
from typing import Any
from .io_guard import TargetFailure

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "contracts.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.contracts import (  # noqa: E402
    DEFAULT_AGENT_RESULT_BUDGET_BYTES,
    bundle_checksum,
    deliver_budgeted_result as _deliver_budgeted_contract,
    inspect_standard_bundle,
    pack_standard_bundle,
    verify_envelope_integrity as _verify_envelope_contract,
)

ARCH_BUNDLE_SCHEMA = "arch_core.bundle/2"


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("archb", core_body)


def pack_arch_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "arch-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(envelopes, schema=ARCH_BUNDLE_SCHEMA, prefix="archb", case_id=case_id, notes=notes, error_cls=TargetFailure)


def inspect_arch_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(bundle, expected_schema=ARCH_BUNDLE_SCHEMA, prefix="archb", verify=verify, operation="inspect_arch_bundle", error_cls=TargetFailure)

def export_mermaid_dag(causal_dag_env: dict[str, Any]) -> str:
    edges = ((causal_dag_env.get("facets") or {}).get("causal_dag") or {}).get("data", {}).get("edges") or []
    lines = ["flowchart LR"]
    ids: dict[str, str] = {}

    def _nid(name: str) -> str:
        if name not in ids:
            ids[name] = f"M{len(ids) + 1}"
        return ids[name]

    for e in edges[:60]:
        s, d = str(e["from"]), str(e["to"])
        lines.append(f'  {_nid(s)}["{html.escape(s)}"] --> {_nid(d)}["{html.escape(d)}"]')
    return "\n".join(lines) + "\n"


def export_knowledge_graph_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    envs = bundle.get("envelopes") or []
    root = str(bundle.get("bundle_id") or "arch:bundle")
    triples: list[dict[str, Any]] = []
    for env in envs:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        dag = (facets.get("causal_dag") or {}).get("data") or {}
        for e in (dag.get("edges") or [])[:100]:
            triples.append({"subject": f"mod:{e['from']}", "predicate": "imports_module", "object": f"mod:{e['to']}", "provenance": ev_id, "inferred": False})
        hot = (facets.get("monolith_hotspots") or {}).get("data") or {}
        for h in (hot.get("hotspots") or [])[:50]:
            triples.append({"subject": f"file:{h['path']}", "predicate": "exceeds_monolith_threshold", "object": str(h["lines"]), "provenance": ev_id, "inferred": False})
        cg_facet = facets.get("spannercg") or {}
        cg = cg_facet.get("data") or {}
        if cg.get("schema") == "arch_core.spannercg/1":
            tree_sha = str(cg.get("tree_sha256") or "")
            cg_node = f"spannercg:{tree_sha[:16]}" if tree_sha else f"spannercg:{cg.get('root_label', 'unknown')}"
            cov_status = str(((cg_facet.get("coverage") or {}).get("status")) or "partial")
            cdc = cg.get("cdc") or {}
            triples.append({"subject": root, "predicate": "spannercg_index", "object": cg_node, "provenance": ev_id, "inferred": False})
            triples.append({"subject": cg_node, "predicate": "spannercg_coverage_status", "object": cov_status, "provenance": ev_id, "inferred": False})
            triples.append({"subject": cg_node, "predicate": "spannercg_absence_claimable", "object": str(bool(cg.get("absence_claimable"))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": cg_node, "predicate": "spannercg_execution_performed", "object": str(bool(cg.get("execution_performed"))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": cg_node, "predicate": "spannercg_parsed_files", "object": str(int(cg.get("parsed_file_count", 0))), "provenance": ev_id, "inferred": False})
            triples.append({"subject": cg_node, "predicate": "spannercg_unparsed_files", "object": str(int(cg.get("unparsed_file_count", 0))), "provenance": ev_id, "inferred": False})
            triples.append({"subject": cg_node, "predicate": "spannercg_cdc_reused", "object": str(int(cdc.get("reused_count", 0))), "provenance": ev_id, "inferred": False})
            triples.append({"subject": cg_node, "predicate": "spannercg_cdc_reparsed", "object": str(int(cdc.get("reparsed_count", 0))), "provenance": ev_id, "inferred": False})
            for sym in (cg.get("symbols") or [])[:200]:
                triples.append({"subject": f"mod:{sym['module']}", "predicate": "spannercg_defines_symbol", "object": f"sym:{sym['qname']}", "provenance": ev_id, "inferred": False})
            for imp in (cg.get("imports") or [])[:200]:
                triples.append({"subject": f"mod:{imp['from_module']}", "predicate": "spannercg_imports", "object": f"mod:{imp['to_target']}", "provenance": ev_id, "inferred": False})
            for call in (cg.get("calls") or [])[:200]:
                triples.append({"subject": f"sym:{call['caller']}", "predicate": "spannercg_calls", "object": f"sym:{call['callee']}", "provenance": ev_id, "inferred": False})
            for up in (cg.get("unparsed_files") or [])[:100]:
                triples.append({"subject": f"file:{up['path']}", "predicate": "spannercg_unparsed_reason", "object": str(up.get("reason") or "unknown"), "provenance": ev_id, "inferred": False})
    return {"schema": "arch_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=ARCH_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_arch_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
