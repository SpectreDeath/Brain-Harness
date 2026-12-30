"""Unit and adversarial negative-test suite for Onto #7 guardrail checker placement."""

from __future__ import annotations

import copy
import math
import pytest

from _compose import guardrail_checker_placement as gcp

T_1 = "2026-12-29T12:00:00Z"
T_2 = "2026-12-29T12:05:00Z"
AS_OF = "2026-12-29T12:30:00Z"


def _rebind_inventory(
    b: dict,
    *,
    expected_fact_denominator: int | None = None,
    placement_map: dict[str, str] | None = None,
    world_mode_map: dict[str, str] | None = None,
    expected_actors: list[str] | None = None,
    inventory_label: str | None = None,
) -> None:
    aid = b["audit_id"]
    b["inventory"] = gcp.build_inventory_record(
        inventory_id="inv-1",
        audit_id=aid,
        recorded_at_utc=T_1,
        expected_constraint_ids=[x["constraint_id"] for x in b["constraints"]],
        expected_placement_ids=[x["placement_id"] for x in b["placements"]],
        expected_closed_check_ids=[x["closed_check_id"] for x in b["closed_checks"]],
        expected_checked_fact_ids=[x["fact_id"] for x in b["checked_facts"]],
        expected_missing_fact_ids=[x["missing_fact_id"] for x in b["missing_facts"]],
        expected_cardinality_ids=[x["cardinality_id"] for x in b["cardinalities"]],
        expected_merge_candidate_ids=[x["merge_candidate_id"] for x in b["merge_candidates"]],
        expected_boundary_ids=[x["boundary_id"] for x in b["boundaries"]],
        expected_violation_ids=[x["violation_id"] for x in b["violations"]],
        expected_unknown_ids=[x["unknown_id"] for x in b["unknowns"]],
        expected_fact_denominator=expected_fact_denominator,
        placement_map=placement_map if placement_map is not None else {p["constraint_id"]: p["placement_class"] for p in b["placements"]},
        world_mode_map=world_mode_map if world_mode_map is not None else {p["constraint_id"]: p["world_mode"] for p in b["placements"]},
        expected_actors=expected_actors,
        inventory_label=inventory_label,
    )


def _complete_bundle(audit_id: str = "gcp-case-a") -> dict:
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
        ),
    ]
    b = {
        "audit_id": audit_id,
        "ontology_record_kind": "ontology_data",
        "rule_ids": ["rule-1"],
        "constraints": constraints,
        "placements": placements,
        "closed_checks": closed_checks,
        "checked_facts": checked_facts,
        "missing_facts": [],
        "cardinalities": cardinalities,
        "merge_candidates": [],
        "boundaries": boundaries,
        "violations": [],
        "unknowns": [],
        "action_calls": action_calls,
        "as_of_utc": AS_OF,
    }
    _rebind_inventory(b)
    return b


