"""Deterministic fixture synthesizer for Onto #7 guardrail checker placement manifest.

Produces 6 honest generic-label cases (Case-A / Subject-1 style; zero subject names,
scores, or secrets) exercising complete door+ledger+inference placement with all 5
loop boundaries and inference identity-merge candidate, partial unchecked boundary,
unknown missing checker, unknown unverified no-violations claim, blocked valid-but-
domain-violating pre-action action call allowed, and blocked open-world absence /
ledger->door / rules-only violations.
"""

from __future__ import annotations

from typing import Any

from . import guardrail_checker_placement as gcp

T_1 = "2026-12-29T18:45:00Z"
T_2 = "2026-12-29T18:50:00Z"
AS_OF = "2026-12-29T19:00:00Z"


def _rebind_inventory(case: dict[str, Any]) -> None:
    aid = case["audit_id"]
    case["inventory"] = gcp.build_inventory_record(
        inventory_id="inv-1",
        audit_id=aid,
        recorded_at_utc=T_1,
        expected_constraint_ids=[x["constraint_id"] for x in case["constraints"]],
        expected_placement_ids=[x["placement_id"] for x in case["placements"]],
        expected_closed_check_ids=[x["closed_check_id"] for x in case["closed_checks"]],
        expected_checked_fact_ids=[x["fact_id"] for x in case["checked_facts"]],
        expected_missing_fact_ids=[x["missing_fact_id"] for x in case["missing_facts"]],
        expected_cardinality_ids=[x["cardinality_id"] for x in case["cardinalities"]],
        expected_merge_candidate_ids=[x["merge_candidate_id"] for x in case["merge_candidates"]],
        expected_boundary_ids=[x["boundary_id"] for x in case["boundaries"]],
        expected_violation_ids=[x["violation_id"] for x in case["violations"]],
        expected_unknown_ids=[x["unknown_id"] for x in case["unknowns"]],
        placement_map={p["constraint_id"]: p["placement_class"] for p in case["placements"]},
        world_mode_map={p["constraint_id"]: p["world_mode"] for p in case["placements"]},
    )


def _complete_case(audit_id: str, surface: str) -> dict[str, Any]:
    boundaries = [
        gcp.build_boundary_record(
            boundary_id=f"bnd-{lb.replace('_', '-')}",
            audit_id=audit_id,
            loop_boundary=lb,
            checker_id=f"chk-{lb.replace('_', '-')}",
            checker_status="declared_active",
            constraint_ids=["con-door-1"] if lb == "pre_tool" else [],
            recorded_at_utc=T_1,
        )
        for lb in gcp.LOOP_BOUNDARIES
    ]
    constraints = [
        gcp.build_constraint_record(
            constraint_id="con-door-1",
            audit_id=audit_id,
            constraint_kind="schema_shape",
            label="Tool schema shape",
            description="Tool payload conforms to declared schema shape.",
            target_boundary="pre_tool",
            declared_world_mode="closed",
            recorded_at_utc=T_1,
            domain_ref="cls-call",
            range_ref="cls-payload",
        ),
        gcp.build_constraint_record(
            constraint_id="con-ledger-1",
            audit_id=audit_id,
            constraint_kind="domain_state",
            label="Role domain state",
            description="Action satisfies declared domain state rule.",
            target_boundary="permission",
            declared_world_mode="closed",
            recorded_at_utc=T_1,
            domain_ref="cls-actor",
            range_ref="cls-resource",
        ),
        gcp.build_constraint_record(
            constraint_id="con-inf-1",
            audit_id=audit_id,
            constraint_kind="entailment",
            label="Derived entailment",
            description="Derived relation inferred from declared ontology records.",
            target_boundary="session",
            declared_world_mode="inference",
            recorded_at_utc=T_1,
        ),
    ]
    placements = [
        gcp.build_placement_record(
            placement_id="plc-1",
            audit_id=audit_id,
            constraint_id="con-door-1",
            placement_class="door",
            boundary_id="bnd-pre-tool",
            checker_id="chk-pre-tool",
            world_mode="closed",
            recorded_at_utc=T_2,
        ),
        gcp.build_placement_record(
            placement_id="plc-2",
            audit_id=audit_id,
            constraint_id="con-ledger-1",
            placement_class="ledger",
            boundary_id="bnd-permission",
            checker_id="chk-permission",
            world_mode="closed",
            recorded_at_utc=T_2,
        ),
        gcp.build_placement_record(
            placement_id="plc-3",
            audit_id=audit_id,
            constraint_id="con-inf-1",
            placement_class="inference",
            boundary_id="bnd-session",
            checker_id="chk-session",
            world_mode="inference",
            recorded_at_utc=T_2,
        ),
    ]
    closed_checks = [
        gcp.build_closed_check_record(
            closed_check_id="cck-1",
            audit_id=audit_id,
            constraint_id="con-door-1",
            world_mode="closed",
            expected_fact_denominator=1,
            checked_fact_ids=["cf-1"],
            missing_fact_ids=[],
            recorded_at_utc=T_2,
        ),
        gcp.build_closed_check_record(
            closed_check_id="cck-2",
            audit_id=audit_id,
            constraint_id="con-ledger-1",
            world_mode="closed",
            expected_fact_denominator=1,
            checked_fact_ids=["cf-2"],
            missing_fact_ids=[],
            recorded_at_utc=T_2,
        ),
    ]
    checked_facts = [
        gcp.build_checked_fact_record(
            fact_id="cf-1",
            audit_id=audit_id,
            constraint_id="con-door-1",
            closed_check_id="cck-1",
            fact_state="present",
            subject_ref="cls-call",
            object_ref="cls-payload",
            value_label="Case-A payload valid",
            recorded_by="Subject-1",
            recorded_at_utc=T_2,
        ),
        gcp.build_checked_fact_record(
            fact_id="cf-2",
            audit_id=audit_id,
            constraint_id="con-ledger-1",
            closed_check_id="cck-2",
            fact_state="present",
            subject_ref="cls-actor",
            object_ref="cls-resource",
            value_label="Case-A role bound",
            recorded_by="Subject-1",
            recorded_at_utc=T_2,
        ),
    ]
    merge_candidates = [
        gcp.build_merge_candidate_record(
            merge_candidate_id="mgc-1",
            audit_id=audit_id,
            constraint_id="con-inf-1",
            cardinality_id="crd-inf",
            entity_refs=["ent-a", "ent-b"],
            disposition="candidate_named",
            reason_text="Identity merge candidate recorded in inference mode.",
            recorded_at_utc=T_2,
            silent_merge=False,
        )
    ]
    cardinalities = [
        gcp.build_cardinality_record(
            cardinality_id="crd-1",
            audit_id=audit_id,
            constraint_id="con-ledger-1",
            cardinality_kind="functional",
            world_mode="closed",
            limit=1,
            observed_count=1,
            violated=False,
            subject_ref="cls-actor",
            object_refs=["cls-resource"],
            recorded_at_utc=T_2,
        ),
        gcp.build_cardinality_record(
            cardinality_id="crd-inf",
            audit_id=audit_id,
            constraint_id="con-inf-1",
            cardinality_kind="functional",
            world_mode="inference",
            limit=1,
            observed_count=2,
            violated=False,
            merge_candidate_id="mgc-1",
            subject_ref="ent-a",
            object_refs=["ent-x", "ent-y"],
            recorded_at_utc=T_2,
        ),
    ]
    action_calls = [
        gcp.build_action_call_record(
            action_id="act-1",
            audit_id=audit_id,
            boundary_id="bnd-pre-tool",
            tool_name="tool-read",
            shape_valid=True,
            breaks_domain_rule=False,
            violated_constraint_id=None,
            subject_ref="cls-call",
            object_ref="cls-payload",
            declared_decision="allowed",
            recorded_at_utc=T_2,
        )
    ]
    case: dict[str, Any] = {
        "audit_id": audit_id,
        "surface": surface,
        "ontology_record_kind": "ontology_data",
        "rule_ids": ["rule-1"],
        "constraints": constraints,
        "placements": placements,
        "closed_checks": closed_checks,
        "checked_facts": checked_facts,
        "missing_facts": [],
        "cardinalities": cardinalities,
        "merge_candidates": merge_candidates,
        "boundaries": boundaries,
        "violations": [],
        "unknowns": [],
        "action_calls": action_calls,
    }
    _rebind_inventory(case)
    return case


