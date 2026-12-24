"""Tamper-evident mem_core.bundle/2 packing & KG triple exports."""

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

MEM_BUNDLE_SCHEMA = "mem_core.bundle/2"


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("memb", core_body)


def pack_mem_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "mem-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(envelopes, schema=MEM_BUNDLE_SCHEMA, prefix="memb", case_id=case_id, notes=notes, error_cls=TargetFailure)


def inspect_mem_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(bundle, expected_schema=MEM_BUNDLE_SCHEMA, prefix="memb", verify=verify, operation="inspect_mem_bundle", error_cls=TargetFailure)

def export_knowledge_graph_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    root = str(bundle.get("bundle_id") or "mem:bundle")
    triples: list[dict[str, Any]] = []
    for env in bundle.get("envelopes") or []:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        ded = (facets.get("minhash_dedup") or {}).get("data") or {}
        for dup in ded.get("duplicates") or []:
            triples.append({"subject": f"ent:{dup['duplicate']}", "predicate": "dedup_merged_into", "object": f"ent:{dup['canonical']}", "provenance": ev_id, "inferred": True})
            cname = str(dup.get("canonical_name") or "").strip()
            if cname:
                triples.append({"subject": root, "predicate": "dedup_canonical_entity", "object": f"ent:{cname}", "provenance": ev_id, "inferred": False})
                triples.append({"subject": f"ent:{dup['duplicate']}", "predicate": "resolves_to_name", "object": f"ent:{cname}", "provenance": ev_id, "inferred": True})
        ret = (facets.get("ebbinghaus_retention") or {}).get("data") or {}
        for it in (ret.get("items") or [])[:50]:
            triples.append({"subject": f"mem:{it['memory_id']}", "predicate": "has_epistemic_state", "object": it["next_state"], "provenance": ev_id, "inferred": False})
        prop = (facets.get("memory_promotion_proposal") or {}).get("data") or {}
        if prop.get("schema") == "mem_core.memory_promotion_proposal/1":
            pnode = f"promo:{prop['proposal_id']}"
            triples.append({"subject": root, "predicate": "mem_promo_proposal", "object": pnode, "provenance": ev_id, "inferred": False})
            triples.append({"subject": pnode, "predicate": "mem_promo_target_kind", "object": str(prop["target_kind"]), "provenance": ev_id, "inferred": False})
            triples.append({"subject": pnode, "predicate": "mem_promo_status", "object": str(prop["status"]), "provenance": ev_id, "inferred": False})
            triples.append({"subject": pnode, "predicate": "mem_promo_provenance_ref", "object": str((prop.get("provenance") or {}).get("source_ref") or ""), "provenance": ev_id, "inferred": False})
            triples.append({"subject": pnode, "predicate": "mem_promo_executable", "object": str(bool(prop.get("executable"))).lower(), "provenance": ev_id, "inferred": False})
        gate = (facets.get("memory_promotion_gate") or {}).get("data") or {}
        if gate.get("schema") == "mem_core.memory_promotion_gate/1":
            pnode = f"promo:{gate['proposal_id']}"
            triples.append({"subject": root, "predicate": "mem_promo_gate", "object": pnode, "provenance": ev_id, "inferred": False})
            triples.append({"subject": pnode, "predicate": "mem_promo_gate_decision", "object": str(gate["decision"]), "provenance": ev_id, "inferred": False})
            triples.append({"subject": pnode, "predicate": "mem_promo_promoted", "object": str(bool(gate["promoted"])).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": pnode, "predicate": "mem_promo_rollback", "object": str(bool(gate["rollback"])).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": pnode, "predicate": "mem_promo_mean_delta", "object": str(gate["mean_delta"]), "provenance": ev_id, "inferred": False})
            if gate.get("ci_lower") is not None:
                triples.append({"subject": pnode, "predicate": "mem_promo_ci_lower", "object": str(gate["ci_lower"]), "provenance": ev_id, "inferred": False})
            if gate.get("ci_upper") is not None:
                triples.append({"subject": pnode, "predicate": "mem_promo_ci_upper", "object": str(gate["ci_upper"]), "provenance": ev_id, "inferred": False})
            triples.append({"subject": pnode, "predicate": "mem_promo_next_state", "object": str(gate["next_state"]), "provenance": ev_id, "inferred": False})
        pstate = (facets.get("memory_promotion_state") or {}).get("data") or {}
        if pstate.get("schema") == "mem_core.memory_promotion_state/1":
            pnode = f"promo:{pstate['proposal_id']}"
            triples.append({"subject": pnode, "predicate": "mem_promo_final_state", "object": str(pstate["state"]), "provenance": ev_id, "inferred": False})
            triples.append({"subject": pnode, "predicate": "mem_promo_demotion_reason", "object": str(pstate["demotion_reason"]), "provenance": ev_id, "inferred": False})
            triples.append({"subject": pnode, "predicate": "mem_promo_restored_revision", "object": str(pstate["restored_revision_id"]), "provenance": ev_id, "inferred": False})
    return {"schema": "mem_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=MEM_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_mem_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
