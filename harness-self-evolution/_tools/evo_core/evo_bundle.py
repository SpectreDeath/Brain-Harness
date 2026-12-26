"""Tamper-evident evo_core.bundle/2 packing & KG triple exports."""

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

EVO_BUNDLE_SCHEMA = "evo_core.bundle/2"


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("evob", core_body)


def pack_evo_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "evo-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(envelopes, schema=EVO_BUNDLE_SCHEMA, prefix="evob", case_id=case_id, notes=notes, error_cls=TargetFailure)


def inspect_evo_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(bundle, expected_schema=EVO_BUNDLE_SCHEMA, prefix="evob", verify=verify, operation="inspect_evo_bundle", error_cls=TargetFailure)

def export_knowledge_graph_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    root = str(bundle.get("bundle_id") or "evo:bundle")
    triples: list[dict[str, Any]] = []
    for env in bundle.get("envelopes") or []:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        comp = (facets.get("compass_r3") or {}).get("data") or {}
        if comp.get("selected_candidate"):
            triples.append({"subject": root, "predicate": "selects_mutation", "object": str(comp["selected_candidate"]), "provenance": ev_id, "inferred": True})
        refl = (facets.get("endogenous_reflection") or {}).get("data") or {}
        for p in refl.get("staged_proposals") or []:
            triples.append({"subject": root, "predicate": "stages_proposal", "object": p["proposal_id"], "provenance": ev_id, "inferred": True})
        lessons = (facets.get("grove_lessons") or {}).get("data") or {}
        for lesson in lessons.get("lessons") or []:
            lid = str(lesson["lesson_id"])
            triples.append({"subject": root, "predicate": "records_lesson", "object": lid, "provenance": ev_id, "inferred": False})
            triples.append({"subject": lid, "predicate": "targets_tool", "object": str(lesson["tool_name"]), "provenance": ev_id, "inferred": False})
        prop = (facets.get("grove_revision_proposal") or {}).get("data") or {}
        if prop.get("proposal_id"):
            pid = str(prop["proposal_id"])
            triples.append({"subject": root, "predicate": "proposes_tool_revision", "object": pid, "provenance": ev_id, "inferred": True})
            triples.append({"subject": pid, "predicate": "revises_tool", "object": str(prop["tool_name"]), "provenance": ev_id, "inferred": True})
            triples.append({"subject": pid, "predicate": "supersedes_revision", "object": str(prop["base_revision_id"]), "provenance": ev_id, "inferred": True})
            for lid in prop.get("lesson_ids") or []:
                triples.append({"subject": pid, "predicate": "derived_from_lesson", "object": str(lid), "provenance": ev_id, "inferred": True})
        gate = (facets.get("grove_ab_gate") or {}).get("data") or {}
        if gate.get("proposal_id"):
            pid = str(gate["proposal_id"])
            triples.append({"subject": pid, "predicate": "ab_gate_decision", "object": str(gate["decision"]), "provenance": ev_id, "inferred": True})
            if gate.get("ship"):
                triples.append({"subject": root, "predicate": "ships_revision", "object": str(gate["candidate_revision_id"]), "provenance": ev_id, "inferred": True})
            if gate.get("rollback") and gate.get("restored_revision_id"):
                triples.append({"subject": root, "predicate": "rolls_back_to_revision", "object": str(gate["restored_revision_id"]), "provenance": ev_id, "inferred": True})
        rb = (facets.get("grove_rollback") or {}).get("data") or {}
        if rb.get("rollback_applied"):
            triples.append({"subject": str(rb["rolled_back_from"]), "predicate": "rolled_back_to", "object": str(rb["restored_revision_id"]), "provenance": ev_id, "inferred": False})
        sg = (facets.get("grove_scorecard_gate") or {}).get("data") or {}
        if sg.get("proposal_id"):
            pid = str(sg["proposal_id"])
            # Preserve scorecard gate verdict and interval verbatim — never upgrade blocked/incomplete/unknown/below_threshold.
            triples.append({"subject": pid, "predicate": "scorecard_gate_decision", "object": str(sg["decision"]), "provenance": ev_id, "inferred": True})
            triples.append({"subject": pid, "predicate": "scorecard_status", "object": str(sg["scorecard_status"]), "provenance": ev_id, "inferred": False})
            triples.append({"subject": pid, "predicate": "scorecard_ship", "object": str(bool(sg.get("ship", False))).lower(), "provenance": ev_id, "inferred": True})
            triples.append({"subject": pid, "predicate": "scorecard_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
            si = sg.get("score_interval") or {}
            if si.get("ci_lower") is not None:
                triples.append({"subject": pid, "predicate": "scorecard_ci_lower", "object": str(si["ci_lower"]), "provenance": ev_id, "inferred": False})
            if si.get("ci_upper") is not None:
                triples.append({"subject": pid, "predicate": "scorecard_ci_upper", "object": str(si["ci_upper"]), "provenance": ev_id, "inferred": False})
    return {"schema": "evo_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=EVO_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_evo_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