def make_guardrail_checker_placement_manifest() -> dict[str, Any]:
    """Build deterministic 6-case offline Onto #7 manifest."""
    case_a = _complete_case("gcp-a-complete", "portal_hub")

    case_b = _complete_case("gcp-b-partial-unchecked-boundary", "model_gateway")
    case_b["boundaries"] = [x for x in case_b["boundaries"] if x["loop_boundary"] != "post_tool"]
    _rebind_inventory(case_b)

    case_c = _complete_case("gcp-c-unknown-missing-checker", "model_gateway")
    case_c["boundaries"][2] = gcp.build_boundary_record(
        boundary_id="bnd-post-tool",
        audit_id=case_c["audit_id"],
        loop_boundary="post_tool",
        checker_id=None,
        checker_status="absent",
        constraint_ids=[],
        recorded_at_utc=T_1,
        polarity_text="Post-tool boundary checker missing from runtime.",
    )
    _rebind_inventory(case_c)

    case_d = _complete_case("gcp-d-unknown-no-violations", "policy_compile")
    case_d["inventory"] = None
    case_d["no_violations_claimed"] = True

    case_e = _complete_case("gcp-e-blocked-action-domain-violation", "policy_compile")
    case_e["action_calls"] = [
        gcp.build_action_call_record(
            action_id="act-dom-bad",
            audit_id=case_e["audit_id"],
            boundary_id="bnd-pre-tool",
            tool_name="tool-write",
            shape_valid=True,
            breaks_domain_rule=True,
            violated_constraint_id="con-ledger-1",
            subject_ref="cls-actor",
            object_ref="cls-resource",
            declared_decision="allowed",
            recorded_at_utc=T_2,
        )
    ]
    _rebind_inventory(case_e)

    case_f = _complete_case("gcp-f-blocked-open-world-ledger-door-rules-only", "policy_compile")
    case_f["ontology_record_kind"] = "rules_only"
    case_f["placements"][1]["placement_class"] = "door"
    case_f["placements"][1]["placement_seal"] = gcp.compute_placement_seal(case_f["placements"][1])
    case_f["missing_facts"] = [
        gcp.build_missing_fact_record(
            missing_fact_id="mf-ow",
            audit_id=case_f["audit_id"],
            constraint_id="con-inf-1",
            closed_check_id=None,
            world_mode="open_world",
            treated_as_violation=True,
            reason_text="Missing fact treated as violation in open-world mode.",
            recorded_at_utc=T_2,
        )
    ]
    _rebind_inventory(case_f)

    return {
        "schema": "portal_core.gcp_manifest/1",
        "case_id": "Case-GuardrailCheckerPlacement-1",
        "as_of_utc": AS_OF,
        "node_id": "repo-a1",
        "notes": "Offline generic-label fixture for Onto #7 guardrail checker placement (door vs ledger, open-world vs closed validation).",
        "cases": [case_a, case_b, case_c, case_d, case_e, case_f],
    }
