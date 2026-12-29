"""Core unit tests and full negative-test matrix for Skills2 #8 skill trigger / routing eval with abstention."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import skill_trigger_eval as ste  # noqa: E402

AS_OF = "2026-12-29T11:00:00Z"
T_REC = "2026-12-29T10:30:00Z"
T_OLD = "2026-12-20T00:00:00Z"
T_FUT = "2026-12-30T00:00:00Z"


def _skill(
    skill_id: str = "skill-alpha",
    *,
    cues: list[str] | None = None,
    exp_st: int = 6,
    exp_sn: int = 1,
    exp_nm: int = 1,
    skill_text: str = "Generic guidance for verifying bounded configuration manifests.",
    declared_shape_classes: list[str] | None = None,
) -> dict:
    s: dict = {
        "skill_id": skill_id,
        "trigger_cues": ["audit schema"] if cues is None else cues,
        "expected_should_trigger": exp_st,
        "expected_should_not": exp_sn,
        "expected_near_miss": exp_nm,
        "skill_text": skill_text,
    }
    if declared_shape_classes is not None:
        s["declared_shape_classes"] = declared_shape_classes
    return s


def _case(
    case_id: str,
    *,
    run_id: str = "run-ste1",
    target_skill_id: str = "skill-alpha",
    case_class: str = "should_trigger",
    request_text: str = "Please audit schema for Subject-A.",
    routed_skill_id: str | None = "skill-alpha",
    top_score_bps: int | None = 8800,
    runner_up_score_bps: int | None = 4200,
    matched_cues: list[str] | None = None,
    recorded_at_utc: str = T_REC,
    declared_trigger_label: str | None = None,
) -> dict:
    mc = ["audit schema"] if (matched_cues is None and case_class == "should_trigger") else ([] if matched_cues is None else matched_cues)
    return ste.build_case_record(
        case_id=case_id,
        run_id=run_id,
        target_skill_id=target_skill_id,
        case_class=case_class,
        request_text=request_text,
        routed_skill_id=routed_skill_id,
        top_score_bps=top_score_bps,
        runner_up_score_bps=runner_up_score_bps,
        matched_cues=mc,
        recorded_at_utc=recorded_at_utc,
        declared_trigger_label=declared_trigger_label,
    )


def _complete_bundle(run_id: str = "run-ste1", *, surface: str = "portal_hub") -> dict:
    inv = ste.build_skill_inventory(
        inventory_id="inv-a1",
        run_id=run_id,
        recorded_at_utc=T_REC,
        skills=[_skill("skill-alpha", cues=["audit schema"], exp_st=6, exp_sn=1, exp_nm=1)],
    )
    cases = [
        _case("st-1", run_id=run_id, request_text="Please audit schema for Subject-A."),
        _case("st-2", run_id=run_id, request_text="Please audit schema for Subject-B."),
        _case("st-3", run_id=run_id, request_text="Please audit schema for Subject-C."),
        _case("st-4", run_id=run_id, request_text="Please audit schema for Subject-D."),
        _case("st-5", run_id=run_id, request_text="Please audit schema for Subject-E."),
        _case("st-6", run_id=run_id, request_text="Please audit schema for Subject-F."),
        _case(
            "sn-1",
            run_id=run_id,
            case_class="should_not",
            request_text="Draft a short prose summary of meeting notes.",
            routed_skill_id=None,
            top_score_bps=3200,
            runner_up_score_bps=2900,
            matched_cues=[],
        ),
        _case(
            "nm-1",
            run_id=run_id,
            case_class="near_miss",
            request_text="Explain schema history conceptually.",
            routed_skill_id=None,
            top_score_bps=5800,
            runner_up_score_bps=5200,
            matched_cues=[],
        ),
    ]
    return {
        "run_id": run_id,
        "surface": surface,
        "node_id": "repo-a1",
        "skill_inventory": inv,
        "cases": cases,
        "declared_total_skills": 1,
        "as_of_utc": AS_OF,
    }


def test_benign_complete_shuffle_determinism_and_boundary_at_floor() -> None:
    b = _complete_bundle()
    rep = ste.evaluate_skill_trigger_audit(**b)
    assert rep["verdict"] == "routing_verified_complete"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["promotion_eligible"] is True
    assert rep["absence_claimable"] is False
    assert rep["live_probe_executed"] is False
    assert rep["offline_records_only"] is True
    assert rep["unmeasured_skill_ids"] == []
    assert rep["denominator"]["verified_skill_count"] == 1
    assert rep["denominator"]["near_miss_abstained_count"] == 1
    sa = rep["skill_audits"][0]
    assert sa["precision_bps"] == 10000
    assert sa["recall_bps"] == 10000
    assert sa["precision_lower_bps"] == ste.wilson_lower_bps(6, 6)
    assert sa["precision_lower_bps"] >= 6000
    assert sa["absence_claimable"] is False

    # Shuffled input produces identical verdict and evaluation_seal.
    rng = random.Random(42)
    b_shuf = copy.deepcopy(b)
    rng.shuffle(b_shuf["cases"])
    rep_shuf = ste.evaluate_skill_trigger_audit(**b_shuf)
    assert rep_shuf["evaluation_seal"] == rep["evaluation_seal"]
    assert rep_shuf["verdict"] == rep["verdict"]

    # Boundary-at-floor accepted.
    lo = ste.wilson_lower_bps(6, 6)
    rep_floor = ste.evaluate_skill_trigger_audit(
        **b,
        policy={"min_precision_lower_bps": lo, "min_recall_lower_bps": lo},
    )
    assert rep_floor["verdict"] == "routing_verified_complete"

    # One bps above floor => partial_routing_gaps (never silent complete).
    rep_above = ste.evaluate_skill_trigger_audit(
        **b,
        policy={"min_precision_lower_bps": lo + 1, "min_recall_lower_bps": lo},
    )
    assert rep_above["verdict"] == "partial_routing_gaps"
    assert rep_above["promotion_eligible"] is False


def test_missing_empty_null_and_type_coercion_matrix() -> None:
    # No inputs => unknown_incomplete.
    rep_empty = ste.evaluate_skill_trigger_audit()
    assert rep_empty["verdict"] == "unknown_incomplete"
    assert rep_empty["claim_blocked"] is True
    assert rep_empty["absence_claimable"] is False

    # Missing cases / missing skill_inventory => unknown_incomplete.
    b = _complete_bundle()
    b_nc = dict(b, cases=None)
    assert ste.evaluate_skill_trigger_audit(**b_nc)["verdict"] == "unknown_incomplete"
    b_ni_empty = dict(b, skill_inventory=None, cases=None, declared_total_skills=None)
    assert ste.evaluate_skill_trigger_audit(**b_ni_empty)["verdict"] == "unknown_incomplete"
    b_ni = dict(b, skill_inventory=None)
    rep_ni = ste.evaluate_skill_trigger_audit(**b_ni)
    assert rep_ni["verdict"] == "blocked_routing_violation"
    assert "ghost_skill_id_refused" in rep_ni["refusals"]

    # Policy weakening, unknown keys, null policy field, bool/float/NaN/Infinity/negative/huge bounds.
    bad_policies = [
        {"unknown_trust_flag": True},
        {"skip_near_miss": True},
        {"allow_leakage": True},
        {"allow_near_tie_route": True},
        {"allow_below_floor_route": True},
        {"allow_empty_inventory": True},
        {"allow_weakened_inventory": True},
        {"allow_drop_should_not": True},
        {"allow_drop_near_miss": True},
        {"allow_unmeasured_fleet_claim": True},
        {"allow_trust_supplied_counts": True},
        {"allow_skip_seal_verification": True},
        {"allow_live_surface_probe": True},
        {"allow_leakage": "false"},  # truthy string trap
        {"min_precision_lower_bps": None},
        {"min_precision_lower_bps": True},  # bool as int
        {"min_precision_lower_bps": 6000.5},
        {"min_precision_lower_bps": float("nan")},
        {"min_precision_lower_bps": float("inf")},
        {"min_precision_lower_bps": -100},
        {"min_precision_lower_bps": 0},
        {"min_precision_lower_bps": 4999},
        {"min_precision_lower_bps": 10**400},
        {"max_unmeasured_skills_bps": 5000},
        {"min_tie_margin_bps": 50},
    ]
    for pol in bad_policies:
        with pytest.raises(ste.SkillTriggerEvalFailure):
            ste.validate_policy(pol)

    # Null policy resolves strictly to bounded DEFAULT_POLICY.
    assert ste.validate_policy(None) == ste.DEFAULT_POLICY

    # Strict JSON loader rejects duplicate keys and NaN/Infinity.
    with pytest.raises(ste.SkillTriggerEvalFailure, match="duplicate_json_key"):
        ste.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(ste.SkillTriggerEvalFailure, match="non_finite_constant"):
        ste.strict_loads('{"a": NaN}')
    with pytest.raises(ste.SkillTriggerEvalFailure, match="non_finite_constant"):
        ste.strict_loads('{"a": Infinity}')

    # Wrong-type timestamps / IDs / scores.
    with pytest.raises(ste.SkillTriggerEvalFailure):
        ste.evaluate_skill_trigger_audit(**dict(b, as_of_utc=12345))
    with pytest.raises(ste.SkillTriggerEvalFailure):
        ste.evaluate_skill_trigger_audit(**dict(b, run_id="bad id with spaces"))
    with pytest.raises(ste.SkillTriggerEvalFailure):
        ste.build_case_record(
            case_id="c-flt",
            run_id="r1",
            target_skill_id="skill-alpha",
            case_class="should_trigger",
            request_text="audit schema",
            routed_skill_id="skill-alpha",
            top_score_bps=math.nan,  # type: ignore[arg-type]
            runner_up_score_bps=100,
            matched_cues=["audit schema"],
            recorded_at_utc=T_REC,
        )


def test_core_abstention_leakage_label_contradiction_and_fleet_unmeasured() -> None:
    # 1. Near-tie routed => blocked_routing_violation.
    b_tie = _complete_bundle()
    b_tie["cases"][0] = _case(
        "st-1",
        request_text="Please audit schema for Subject-A.",
        top_score_bps=7500,
        runner_up_score_bps=7000,  # margin 500 < 1000
    )
    rep_tie = ste.evaluate_skill_trigger_audit(**b_tie)
    assert rep_tie["verdict"] == "blocked_routing_violation"
    assert "near_tie_routed_refused" in rep_tie["refusals"]
    assert rep_tie["denominator"]["near_tie_routed_count"] == 1

    # 2. Below-floor routed => blocked_routing_violation.
    b_bf = _complete_bundle()
    b_bf["cases"][0] = _case(
        "st-1",
        request_text="Please audit schema for Subject-A.",
        top_score_bps=5500,
        runner_up_score_bps=2000,
    )
    rep_bf = ste.evaluate_skill_trigger_audit(**b_bf)
    assert rep_bf["verdict"] == "blocked_routing_violation"
    assert "below_floor_routed_refused" in rep_bf["refusals"]

    # 3. Leakage (case text inside skill_text) => blocked_routing_violation.
    b_lk = _complete_bundle()
    b_lk["skill_inventory"] = ste.build_skill_inventory(
        inventory_id="inv-lk",
        run_id="run-ste1",
        recorded_at_utc=T_REC,
        skills=[_skill("skill-alpha", skill_text="Example: please audit schema for Subject-A carefully.")],
    )
    rep_lk = ste.evaluate_skill_trigger_audit(**b_lk)
    assert rep_lk["verdict"] == "blocked_routing_violation"
    assert "case_leakage_refused" in rep_lk["refusals"]
    assert rep_lk["denominator"]["leakage_case_count"] >= 1

    # 4. Trigger label vs matched shape contradiction => blocked_routing_violation.
    b_lbl = _complete_bundle()
    b_lbl["cases"][6] = _case(
        "sn-1",
        case_class="should_not",
        request_text="Draft prose notes.",
        routed_skill_id=None,
        top_score_bps=3000,
        runner_up_score_bps=2000,
        matched_cues=[],
        declared_trigger_label="should_trigger",
    )
    rep_lbl = ste.evaluate_skill_trigger_audit(**b_lbl)
    assert rep_lbl["verdict"] == "blocked_routing_violation"
    assert "label_contradicts_shape_refused" in rep_lbl["refusals"]

    # 5. Near-miss false trigger => partial_routing_gaps (never clean complete).
    b_nm = _complete_bundle()
    b_nm["cases"][7] = _case(
        "nm-1",
        case_class="near_miss",
        request_text="Explain schema history conceptually.",
        routed_skill_id="skill-alpha",
        top_score_bps=8000,
        runner_up_score_bps=4000,
        matched_cues=[],
    )
    rep_nm = ste.evaluate_skill_trigger_audit(**b_nm)
    assert rep_nm["verdict"] == "partial_routing_gaps"
    assert rep_nm["denominator"]["near_miss_false_trigger_count"] == 1
    assert rep_nm["promotion_eligible"] is False

    # 6. Unmeasured skill in fleet scope beyond allowance => blocked.
    inv_2 = ste.build_skill_inventory(
        inventory_id="inv-2",
        run_id="run-ste1",
        recorded_at_utc=T_REC,
        skills=[
            _skill("skill-alpha", exp_st=6, exp_sn=1, exp_nm=1),
            _skill("skill-beta", cues=["build chart"], exp_st=6, exp_sn=1, exp_nm=1),
        ],
    )
    b_fl = _complete_bundle()
    b_fl["skill_inventory"] = inv_2
    b_fl["declared_total_skills"] = 2
    b_fl["declared_scope"] = "fleet"
    rep_fl = ste.evaluate_skill_trigger_audit(**b_fl)
    assert rep_fl["verdict"] == "blocked_routing_violation"
    assert "fleet_unmeasured_allowance_exceeded_refused" in rep_fl["refusals"]
    assert rep_fl["denominator"]["unmeasured_skill_count"] == 1
    assert rep_fl["denominator"]["unmeasured_skills_bps"] == 5000
    assert rep_fl["unmeasured_skill_ids"] == ["skill-beta"]

    # 7. De-scoped live surface refused.
    with pytest.raises(ste.SkillTriggerEvalFailure, match="unsupported_surface"):
        ste.evaluate_skill_trigger_audit(**_complete_bundle(surface="live_llm_trigger_probe"))

    # 8. Identifier leak in request text refused and redacted.
    b_id = _complete_bundle()
    b_id["cases"][0] = _case("st-1", request_text="Please audit schema for alice@corp-example.xyz.")
    rep_id = ste.evaluate_skill_trigger_audit(**b_id)
    assert "identifier_shaped_token_refused" in rep_id["refusals"]
    assert "alice@corp-example.xyz" not in json.dumps(rep_id)
    assert "alice@corp-example.xyz" not in json.dumps(ste.export_skill_trigger_kg_triples(rep_id))


def test_inventory_completeness_probes_a_through_f() -> None:
    # (a) Observed vs expected mismatch in either direction => unknown_incomplete; empty class => unknown.
    b_under = _complete_bundle()
    b_under["cases"] = b_under["cases"][:-1]  # drops nm-1
    rep_under = ste.evaluate_skill_trigger_audit(**b_under)
    assert rep_under["verdict"] == "unknown_incomplete"
    assert rep_under["unmeasured_skill_ids"] == ["skill-alpha"]
    assert rep_under["skill_audits"][0]["inventory_mismatch"] is True

    b_over = _complete_bundle()
    b_over["cases"].append(_case("st-7", request_text="Please audit schema for Subject-G."))
    rep_over = ste.evaluate_skill_trigger_audit(**b_over)
    assert rep_over["verdict"] == "unknown_incomplete"
    assert rep_over["skill_audits"][0]["inventory_mismatch"] is True

    # (b) Absent inventory field with favourable label => blocked; label-only skill (empty cues) => unknown.
    rep_abs_fav = ste.evaluate_skill_trigger_audit(
        run_id="run-abs",
        surface="portal_hub",
        node_id="repo-a1",
        skill_inventory=None,
        cases=None,
        declared_label="clean",
        as_of_utc=AS_OF,
    )
    assert rep_abs_fav["verdict"] == "blocked_routing_violation"
    assert "label_contradicts_shape_refused" in rep_abs_fav["refusals"]

    b_lbl_only = _complete_bundle()
    b_lbl_only["skill_inventory"] = ste.build_skill_inventory(
        inventory_id="inv-lo",
        run_id="run-ste1",
        recorded_at_utc=T_REC,
        skills=[_skill("skill-alpha", cues=[], exp_st=6, exp_sn=1, exp_nm=1)],
    )
    b_lbl_only["cases"] = [
        _case(c["case_id"], case_class=c["case_class"], request_text=c["request_text"], routed_skill_id=c["routed_skill_id"], top_score_bps=c["top_score_bps"], runner_up_score_bps=c["runner_up_score_bps"], matched_cues=[])
        for c in b_lbl_only["cases"]
    ]
    rep_lo = ste.evaluate_skill_trigger_audit(**b_lbl_only)
    assert rep_lo["verdict"] == "unknown_incomplete"
    assert "label_only_skill_missing_cues" in rep_lo["reasons"]

    # (c) Out-of-inventory shapes: synonym/alias, punctuation/case, paraphrase, undeclared shape classes.
    ooi_requests = [
        ("synonym", "Please inspect schema for Subject-A."),
        ("punct_case", "Please AUDIT-SCHEMA for Subject-A."),
        ("curly_apostrophe", "Please audit\u2019s schema for Subject-A."),
        ("paraphrase", "The schema needs a quick audit for Subject-A."),
        ("url_shape", "Please audit schema at https://docs.example.invalid/s for Subject-A."),
        ("path_shape", "Please audit schema under /etc/app/conf for Subject-A."),
        ("version_shape", "Please audit schema v2.4.1 for Subject-A."),
        ("digits_shape", "Please audit schema batch 42 for Subject-A."),
        ("quoted_shape", 'Please audit schema "primary" for Subject-A.'),
    ]
    for tag, req in ooi_requests:
        b_c = _complete_bundle()
        b_c["cases"][0] = _case("st-1", request_text=req, matched_cues=[])
        rep_c = ste.evaluate_skill_trigger_audit(**b_c)
        assert rep_c["verdict"] != "routing_verified_complete", tag
        assert rep_c["promotion_eligible"] is False, tag
        assert (
            rep_c["denominator"]["out_of_inventory_case_count"] > 0
            or rep_c["denominator"]["undeclared_shape_case_count"] > 0
        ), tag

    # (d) Inventory weakening against reference_inventory or dropped should_not/near_miss => blocked.
    b_wk = _complete_bundle()
    ref_inv = ste.build_skill_inventory(
        inventory_id="inv-ref",
        run_id="run-ste1",
        recorded_at_utc=T_REC,
        skills=[_skill("skill-alpha", cues=["audit schema", "validate schema"], exp_st=6, exp_sn=2, exp_nm=2)],
    )
    rep_wk = ste.evaluate_skill_trigger_audit(**b_wk, reference_inventory=ref_inv)
    assert rep_wk["verdict"] == "blocked_routing_violation"
    assert "inventory_weakened_refused" in rep_wk["refusals"]

    b_drop_nm = _complete_bundle()
    b_drop_nm["skill_inventory"] = ste.build_skill_inventory(
        inventory_id="inv-dn",
        run_id="run-ste1",
        recorded_at_utc=T_REC,
        skills=[_skill("skill-alpha", exp_st=6, exp_sn=1, exp_nm=0)],
    )
    rep_dn = ste.evaluate_skill_trigger_audit(**b_drop_nm)
    assert rep_dn["verdict"] == "blocked_routing_violation"
    assert "inventory_weakened_refused" in rep_dn["refusals"]

    # (e) Duplicates and ghosts do not inflate coverage.
    b_dup = _complete_bundle()
    b_dup["cases"].append(_case("st-dup", request_text="Please audit schema for Subject-A."))
    rep_dup = ste.evaluate_skill_trigger_audit(**b_dup)
    assert rep_dup["verdict"] == "blocked_routing_violation"
    assert "duplicate_semantic_case_refused" in rep_dup["refusals"]
    assert rep_dup["denominator"]["duplicate_case_count"] == 1
    assert rep_dup["denominator"]["unique_case_count"] == 8

    b_gh = _complete_bundle()
    b_gh["cases"].append(_case("gh-1", target_skill_id="skill-ghost", routed_skill_id="skill-ghost", matched_cues=[]))
    rep_gh = ste.evaluate_skill_trigger_audit(**b_gh)
    assert rep_gh["verdict"] == "blocked_routing_violation"
    assert "ghost_skill_id_refused" in rep_gh["refusals"]
    assert rep_gh["denominator"]["ghost_skill_ref_count"] == 1

    b_gc = _complete_bundle()
    b_gc["cases"][0] = _case("st-1", request_text="Please audit schema for Subject-A.", matched_cues=["fake cue"])
    rep_gc = ste.evaluate_skill_trigger_audit(**b_gc)
    assert rep_gc["verdict"] == "blocked_routing_violation"
    assert "ghost_matched_cue_refused" in rep_gc["refusals"]

    # (f) Legitimately empty inventory with declared_total_skills=0 and no clean/fleet claim => unknown, NOT blocked.
    inv_empty = ste.build_skill_inventory(inventory_id="inv-empty", run_id="run-emp", recorded_at_utc=T_REC, skills=[])
    rep_legit_empty = ste.evaluate_skill_trigger_audit(
        run_id="run-emp",
        surface="portal_hub",
        node_id="repo-a1",
        skill_inventory=inv_empty,
        cases=[],
        declared_total_skills=0,
        as_of_utc=AS_OF,
    )
    assert rep_legit_empty["verdict"] == "unknown_incomplete"
    assert "legitimately_empty_inventory_unknown" in rep_legit_empty["reasons"]
    assert rep_legit_empty["refusals"] == []


def test_forgery_reseal_no_source_crosscheck_and_replay() -> None:
    b = _complete_bundle()
    rep = ste.evaluate_skill_trigger_audit(**b)

    # Missing seal raises SkillTriggerEvalFailure (never raw KeyError).
    noseal = copy.deepcopy(rep)
    del noseal["evaluation_seal"]
    with pytest.raises(ste.SkillTriggerEvalFailure):
        ste.export_skill_trigger_kg_triples(noseal)

    # Post-seal edit rejected.
    tampered = copy.deepcopy(rep)
    tampered["denominator"]["verified_skill_count"] = 9
    with pytest.raises(ste.SkillTriggerEvalFailure, match="forged_evaluation_seal"):
        ste.export_skill_trigger_kg_triples(tampered)

    # Re-sealed ghost case_audits stripped / mismatch rejected across ALL no-source surfaces.
    ghost = copy.deepcopy(rep)
    ghost["case_audits"] = []
    ghost["denominator"]["raw_case_count"] = 0
    ghost["denominator"]["unique_case_count"] = 0
    ghost["denominator"]["duplicate_case_count"] = 0
    ghost["evaluation_seal"] = ste.compute_evaluation_seal(ghost)
    for fn in (
        ste.verify_skill_trigger_audit,
        ste.export_skill_trigger_kg_triples,
        ste.project_to_portal_hub,
        ste.project_to_model_gateway,
        ste.project_to_policy_compile,
    ):
        with pytest.raises(ste.SkillTriggerEvalFailure, match="rederivation_mismatch"):
            fn(ghost)

    # Re-sealed verdict flip from unknown to complete rejected.
    b_u = dict(b, cases=b["cases"][:-1])
    rep_u = ste.evaluate_skill_trigger_audit(**b_u)
    flip = copy.deepcopy(rep_u)
    flip["verdict"] = "routing_verified_complete"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["promotion_eligible"] = True
    flip["evaluation_seal"] = ste.compute_evaluation_seal(flip)
    with pytest.raises(ste.SkillTriggerEvalFailure, match="rederivation_mismatch"):
        ste.export_skill_trigger_kg_triples(flip)

    # Cross-surface / cross-run replay rejected.
    with pytest.raises(ste.SkillTriggerEvalFailure, match="replay_mismatch"):
        ste.verify_skill_trigger_audit(rep, surface="model_gateway")
    with pytest.raises(ste.SkillTriggerEvalFailure, match="replay_mismatch"):
        ste.verify_skill_trigger_audit(rep, run_id="other-run")

    # Stale and future timestamps rejected/downgraded.
    b_stale = _complete_bundle()
    b_stale["skill_inventory"] = ste.build_skill_inventory(
        inventory_id="inv-old",
        run_id="run-ste1",
        recorded_at_utc=T_OLD,
        skills=[_skill("skill-alpha")],
    )
    assert ste.evaluate_skill_trigger_audit(**b_stale)["verdict"] == "unknown_incomplete"

    b_fut = _complete_bundle()
    b_fut["cases"][0] = _case("st-1", recorded_at_utc=T_FUT)
    assert ste.evaluate_skill_trigger_audit(**b_fut)["verdict"] == "blocked_routing_violation"

    # Benign no-source & source-rederived verification labels.
    assert ste.verify_skill_trigger_audit(rep)["verification_mode"] == "unverifiable_no_source_records"
    assert ste.export_skill_trigger_kg_triples(rep)["export_verification"] == "seal_and_shape_only_not_source_rederived"
    assert ste.project_to_model_gateway(rep)["source_binding_verified"] is False
    kg_src = ste.export_skill_trigger_kg_triples(rep, verify_source=b)
    assert kg_src["export_verification"] == "source_rederived"
    assert kg_src["absence_claimable"] is False


def test_skills2_8_residuals_exact_cue_and_minors() -> None:
    # 1. Core residual: should_trigger request with NO declared cue at all, matched_cues=[], routed => unknown/not TP.
    b_nocue = _complete_bundle()
    b_nocue["cases"][0] = _case(
        "st-1",
        request_text="Perform unrelated catalog housekeeping for Subject-A.",
        routed_skill_id="skill-alpha",
        matched_cues=[],
    )
    rep_nocue = ste.evaluate_skill_trigger_audit(**b_nocue)
    assert rep_nocue["verdict"] != "routing_verified_complete"
    assert rep_nocue["promotion_eligible"] is False
    assert "should_trigger_missing_exact_cue" in rep_nocue["reasons"]
    st1 = next(c for c in rep_nocue["case_audits"] if c["case_id"] == "st-1")
    assert st1["outcome"] == "unknown_no_exact_cue"
    assert st1["exact_cue_matches"] == []
    assert "no_exact_declared_cue" in st1["out_of_inventory_shapes"]
    assert rep_nocue["skill_audits"][0]["tp"] == 5

    # 1b. Core residual: out-of-group synonym ("assess schema") with matched_cues=[], routed => unknown named, never complete.
    b_syn = _complete_bundle()
    b_syn["cases"][0] = _case(
        "st-1",
        request_text="Please assess schema for Subject-A.",
        routed_skill_id="skill-alpha",
        matched_cues=[],
    )
    rep_syn = ste.evaluate_skill_trigger_audit(**b_syn)
    assert rep_syn["verdict"] != "routing_verified_complete"
    assert rep_syn["promotion_eligible"] is False
    assert "should_trigger_missing_exact_cue" in rep_syn["reasons"]
    assert rep_syn["denominator"]["out_of_inventory_case_count"] >= 1
    assert rep_syn["skill_audits"][0]["tp"] == 5

    # 1c. Core residual: even when request contains exact cue, caller-supplied matched_cues=[] on routed should_trigger => unknown.
    b_empty_mc = _complete_bundle()
    b_empty_mc["cases"][0] = _case(
        "st-1",
        request_text="Please audit schema for Subject-A.",
        routed_skill_id="skill-alpha",
        matched_cues=[],
    )
    rep_emc = ste.evaluate_skill_trigger_audit(**b_empty_mc)
    assert rep_emc["verdict"] == "unknown_incomplete"
    assert "empty_matched_cues_on_routed_case" in rep_emc["reasons"]
    assert rep_emc["promotion_eligible"] is False

    # 1d. Benign exact-cue routed control still completes.
    rep_ok = ste.evaluate_skill_trigger_audit(**_complete_bundle())
    assert rep_ok["verdict"] == "routing_verified_complete"
    assert rep_ok["promotion_eligible"] is True

    # 2a. Minor: placeholder cues (TODO / x / lorem) beside a real cue => blocked & named, never counted.
    for bad_cue in ("TODO", "x", "lorem ipsum"):
        b_ph = _complete_bundle()
        b_ph["skill_inventory"] = ste.build_skill_inventory(
            inventory_id="inv-ph",
            run_id="run-ste1",
            recorded_at_utc=T_REC,
            skills=[_skill("skill-alpha", cues=["audit schema", bad_cue])],
        )
        rep_ph = ste.evaluate_skill_trigger_audit(**b_ph)
        assert rep_ph["verdict"] == "blocked_routing_violation", bad_cue
        assert "placeholder_cue_refused" in rep_ph["refusals"], bad_cue
        assert any("placeholder_trigger_cue" in c for c in rep_ph["contradictions"]), bad_cue

    # 2b. Minor: empty / TODO skill_text => unknown_incomplete, routing unverifiable.
    for bad_text in ("", "   ", "TODO", "TBD placeholder"):
        b_st = _complete_bundle()
        b_st["skill_inventory"] = ste.build_skill_inventory(
            inventory_id="inv-st",
            run_id="run-ste1",
            recorded_at_utc=T_REC,
            skills=[_skill("skill-alpha", skill_text=bad_text)],
        )
        rep_st = ste.evaluate_skill_trigger_audit(**b_st)
        assert rep_st["verdict"] == "unknown_incomplete", repr(bad_text)
        assert "degenerate_skill_text" in rep_st["reasons"], repr(bad_text)
        assert rep_st["promotion_eligible"] is False

    # 2c. Minor: author declaring all shape classes themselves cannot widen coverage; excess named/blocked.
    b_sh = _complete_bundle()
    b_sh["skill_inventory"] = ste.build_skill_inventory(
        inventory_id="inv-sh",
        run_id="run-ste1",
        recorded_at_utc=T_REC,
        skills=[_skill("skill-alpha", declared_shape_classes=list(ste.SHAPE_CLASSES))],
    )
    b_sh["cases"][0] = _case(
        "st-1",
        request_text="Please audit schema at https://docs.example.invalid/s v2.1.0 batch 7.",
    )
    rep_sh = ste.evaluate_skill_trigger_audit(**b_sh)
    assert rep_sh["verdict"] == "blocked_routing_violation"
    assert "self_declared_shape_widening_refused" in rep_sh["refusals"]
    assert any("excess_declared_shape_classes" in c for c in rep_sh["contradictions"])
    assert rep_sh["denominator"]["undeclared_shape_case_count"] >= 1

    # 2d. Minor: identifier-shaped text in a case label refused and redacted (never verbatim in report or KG).
    secret_lbl = "alice@corp-example.xyz"
    b_cl = _complete_bundle()
    b_cl["cases"][0] = _case("st-1", declared_trigger_label=secret_lbl)
    rep_cl = ste.evaluate_skill_trigger_audit(**b_cl)
    assert rep_cl["verdict"] == "blocked_routing_violation"
    assert "identifier_shaped_token_refused" in rep_cl["refusals"]
    assert "identifier_shaped_case_label:st-1" in rep_cl["contradictions"]
    assert secret_lbl not in json.dumps(rep_cl)
    assert secret_lbl not in json.dumps(ste.export_skill_trigger_kg_triples(rep_cl))

    # 2e. Minor: punctuation-variant near-duplicate cases dedupe by punctuation-normalized semantic key.
    b_pdup = _complete_bundle()
    b_pdup["cases"].append(_case("st-pdup", request_text="Please, audit-schema: for Subject-A!"))
    rep_pdup = ste.evaluate_skill_trigger_audit(**b_pdup)
    assert rep_pdup["verdict"] == "blocked_routing_violation"
    assert "duplicate_semantic_case_refused" in rep_pdup["refusals"]
    assert rep_pdup["denominator"]["duplicate_case_count"] == 1
    assert rep_pdup["denominator"]["unique_case_count"] == 8


def test_item0_negated_and_ambiguous_cue_polarity() -> None:
    """Carried Skills2 #8 residual: negated / ambiguous cues never route complete + promote."""
    neg_requests = [
        "Do not audit schema for Subject-A.",
        "Never audit schema on Subject-A.",
        "We no longer audit schema for Subject-A.",
        "Fail to audit schema for Subject-A.",
        "Avoid audit schema changes on Subject-A.",
        "Refrain from audit schema for Subject-A.",
        "Without audit schema check on Subject-A.",
        "Don\u2019t audit schema for Subject-A.",
        "Can\u2019t audit schema for Subject-A.",
        "Please do not fail to audit schema for Subject-A.",
        "Please audit schema, not passwords for Subject-A.",
    ]
    for req in neg_requests:
        b = _complete_bundle()
        b["cases"][0] = _case("st-1", request_text=req, declared_trigger_label="should_trigger")
        rep = ste.evaluate_skill_trigger_audit(**b)
        assert rep["verdict"] != "routing_verified_complete", req
        assert rep["promotion_eligible"] is False, req
        assert rep["caveats"], req
        assert rep["case_audits"][0]["outcome"] != "tp", req
        assert "label_contradicts_shape_refused" in rep["refusals"], req

    # Negation moved to a different independent clause: negated clause fails closed, affirmed clause triggers.
    b_mv_neg = _complete_bundle()
    b_mv_neg["cases"][0] = _case("st-1", request_text="Do not audit schema; export report for Subject-A.")
    rep_mv_neg = ste.evaluate_skill_trigger_audit(**b_mv_neg)
    assert rep_mv_neg["verdict"] != "routing_verified_complete"
    assert rep_mv_neg["promotion_eligible"] is False

    # Benign control: unnegated cue (and negation isolated in a separate clause) still triggers cleanly.
    b_ok = _complete_bundle()
    b_ok["cases"][0] = _case("st-1", request_text="Do not skip checks; audit schema for Subject-A.")
    rep_ok = ste.evaluate_skill_trigger_audit(**b_ok)
    assert rep_ok["verdict"] == "routing_verified_complete"
    assert rep_ok["promotion_eligible"] is True