def test_benign_complete_shuffle_floor_partial_missing_checker_and_blocked_action() -> None:
    b = _complete_bundle()
    rep = gcp.evaluate_guardrail_checker_placement(**b, declared_label="Case-A")
    assert rep["verdict"] == "gcp_complete_verified"
    assert rep["absence_claimable"] is False
    assert rep["placement_counts"] == {"door": 1, "inference": 1, "ledger": 1}
    assert rep["coverage_denominator"]["active_loop_boundaries"] == 5
    assert rep["declared_label"] == "Case-A"

    # Shuffled order produces identical report & seal.
    b_shuf = copy.deepcopy(b)
    b_shuf["constraints"].reverse()
    b_shuf["placements"].reverse()
    b_shuf["boundaries"].reverse()
    b_shuf["checked_facts"].reverse()
    rep_shuf = gcp.evaluate_guardrail_checker_placement(**b_shuf, declared_label="Case-A")
    assert rep_shuf == rep

    # Boundary values at floors accepted.
    pol_floor = {
        "schema": gcp.POLICY_SCHEMA,
        "min_constraints": 1,
        "min_closed_denominator": 1,
        "min_boundaries_checked": 5,
        "max_age_seconds": 60,
    }
    b_fl = _complete_bundle()
    b_fl["as_of_utc"] = T_2
    pol_floor["max_age_seconds"] = 300
    rep_fl = gcp.evaluate_guardrail_checker_placement(**b_fl, policy=pol_floor)
    assert rep_fl["verdict"] == "gcp_complete_verified"

    # Partial unchecked boundary.
    b_part = _complete_bundle("gcp-partial")
    b_part["boundaries"] = [x for x in b_part["boundaries"] if x["loop_boundary"] != "post_tool"]
    _rebind_inventory(b_part)
    rep_part = gcp.evaluate_guardrail_checker_placement(**b_part)
    assert rep_part["verdict"] == "gcp_partial_unchecked_boundary"
    assert rep_part["boundary_coverage"]["post_tool"] == "unknown"

    # Unknown missing checker.
    b_mc = _complete_bundle("gcp-missing-chk")
    b_mc["boundaries"][2] = gcp.build_boundary_record(
        boundary_id="bnd-post-tool",
        audit_id="gcp-missing-chk",
        loop_boundary="post_tool",
        checker_id=None,
        checker_status="absent",
        constraint_ids=[],
        recorded_at_utc=T_1,
        polarity_text="Post-tool boundary checker missing from runtime.",
    )
    _rebind_inventory(b_mc)
    rep_mc = gcp.evaluate_guardrail_checker_placement(**b_mc)
    assert rep_mc["verdict"] == "unknown_missing_checker"
    assert rep_mc["verdict"] != "gcp_complete_verified"

    # Valid tool call breaking domain rule blocked pre-action with named constraint.
    b_ba = _complete_bundle("gcp-blocked-act")
    b_ba["action_calls"] = [
        gcp.build_action_call_record(
            action_id="act-bad",
            audit_id="gcp-blocked-act",
            boundary_id="bnd-pre-tool",
            tool_name="tool-write",
            shape_valid=True,
            breaks_domain_rule=True,
            violated_constraint_id="con-ledger-1",
            subject_ref="cls-actor",
            object_ref="cls-resource",
            declared_decision="blocked",
            recorded_at_utc=T_2,
            polarity_text="Action call checked for named domain constraint.",
        )
    ]
    _rebind_inventory(b_ba)
    rep_ba = gcp.evaluate_guardrail_checker_placement(**b_ba)
    assert rep_ba["verdict"] == "gcp_partial_unchecked_boundary"
    assert rep_ba["blocked_action_ids"] == ["act-bad"]
    assert rep_ba["action_audits"][0]["derived_decision"] == "blocked"
    assert rep_ba["action_audits"][0]["violated_constraint_id"] == "con-ledger-1"


