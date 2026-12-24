"""Tamper-evident gov_core.bundle/2 packing & KG triple exports."""

from __future__ import annotations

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

GOV_BUNDLE_SCHEMA = "gov_core.bundle/2"


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("govb", core_body)


def pack_gov_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "gov-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(envelopes, schema=GOV_BUNDLE_SCHEMA, prefix="govb", case_id=case_id, notes=notes, error_cls=TargetFailure)


def inspect_gov_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(bundle, expected_schema=GOV_BUNDLE_SCHEMA, prefix="govb", verify=verify, operation="inspect_gov_bundle", error_cls=TargetFailure)


def export_knowledge_graph_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    root = str(bundle.get("bundle_id") or "gov:bundle")
    triples: list[dict[str, Any]] = []
    for env in bundle.get("envelopes") or []:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        rev = (facets.get("antagonistic_review") or {}).get("data") or {}
        if rev.get("verdict"):
            triples.append({"subject": root, "predicate": "has_review_verdict", "object": str(rev["verdict"]), "provenance": ev_id, "inferred": False})
        sbx = (facets.get("permission_sandbox") or {}).get("data") or {}
        for d in (sbx.get("decisions") or [])[:50]:
            if not d["allowed"]:
                triples.append({"subject": f"tool:{d['tool']}", "predicate": "denied_by_sandbox", "object": ",".join(d["reasons"]), "provenance": ev_id, "inferred": False})
        pb = (facets.get("patchbay_session_graph") or {}).get("data") or {}
        if pb:
            sid = str(pb.get("session_id") or root)
            sess_subj = f"session:{sid}"
            triples.append({"subject": root, "predicate": "has_patchbay_session", "object": sess_subj, "provenance": ev_id, "inferred": False})
            graph = pb.get("graph") or {}
            counts = graph.get("node_counts") or {}
            ecounts = graph.get("edge_counts") or {}
            triples.append({"subject": sess_subj, "predicate": "has_patchbay_node_count", "object": str(sum(counts.values())), "provenance": ev_id, "inferred": False})
            triples.append({"subject": sess_subj, "predicate": "has_patchbay_edge_count", "object": str(sum(ecounts.values())), "provenance": ev_id, "inferred": False})
            for node in (graph.get("nodes") or [])[:200]:
                nid = f"node:{node['id']}"
                triples.append({"subject": nid, "predicate": "has_node_type", "object": str(node["type"]), "provenance": ev_id, "inferred": False})
                if node.get("receipt_id"):
                    triples.append({"subject": nid, "predicate": "has_receipt_ref", "object": str(node["receipt_id"]), "provenance": ev_id, "inferred": False})
            for edge in (graph.get("edges") or [])[:400]:
                triples.append({"subject": f"node:{edge['source']}", "predicate": str(edge["type"]).replace("-", "_"), "object": f"node:{edge['target']}", "provenance": ev_id, "inferred": False})
            rep = pb.get("repeated_work") or {}
            for grp in (rep.get("groups") or [])[:100]:
                wk = str(grp["work_key"])
                triples.append({"subject": sess_subj, "predicate": "has_repeated_work_group", "object": f"work:{wk[:16]}", "provenance": ev_id, "inferred": False})
                for nid in grp.get("node_ids") or []:
                    triples.append({"subject": f"node:{nid}", "predicate": "repeats_work_key", "object": f"work:{wk[:16]}", "provenance": ev_id, "inferred": False})
        bl = (facets.get("budget_ledger") or {}).get("data") or {}
        if bl:
            lid = str(bl.get("ledger_id") or root)
            ledger_subj = f"budget_ledger:{lid}"
            triples.append({"subject": root, "predicate": "has_budget_ledger", "object": ledger_subj, "provenance": ev_id, "inferred": False})
            triples.append({"subject": ledger_subj, "predicate": "has_ledger_status", "object": str(bl.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
            triples.append({"subject": ledger_subj, "predicate": "has_spend_complete", "object": str(bool(bl.get("spend_complete", False))).lower(), "provenance": ev_id, "inferred": False})
            for bal in (bl.get("balances") or [])[:200]:
                bsubj = f"budget:{bal['scope_type']}:{bal['scope_id']}"
                triples.append({"subject": ledger_subj, "predicate": "has_budget_scope", "object": bsubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": bsubj, "predicate": "has_coverage_status", "object": str(bal.get("coverage_status") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": bsubj, "predicate": "has_balance_known", "object": str(bool(bal.get("balance_known", False))).lower(), "provenance": ev_id, "inferred": False})
                for dim_name, dim_val in (bal.get("dimensions") or {}).items():
                    triples.append({"subject": bsubj, "predicate": f"has_{dim_name}_limit", "object": str(dim_val["limit"]), "provenance": ev_id, "inferred": False})
                    if dim_val.get("known_spend") is not None:
                        triples.append({"subject": bsubj, "predicate": f"has_{dim_name}_known_spend", "object": str(dim_val["known_spend"]), "provenance": ev_id, "inferred": False})
            for dbt in (bl.get("debits") or [])[:400]:
                dsubj = f"debit:{dbt['debit_id']}"
                bsubj = f"budget:{dbt['scope_type']}:{dbt['scope_id']}"
                triples.append({"subject": bsubj, "predicate": "has_debit", "object": dsubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": dsubj, "predicate": "debit_bound_to_receipt", "object": str(dbt["receipt_id"]), "provenance": ev_id, "inferred": False})
                triples.append({"subject": dsubj, "predicate": "has_binding_verified", "object": str(bool(dbt.get("binding_verified", False))).lower(), "provenance": ev_id, "inferred": False})
    return {"schema": "gov_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=GOV_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_gov_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