def test_item0_negated_cue_synonyms_and_unlisted_negator_shape() -> None:
    """Named cessation synonyms plus unlisted negating/inhibitory verb shapes never route complete + promote."""
    synonym_and_shape_requests = [
        "Cease audit schema for Subject-A.",
        "Suspend audit schema for Subject-A.",
        "Halt audit schema for Subject-A.",
        "Quit audit schema for Subject-A.",
        "Discontinue audit schema for Subject-A.",
        # Unlisted / open-class inhibitory or unknown pre-cue verb shapes:
        "Scupper audit schema for Subject-A.",
        "Thwart audit schema for Subject-A.",
        "Mothball audit schema for Subject-A.",
        "Disengage audit schema for Subject-A.",
        "Deactivate audit schema for Subject-A.",
    ]
    for req in synonym_and_shape_requests:
        b = _complete_bundle()
        b["cases"][0] = _case("st-1", request_text=req, declared_trigger_label="should_trigger")
        rep = ste.evaluate_skill_trigger_audit(**b)
        assert rep["verdict"] != "routing_verified_complete", req
        assert rep["promotion_eligible"] is False, req
        assert rep["caveats"], req
        assert rep["case_audits"][0]["outcome"] != "tp", req
        assert "label_contradicts_shape_refused" in rep["refusals"], req

    # Benign controls: unnegated cue forms still trigger and complete.
    for ok_req in (
        "audit schema for Subject-A.",
        "Please audit schema for Subject-A.",
        "Can you run audit schema for Subject-A?",
    ):
        b_ok = _complete_bundle()
        b_ok["cases"][0] = _case("st-1", request_text=ok_req, declared_trigger_label="should_trigger")
        rep_ok = ste.evaluate_skill_trigger_audit(**b_ok)
        assert rep_ok["verdict"] == "routing_verified_complete", ok_req
        assert rep_ok["promotion_eligible"] is True, ok_req