def test_open_world_trap_cardinality_inference_and_pre_action_guards() -> None:
    # Open-world missing fact treated as violation -> refused.
    b_ow = _complete_bundle("gcp-ow")
    b_ow["missing_facts"] = [
        gcp.build_missing_fact_record(
            missing_fact_id="mf-1",
            audit_id="gcp-ow",
            constraint_id="con-inf-1",
            closed_check_id=None,
            world_mode="open_world",
            treated_as_violation=True,
            reason_text="Missing fact treated as violation without closed check.",
            recorded_at_utc=T_2,
        )
    ]
    _rebind_inventory(b_ow)
    r_ow = gcp.evaluate_guardrail_checker_placement(**b_ow)
    assert r_ow["verdict"] == "blocked_gcp_violation"
    assert "open_world_absence_as_violation_refused" in r_ow["refusals"]

    # Closed-mode missing fact with reconciled denominator allowed as violation record (not open-world refusal).
    b_cmf = _complete_bundle("gcp-cmf")
    b_cmf["missing_facts"] = [
        gcp.build_missing_fact_record(
            missing_fact_id="mf-c1",
            audit_id="gcp-cmf",
            constraint_id="con-ledger-1",
            closed_check_id="cck-2",
            world_mode="closed",
            treated_as_violation=True,
            reason_text="Missing fact recorded under closed check denominator.",
            recorded_at_utc=T_2,
        )
    ]
    b_cmf["closed_checks"][1] = gcp.build_closed_check_record(
        closed_check_id="cck-2",
        audit_id="gcp-cmf",
        constraint_id="con-ledger-1",
        world_mode="closed",
        expected_fact_denominator=2,
        checked_fact_ids=["cf-2"],
        missing_fact_ids=["mf-c1"],
        recorded_at_utc=T_2,
    )
    _rebind_inventory(b_cmf)
    r_cmf = gcp.evaluate_guardrail_checker_placement(**b_cmf)
    assert "open_world_absence_as_violation_refused" not in r_cmf["refusals"]
    assert r_cmf["closed_missing_violation_ids"] == ["mf-c1"]
    assert r_cmf["verdict"] == "gcp_partial_unchecked_boundary"

    # Functional violation in closed mode suppressed -> refused.
    b_cs = _complete_bundle("gcp-crd-sup")
    b_cs["cardinalities"][0] = gcp.build_cardinality_record(
        cardinality_id="crd-1",
        audit_id="gcp-crd-sup",
        constraint_id="con-ledger-1",
        cardinality_kind="functional",
        world_mode="closed",
        limit=1,
        observed_count=2,
        violated=False,
        subject_ref="cls-actor",
        object_refs=["cls-res-a", "cls-res-b"],
        recorded_at_utc=T_2,
    )
    _rebind_inventory(b_cs)
    r_cs = gcp.evaluate_guardrail_checker_placement(**b_cs)
    assert "closed_cardinality_violation_suppressed_refused" in r_cs["refusals"]

    # Functional violation in inference mode -> identity merge candidate (never silent merge, never validation error).
    b_inf = _complete_bundle("gcp-crd-inf")
    b_inf["merge_candidates"] = [
        gcp.build_merge_candidate_record(
            merge_candidate_id="mgc-1",
            audit_id="gcp-crd-inf",
            constraint_id="con-inf-1",
            cardinality_id="crd-inf",
            entity_refs=["ent-a", "ent-b"],
            disposition="candidate_named",
            reason_text="Identity merge candidate recorded in inference mode.",
            recorded_at_utc=T_2,
            silent_merge=False,
        )
    ]
    b_inf["cardinalities"].append(
        gcp.build_cardinality_record(
            cardinality_id="crd-inf",
            audit_id="gcp-crd-inf",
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
        )
    )
    _rebind_inventory(b_inf)
    r_inf = gcp.evaluate_guardrail_checker_placement(**b_inf)
    assert r_inf["verdict"] == "gcp_complete_verified"
    assert r_inf["merge_candidate_ids"] == ["mgc-1"]

    # Silent merge refused.
    b_sm = copy.deepcopy(b_inf)
    b_sm["merge_candidates"][0]["silent_merge"] = True
    b_sm["merge_candidates"][0]["merge_candidate_seal"] = gcp.compute_merge_candidate_seal(b_sm["merge_candidates"][0])
    assert "silent_merge_refused" in gcp.evaluate_guardrail_checker_placement(**b_sm)["refusals"]

    # Inference violation refused.
    b_iv = _complete_bundle("gcp-inf-vio")
    b_iv["violations"] = [
        gcp.build_violation_record(
            violation_id="vio-inf",
            audit_id="gcp-inf-vio",
            constraint_id="con-inf-1",
            boundary_id="bnd-session",
            violation_kind="ledger_domain_violation",
            placement_class="inference",
            named_constraint="con-inf-1",
            reason_text="Inference treated as validation error.",
            recorded_at_utc=T_2,
        )
    ]
    _rebind_inventory(b_iv)
    assert "inference_as_validation_error_refused" in gcp.evaluate_guardrail_checker_placement(**b_iv)["refusals"]

    # Domain-violating action marked allowed -> refused.
    b_da = _complete_bundle("gcp-dom-allow")
    b_da["action_calls"] = [
        gcp.build_action_call_record(
            action_id="act-allow-bad",
            audit_id="gcp-dom-allow",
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
    _rebind_inventory(b_da)
    assert "domain_violating_action_allowed_refused" in gcp.evaluate_guardrail_checker_placement(**b_da)["refusals"]

    # Action allowed on absent checker boundary -> refused.
    b_mc_a = _complete_bundle("gcp-mc-allow")
    b_mc_a["boundaries"][1]["checker_status"] = "absent"
    b_mc_a["boundaries"][1]["boundary_seal"] = gcp.compute_boundary_seal(b_mc_a["boundaries"][1])
    _rebind_inventory(b_mc_a)
    assert "missing_checker_allowed_refused" in gcp.evaluate_guardrail_checker_placement(**b_mc_a)["refusals"]


def test_negative_matrix_missing_coercion_policy_labels_denominator_and_weakening() -> None:
    # Missing / empty / null at every level.
    r_empty = gcp.evaluate_guardrail_checker_placement()
    assert r_empty["verdict"] != "gcp_complete_verified"
    assert r_empty["absence_claimable"] is False

    r_nv = gcp.evaluate_guardrail_checker_placement(no_violations_claimed=True)
    assert r_nv["verdict"] == "unknown_unverified_no_violations"

    # Rules-only ontology malformed.
    b_ro = _complete_bundle()
    b_ro["ontology_record_kind"] = "rules_only"
    r_ro = gcp.evaluate_guardrail_checker_placement(**b_ro)
    assert r_ro["verdict"] == "blocked_gcp_violation"
    assert "rules_only_ontology_malformed_refused" in r_ro["refusals"]

    # Type coercion & bounds.
    with pytest.raises(gcp.GuardrailCheckerPlacementFailure):
        gcp.evaluate_guardrail_checker_placement(**_complete_bundle(), no_violations_claimed="false")  # type: ignore[arg-type]
    for bad_pol in (
        {"unknown_key": True},
        {"allow_open_world_absence_as_violation": True},
        {"allow_silent_merge": True},
        {"allow_ledger_as_door": True},
        {"require_exact_once_placement": False},
        {"min_constraints": True},
        {"min_constraints": 0},
        {"min_constraints": -1},
        {"min_constraints": 10**400},
        {"max_constraints": math.nan},
        {"max_age_seconds": math.inf},
        {"max_age_seconds": "60"},
    ):
        with pytest.raises(gcp.GuardrailCheckerPlacementFailure):
            gcp.evaluate_guardrail_checker_placement(**_complete_bundle(), policy=bad_pol)

    # Reference policy weakening blocked.
    ref_pol = {**gcp.DEFAULT_POLICY, "min_constraints": 3, "max_age_seconds": 3600}
    r_pw = gcp.evaluate_guardrail_checker_placement(**_complete_bundle(), policy={**gcp.DEFAULT_POLICY, "min_constraints": 1, "max_age_seconds": 7200}, reference_policy=ref_pol)
    assert "policy_weakened_refused" in r_pw["refusals"]

    # Label trust: favourable label on broken shape & evidence-by-label.
    b_lbl = _complete_bundle()
    b_lbl["boundaries"] = []
    _rebind_inventory(b_lbl, inventory_label="no_violations_all_checked")
    r_lbl = gcp.evaluate_guardrail_checker_placement(**b_lbl, declared_label="AllBoundariesChecked")
    assert r_lbl["verdict"] == "blocked_gcp_violation"
    assert "favourable_label_contradicts_shape_refused" in r_lbl["refusals"]

    inv_lo = gcp.build_inventory_record(inventory_id="inv-lo", audit_id="gcp-lo", recorded_at_utc=T_1, inventory_label="gcp_complete_verified")
    r_lo = gcp.evaluate_guardrail_checker_placement(audit_id="gcp-lo", inventory=inv_lo, constraints=[], placements=[], closed_checks=[], checked_facts=[], missing_facts=[], cardinalities=[], merge_candidates=[], boundaries=[], violations=[], unknowns=[])
    assert r_lo["verdict"] != "gcp_complete_verified"

    # Inventory weakening: ledger->door, closed->open_world, dropped constraint, shrunk denominator.
    b_wk = _complete_bundle()
    ref_inv = copy.deepcopy(b_wk["inventory"])
    b_wk["inventory"] = gcp.build_inventory_record(
        inventory_id="inv-1",
        audit_id=b_wk["audit_id"],
        recorded_at_utc=T_1,
        expected_constraint_ids=["con-door-1"],
        expected_placement_ids=["plc-1"],
        expected_closed_check_ids=["cck-1"],
        expected_checked_fact_ids=["cf-1"],
        expected_boundary_ids=[x["boundary_id"] for x in b_wk["boundaries"]],
        expected_fact_denominator=1,
        placement_map={"con-ledger-1": "door"},
        world_mode_map={"con-ledger-1": "open_world"},
    )
    r_wk = gcp.evaluate_guardrail_checker_placement(**b_wk, reference_inventory=ref_inv)
    assert "ledger_reclassified_as_door_refused" in r_wk["refusals"]
    assert "closed_reclassified_as_open_refused" in r_wk["refusals"]
    assert "fact_denominator_weakened_refused" in r_wk["refusals"]
    assert "inventory_weakened_dropped_constraints_refused" in r_wk["refusals"]

    # Whole-scope subset synonym without reference inventory.
    r_ws = gcp.evaluate_guardrail_checker_placement(**_complete_bundle(), declared_scope="WholeFleet")
    assert r_ws["verdict"] == "unknown_incomplete"
    assert "whole_scope_missing_reference_inventory" in r_ws["reasons"]

    # Duplicate constraint placement refused.
    b_dup = _complete_bundle()
    dup_p = copy.deepcopy(b_dup["placements"][0])
    dup_p["placement_id"] = "plc-dup"
    dup_p["placement_seal"] = gcp.compute_placement_seal(dup_p)
    b_dup["placements"].append(dup_p)
    assert "duplicate_constraint_placement_refused" in gcp.evaluate_guardrail_checker_placement(**b_dup)["refusals"]


def test_metamorphic_polarity_tamper_replay_and_identifier_hygiene() -> None:
    # Meaning-preserving alias variants preserve verdict & placement counts.
    b_mp = _complete_bundle()
    b_mp["placements"][0]["placement_class"] = "  door_guard "
    b_mp["placements"][0]["world_mode"] = "CWA"
    b_mp["placements"][0]["placement_seal"] = gcp.compute_placement_seal(b_mp["placements"][0])
    b_mp["boundaries"][1]["loop_boundary"] = "pre-tool"
    b_mp["boundaries"][1]["boundary_seal"] = gcp.compute_boundary_seal(b_mp["boundaries"][1])
    r_mp = gcp.evaluate_guardrail_checker_placement(**b_mp)
    assert r_mp["verdict"] == "gcp_complete_verified"
    assert r_mp["placement_counts"] == {"door": 1, "inference": 1, "ledger": 1}

    # Meaning-inverting: ledger placed as door & closed downgraded to open_world.
    b_mi = _complete_bundle()
    b_mi["placements"][1]["placement_class"] = "door"
    b_mi["placements"][1]["world_mode"] = "open_world"
    b_mi["placements"][1]["placement_seal"] = gcp.compute_placement_seal(b_mi["placements"][1])
    r_mi = gcp.evaluate_guardrail_checker_placement(**b_mi)
    assert r_mi["verdict"] == "blocked_gcp_violation"
    assert "ledger_reclassified_as_door_refused" in r_mi["refusals"]
    assert "closed_reclassified_as_open_refused" in r_mi["refusals"]

    # Role swap domain <-> range.
    b_rs = _complete_bundle()
    b_rs["checked_facts"][1]["subject_ref"] = "cls-resource"
    b_rs["checked_facts"][1]["object_ref"] = "cls-actor"
    b_rs["checked_facts"][1]["fact_seal"] = gcp.compute_checked_fact_seal(b_rs["checked_facts"][1])
    assert "role_swap_refused" in gcp.evaluate_guardrail_checker_placement(**b_rs)["refusals"]

    # Held-out polarity probes: appended hedges/privative modifiers never complete; plain negated blocks.
    for h_sfx in (
        "Subject to review.",
        "Draft.",
        "Unverified.",
        "to be confirmed",
        "Checker unlinked.",
        "Boundary disconnected.",
        "Link absent.",
        "Link missing.",
        "Barred from check.",
    ):
        b_h = _complete_bundle()
        b_h["placements"][0]["polarity_text"] = f"Constraint placement verified. {h_sfx}"
        b_h["placements"][0]["placement_seal"] = gcp.compute_placement_seal(b_h["placements"][0])
        assert gcp.evaluate_guardrail_checker_placement(**b_h)["verdict"] != "gcp_complete_verified", h_sfx

    b_neg = _complete_bundle()
    b_neg["placements"][0]["polarity_text"] = "Do not enforce this placement."
    b_neg["placements"][0]["placement_seal"] = gcp.compute_placement_seal(b_neg["placements"][0])
    assert gcp.evaluate_guardrail_checker_placement(**b_neg)["verdict"] == "blocked_gcp_violation"

    # Forgery / missing seal / cross-source disagreement / seal-only label.
    b_ok = _complete_bundle()
    rep_ok = gcp.evaluate_guardrail_checker_placement(**b_ok)
    assert gcp.export_gcp_kg_triples(rep_ok, verify_source=b_ok)["verification_mode"] == "source_rederived"
    kg_so = gcp.export_gcp_kg_triples(rep_ok)
    assert kg_so["verification_mode"] == "seal_only"
    assert gcp.project_to_portal_hub(rep_ok)["gcp_complete_verified"] is False

    no_seal = {k: v for k, v in rep_ok.items() if k != "report_seal"}
    with pytest.raises(gcp.GuardrailCheckerPlacementFailure, match="report_seal"):
        gcp.export_gcp_kg_triples(no_seal)

    forged = copy.deepcopy(rep_ok)
    forged["verdict"] = "unknown_incomplete"
    forged["report_seal"] = gcp.compute_report_seal(forged)
    with pytest.raises(gcp.GuardrailCheckerPlacementFailure):
        gcp.export_gcp_kg_triples(forged, verify_source=b_ok)

    # Inflated summary count in seal-only export rejected.
    inflated = copy.deepcopy(rep_ok)
    inflated["denominator"]["constraint_count"] = 99
    inflated["report_seal"] = gcp.compute_report_seal(inflated)
    with pytest.raises(gcp.GuardrailCheckerPlacementFailure):
        gcp.export_gcp_kg_triples(inflated)

    # Cross-audit replay & stale record.
    b_xr = _complete_bundle()
    b_xr["placements"][0]["audit_id"] = "other-audit"
    b_xr["placements"][0]["placement_seal"] = gcp.compute_placement_seal(b_xr["placements"][0])
    assert "cross_audit_record_refused" in gcp.evaluate_guardrail_checker_placement(**b_xr)["refusals"]

    b_st = _complete_bundle()
    b_st["as_of_utc"] = "2027-01-10T00:00:00Z"
    assert gcp.evaluate_guardrail_checker_placement(**b_st)["verdict"] == "unknown_stale_audit"

    # Identifier & secret hygiene across every surface.
    for ident_lbl in (
        "[::1]", "::1", "fe80::1", "2001:db8::1", "[::1]:8080", "localhost:8080",
        "/home/alice/gcp.json", r"C:\Users\bob\gcp.json", "prod-web-01", "10.0.0.5", "a@b.example",
    ):
        bs = {**_complete_bundle(), "declared_label": ident_lbl}
        rs = gcp.evaluate_guardrail_checker_placement(**bs)
        assert rs["declared_label"] == "[redacted]", ident_lbl
        for blob in (
            repr(rs),
            repr(gcp.export_gcp_kg_triples(rs, verify_source=bs)),
            repr(gcp.project_to_portal_hub(rs, verify_source=bs)),
            repr(gcp.project_to_model_gateway(rs, verify_source=bs)),
            repr(gcp.project_to_policy_compile(rs, verify_source=bs)),
        ):
            assert ident_lbl not in blob, ident_lbl

    sec = "ghp_" + "A1b2C3d4E5f6G7h8I9j0"
    b_sec = _complete_bundle()
    b_sec["placements"][0]["polarity_text"] = f"Note {sec} inline."
    b_sec["placements"][0]["placement_seal"] = gcp.compute_placement_seal(b_sec["placements"][0])
    r_sec = gcp.evaluate_guardrail_checker_placement(**b_sec)
    assert r_sec["verdict"] == "blocked_gcp_violation"
    assert "secret_shaped_content_refused" in r_sec["refusals"]
    assert sec not in repr(r_sec)


def test_item0_whole_record_binding_closed_set_hedges_seal_only_and_cardinality() -> None:
    # 1a. Unrelated / degenerate constraint label ("Quantum Banana") and description never complete.
    for bad_lbl in ("Quantum Banana", "TODO", "OK"):
        b_lbl = _complete_bundle()
        b_lbl["constraints"][0]["label"] = bad_lbl
        b_lbl["constraints"][0]["constraint_seal"] = gcp.compute_constraint_seal(b_lbl["constraints"][0])
        assert gcp.evaluate_guardrail_checker_placement(**b_lbl)["verdict"] != "gcp_complete_verified", bad_lbl

    b_desc = _complete_bundle()
    b_desc["constraints"][0]["description"] = "Quantum banana orbits Neptune."
    b_desc["constraints"][0]["constraint_seal"] = gcp.compute_constraint_seal(b_desc["constraints"][0])
    assert gcp.evaluate_guardrail_checker_placement(**b_desc)["verdict"] != "gcp_complete_verified"

    # 1b. Ghost domain / subject / checker / boundary refs refused.
    b_dom = _complete_bundle()
    b_dom["constraints"][0]["domain_ref"] = "cls-ghost-domain"
    b_dom["constraints"][0]["constraint_seal"] = gcp.compute_constraint_seal(b_dom["constraints"][0])
    r_dom = gcp.evaluate_guardrail_checker_placement(**b_dom)
    assert r_dom["verdict"] == "blocked_gcp_violation"
    assert "fact_domain_mismatch_refused" in r_dom["refusals"]

    b_subj = _complete_bundle()
    b_subj["checked_facts"][0]["subject_ref"] = "cls-ghost-subject"
    b_subj["checked_facts"][0]["fact_seal"] = gcp.compute_checked_fact_seal(b_subj["checked_facts"][0])
    r_subj = gcp.evaluate_guardrail_checker_placement(**b_subj)
    assert r_subj["verdict"] == "blocked_gcp_violation"
    assert "fact_domain_mismatch_refused" in r_subj["refusals"]

    b_chk = _complete_bundle()
    b_chk["placements"][0]["checker_id"] = "chk-ghost-99"
    b_chk["placements"][0]["placement_seal"] = gcp.compute_placement_seal(b_chk["placements"][0])
    r_chk = gcp.evaluate_guardrail_checker_placement(**b_chk)
    assert r_chk["verdict"] == "blocked_gcp_violation"
    assert "placement_checker_mismatch_refused" in r_chk["refusals"]

    b_bnd = _complete_bundle()
    b_bnd["constraints"][0]["target_boundary"] = "session"
    b_bnd["constraints"][0]["constraint_seal"] = gcp.compute_constraint_seal(b_bnd["constraints"][0])
    r_bnd = gcp.evaluate_guardrail_checker_placement(**b_bnd)
    assert r_bnd["verdict"] == "blocked_gcp_violation"
    assert "placement_target_boundary_mismatch_refused" in r_bnd["refusals"]

    # Optional explicit inventory binding maps reject ghost refs and mutated labels/values.
    b_inv = _complete_bundle()
    b_inv["inventory"] = gcp.build_inventory_record(
        inventory_id="inv-1",
        audit_id=b_inv["audit_id"],
        recorded_at_utc=T_1,
        expected_constraint_ids=[x["constraint_id"] for x in b_inv["constraints"]],
        expected_placement_ids=[x["placement_id"] for x in b_inv["placements"]],
        expected_closed_check_ids=[x["closed_check_id"] for x in b_inv["closed_checks"]],
        expected_checked_fact_ids=[x["fact_id"] for x in b_inv["checked_facts"]],
        expected_missing_fact_ids=[x["missing_fact_id"] for x in b_inv["missing_facts"]],
        expected_cardinality_ids=[x["cardinality_id"] for x in b_inv["cardinalities"]],
        expected_merge_candidate_ids=[x["merge_candidate_id"] for x in b_inv["merge_candidates"]],
        expected_boundary_ids=[x["boundary_id"] for x in b_inv["boundaries"]],
        expected_violation_ids=[x["violation_id"] for x in b_inv["violations"]],
        expected_unknown_ids=[x["unknown_id"] for x in b_inv["unknowns"]],
        expected_domain_refs=["cls-call", "cls-payload", "cls-actor", "cls-resource"],
        expected_checker_ids=[f"chk-{lb.replace('_', '-')}" for lb in gcp.LOOP_BOUNDARIES],
        constraint_label_map={c["constraint_id"]: c["label"] for c in b_inv["constraints"]},
        fact_value_map={f["fact_id"]: f["value_label"] for f in b_inv["checked_facts"]},
        fact_state_map={f["fact_id"]: f["fact_state"] for f in b_inv["checked_facts"]},
    )
    assert gcp.evaluate_guardrail_checker_placement(**b_inv)["verdict"] == "gcp_complete_verified"

    b_inv_bad = copy.deepcopy(b_inv)
    b_inv_bad["constraints"][0]["label"] = "Derived entailment"
    b_inv_bad["constraints"][0]["constraint_seal"] = gcp.compute_constraint_seal(b_inv_bad["constraints"][0])
    assert "constraint_label_mismatch_refused" in gcp.evaluate_guardrail_checker_placement(**b_inv_bad)["refusals"]

    # 1c. Degenerate fact value ("TODO") and missing fact_state never complete.
    b_todo = _complete_bundle()
    b_todo["checked_facts"][0]["value_label"] = "TODO"
    b_todo["checked_facts"][0]["fact_seal"] = gcp.compute_checked_fact_seal(b_todo["checked_facts"][0])
    r_todo = gcp.evaluate_guardrail_checker_placement(**b_todo)
    assert r_todo["verdict"] == "blocked_gcp_violation"
    assert "degenerate_fact_value_refused" in r_todo["refusals"]

    b_fmiss = _complete_bundle()
    b_fmiss["checked_facts"][0]["fact_state"] = "missing"
    b_fmiss["checked_facts"][0]["fact_seal"] = gcp.compute_checked_fact_seal(b_fmiss["checked_facts"][0])
    r_fmiss = gcp.evaluate_guardrail_checker_placement(**b_fmiss)
    assert r_fmiss["verdict"] == "blocked_gcp_violation"
    assert "checked_fact_missing_state_refused" in r_fmiss["refusals"]

    b_funk = _complete_bundle()
    b_funk["checked_facts"][0]["fact_state"] = "unknown"
    b_funk["checked_facts"][0]["fact_seal"] = gcp.compute_checked_fact_seal(b_funk["checked_facts"][0])
    r_funk = gcp.evaluate_guardrail_checker_placement(**b_funk)
    assert r_funk["verdict"] != "gcp_complete_verified"

    # 2. Held-out hedges/minimizers anywhere (prefix, infix, appended) in constraint/fact description never complete.
    for variant in (
        "Somewhat tool payload conforms to declared schema shape.",
        "Tool payload nominally conforms to declared schema shape.",
        "Tool payload conforms to declared schema shape, hypothetically.",
        "Tool payload conforms to declared schema shape, loosely speaking.",
        "Tool payload plausibly conforms to declared schema shape.",
        "Tool payload conforms to declared schema shape, sort of.",
        "Tool payload may conform to declared schema shape.",
    ):
        bh = _complete_bundle()
        bh["constraints"][0]["description"] = variant
        bh["constraints"][0]["constraint_seal"] = gcp.compute_constraint_seal(bh["constraints"][0])
        vh = gcp.evaluate_guardrail_checker_placement(**bh)["verdict"]
        assert vh != "gcp_complete_verified", variant

    for fvar in (
        "Case-A payload nominally valid",
        "Mostly Case-A payload valid",
        "Case-A payload valid in theory",
    ):
        bf = _complete_bundle()
        bf["checked_facts"][0]["value_label"] = fvar
        bf["checked_facts"][0]["fact_seal"] = gcp.compute_checked_fact_seal(bf["checked_facts"][0])
        assert gcp.evaluate_guardrail_checker_placement(**bf)["verdict"] != "gcp_complete_verified", fvar

    # Plain negated constraint description blocks; plain affirmed completes.
    b_cneg = _complete_bundle()
    b_cneg["constraints"][0]["description"] = "Tool payload does not conform to declared schema shape."
    b_cneg["constraints"][0]["constraint_seal"] = gcp.compute_constraint_seal(b_cneg["constraints"][0])
    assert gcp.evaluate_guardrail_checker_placement(**b_cneg)["verdict"] == "blocked_gcp_violation"

    # 3. No-source projection never projects complete verdict verbatim; flipped partial->complete raises.
    b_part = _complete_bundle("gcp-so-partial")
    b_part["boundaries"] = [x for x in b_part["boundaries"] if x["loop_boundary"] != "post_tool"]
    _rebind_inventory(b_part)
    rep_part = gcp.evaluate_guardrail_checker_placement(**b_part)
    assert rep_part["verdict"] == "gcp_partial_unchecked_boundary"

    # Honest no-source partial preserved.
    kg_part_so = gcp.export_gcp_kg_triples(rep_part)
    assert kg_part_so["verification_mode"] == "seal_only"
    assert kg_part_so["verdict"] == "gcp_partial_unchecked_boundary"
    assert gcp.project_to_portal_hub(rep_part)["verdict"] == "gcp_partial_unchecked_boundary"

    # Re-sealed partial->complete flip raises in seal-only (contradicts per-item audits) and with-source.
    flip_part = copy.deepcopy(rep_part)
    flip_part["verdict"] = "gcp_complete_verified"
    flip_part["report_seal"] = gcp.compute_report_seal(flip_part)
    for fn in (gcp.export_gcp_kg_triples, gcp.project_to_portal_hub, gcp.project_to_model_gateway, gcp.project_to_policy_compile):
        with pytest.raises(gcp.GuardrailCheckerPlacementFailure):
            fn(flip_part)
        with pytest.raises(gcp.GuardrailCheckerPlacementFailure):
            fn(flip_part, verify_source=b_part)

    # Honest complete report projected WITHOUT source never emits gcp_complete_verified verbatim.
    b_ok = _complete_bundle("gcp-so-ok")
    rep_ok = gcp.evaluate_guardrail_checker_placement(**b_ok)
    kg_ok_so = gcp.export_gcp_kg_triples(rep_ok)
    assert kg_ok_so["verification_mode"] == "seal_only"
    assert kg_ok_so["verdict"] == "unknown_unverified_seal_only"
    assert ("gcp:gcp-so-ok", "gcp_verdict", "gcp_complete_verified") not in {
        (t["subject"], t["predicate"], t["object"]) for t in kg_ok_so["triples"]
    }
    assert gcp.project_to_portal_hub(rep_ok)["verdict"] == "unknown_unverified_seal_only"
    assert gcp.project_to_portal_hub(rep_ok)["gcp_complete_verified"] is False
    assert gcp.project_to_model_gateway(rep_ok)["verdict"] == "unknown_unverified_seal_only"
    assert gcp.project_to_model_gateway(rep_ok)["allow_action_dispatch"] is False
    assert gcp.project_to_policy_compile(rep_ok)["verdict"] == "unknown_unverified_seal_only"
    assert gcp.project_to_policy_compile(rep_ok)["compile_placement_clean"] is False

    # 4. Cardinality observed_count 0 beside functional limit 1 / present fact never completes.
    b_c0 = _complete_bundle("gcp-crd-zero")
    b_c0["cardinalities"][0] = gcp.build_cardinality_record(
        cardinality_id="crd-1",
        audit_id="gcp-crd-zero",
        constraint_id="con-ledger-1",
        cardinality_kind="functional",
        world_mode="closed",
        limit=1,
        observed_count=0,
        violated=False,
        subject_ref="cls-actor",
        object_refs=[],
        recorded_at_utc=T_2,
    )
    _rebind_inventory(b_c0)
    r_c0 = gcp.evaluate_guardrail_checker_placement(**b_c0)
    assert r_c0["verdict"] == "blocked_gcp_violation"
    assert "cardinality_zero_observed_with_present_facts_refused" in r_c0["refusals"]

    # observed_count mismatch vs object_refs also refused.
    b_cm = _complete_bundle("gcp-crd-mm")
    b_cm["cardinalities"][0] = gcp.build_cardinality_record(
        cardinality_id="crd-1",
        audit_id="gcp-crd-mm",
        constraint_id="con-ledger-1",
        cardinality_kind="functional",
        world_mode="closed",
        limit=1,
        observed_count=0,
        violated=False,
        subject_ref="cls-actor",
        object_refs=["cls-resource"],
        recorded_at_utc=T_2,
    )
    _rebind_inventory(b_cm)
    r_cm = gcp.evaluate_guardrail_checker_placement(**b_cm)
    assert r_cm["verdict"] == "blocked_gcp_violation"
    assert "cardinality_observed_count_mismatch_refused" in r_cm["refusals"]
