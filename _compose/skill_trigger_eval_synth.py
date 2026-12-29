"""Synthetic generic-label fixture generator for Skills2 #8 skill trigger / routing eval with abstention."""

from __future__ import annotations

from typing import Any

from _compose import skill_trigger_eval as ste

AS_OF_UTC = "2026-12-29T11:00:00Z"
T_REC = "2026-12-29T10:30:00Z"


def _skill(
    skill_id: str,
    *,
    cues: list[str],
    exp_st: int = 6,
    exp_sn: int = 1,
    exp_nm: int = 1,
    skill_text: str = "Generic guidance for verifying bounded offline configuration manifests.",
) -> dict[str, Any]:
    return {
        "skill_id": skill_id,
        "trigger_cues": cues,
        "expected_should_trigger": exp_st,
        "expected_should_not": exp_sn,
        "expected_near_miss": exp_nm,
        "skill_text": skill_text,
    }


def _case(
    case_id: str,
    run_id: str,
    target_skill_id: str,
    case_class: str,
    request_text: str,
    *,
    routed_skill_id: str | None,
    top_score_bps: int,
    runner_up_score_bps: int,
    matched_cues: list[str],
    declared_trigger_label: str | None = None,
) -> dict[str, Any]:
    return ste.build_case_record(
        case_id=case_id,
        run_id=run_id,
        target_skill_id=target_skill_id,
        case_class=case_class,
        request_text=request_text,
        routed_skill_id=routed_skill_id,
        top_score_bps=top_score_bps,
        runner_up_score_bps=runner_up_score_bps,
        matched_cues=matched_cues,
        recorded_at_utc=T_REC,
        declared_trigger_label=declared_trigger_label,
    )


def _standard_cases(
    run_id: str,
    skill_id: str = "skill-alpha",
    cue: str = "audit schema",
    *,
    prefix: str = "a",
    sn_text: str = "Draft a short prose summary of meeting notes.",
    nm_text: str = "Explain schema history conceptually.",
) -> list[dict[str, Any]]:
    out = [
        _case(
            f"{prefix}-st-{i}",
            run_id,
            skill_id,
            "should_trigger",
            f"Please {cue} for Subject-{chr(64 + i)}.",
            routed_skill_id=skill_id,
            top_score_bps=8800,
            runner_up_score_bps=4200,
            matched_cues=[cue],
        )
        for i in range(1, 7)
    ]
    out.append(
        _case(
            f"{prefix}-sn-1",
            run_id,
            skill_id,
            "should_not",
            sn_text,
            routed_skill_id=None,
            top_score_bps=3200,
            runner_up_score_bps=2900,
            matched_cues=[],
        )
    )
    out.append(
        _case(
            f"{prefix}-nm-1",
            run_id,
            skill_id,
            "near_miss",
            nm_text,
            routed_skill_id=None,
            top_score_bps=5800,
            runner_up_score_bps=5200,
            matched_cues=[],
        )
    )
    return out


def make_skill_trigger_eval_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete, partial, unknown, and blocked verdicts."""
    pol = ste.validate_policy(None)
    bound_lo = ste.wilson_lower_bps(6, 6)
    pol_boundary = dict(pol, min_precision_lower_bps=bound_lo, min_recall_lower_bps=bound_lo)

    rid_a = "run-a-complete-verified"
    rid_b = "run-b-complete-boundary-floor"
    rid_c = "run-c-partial-near-miss-fp"
    rid_d = "run-d-partial-below-interval"
    rid_e = "run-e-unknown-inventory-mismatch"
    rid_f = "run-f-unknown-out-of-inventory-shape"
    rid_g = "run-g-blocked-leakage-and-near-tie"
    rid_h = "run-h-blocked-label-and-fleet-unmeasured"

    cases_c = _standard_cases(rid_c, prefix="c")
    cases_c[7] = _case(
        "c-nm-1",
        rid_c,
        "skill-alpha",
        "near_miss",
        "Explain schema history conceptually.",
        routed_skill_id="skill-alpha",
        top_score_bps=8100,
        runner_up_score_bps=4000,
        matched_cues=[],
    )

    cases_d = _standard_cases(rid_d, prefix="d")
    cases_d[5] = _case(
        "d-st-6",
        rid_d,
        "skill-alpha",
        "should_trigger",
        "Please audit schema for Subject-F.",
        routed_skill_id=None,
        top_score_bps=5500,
        runner_up_score_bps=4900,
        matched_cues=["audit schema"],
    )

    cases_e = _standard_cases(rid_e, prefix="e")[:-1]  # drop near_miss case

    cases_f = _standard_cases(rid_f, prefix="f")
    cases_f[0] = _case(
        "f-st-1",
        rid_f,
        "skill-alpha",
        "should_trigger",
        "Please inspect schema at https://docs.example.invalid/s for Subject-A.",
        routed_skill_id="skill-alpha",
        top_score_bps=8700,
        runner_up_score_bps=4100,
        matched_cues=[],
    )

    cases_g = _standard_cases(rid_g, prefix="g")
    cases_g[1] = _case(
        "g-st-2",
        rid_g,
        "skill-alpha",
        "should_trigger",
        "Please audit schema for Subject-B.",
        routed_skill_id="skill-alpha",
        top_score_bps=7600,
        runner_up_score_bps=7100,
        matched_cues=["audit schema"],
    )

    cases_h = _standard_cases(rid_h, prefix="h")
    cases_h[0] = _case(
        "h-st-1",
        rid_h,
        "skill-alpha",
        "should_trigger",
        "Please audit schema for Subject-A.",
        routed_skill_id="skill-alpha",
        top_score_bps=8800,
        runner_up_score_bps=4200,
        matched_cues=["ghost cue"],
    )

    return {
        "schema": "portal_core.skill_trigger_eval_manifest/1",
        "case_id": "Case-SkillTriggerEval-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "repo-a1",
        "notes": "Synthetic generic-label fixture for Skills2 #8 skill trigger/routing eval with abstention across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            {
                "run_id": rid_a,
                "surface": "portal_hub",
                "skill_inventory": ste.build_skill_inventory(
                    inventory_id="inv-a1",
                    run_id=rid_a,
                    recorded_at_utc=T_REC,
                    skills=[_skill("skill-alpha", cues=["audit schema"])],
                ),
                "cases": _standard_cases(rid_a, prefix="a"),
                "reference_inventory": None,
                "declared_total_skills": 1,
                "declared_scope": "all_skills",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_b,
                "surface": "portal_hub",
                "skill_inventory": ste.build_skill_inventory(
                    inventory_id="inv-b1",
                    run_id=rid_b,
                    recorded_at_utc=T_REC,
                    skills=[_skill("skill-beta", cues=["build chart"])],
                ),
                "cases": _standard_cases(
                    rid_b,
                    skill_id="skill-beta",
                    cue="build chart",
                    prefix="b",
                    nm_text="Explain chart history conceptually.",
                ),
                "reference_inventory": None,
                "declared_total_skills": 1,
                "declared_scope": "all_skills",
                "declared_label": None,
                "policy": pol_boundary,
            },
            {
                "run_id": rid_c,
                "surface": "model_gateway",
                "skill_inventory": ste.build_skill_inventory(
                    inventory_id="inv-c1",
                    run_id=rid_c,
                    recorded_at_utc=T_REC,
                    skills=[_skill("skill-alpha", cues=["audit schema"])],
                ),
                "cases": cases_c,
                "reference_inventory": None,
                "declared_total_skills": 1,
                "declared_scope": "all_skills",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_d,
                "surface": "model_gateway",
                "skill_inventory": ste.build_skill_inventory(
                    inventory_id="inv-d1",
                    run_id=rid_d,
                    recorded_at_utc=T_REC,
                    skills=[_skill("skill-alpha", cues=["audit schema"])],
                ),
                "cases": cases_d,
                "reference_inventory": None,
                "declared_total_skills": 1,
                "declared_scope": "all_skills",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_e,
                "surface": "model_gateway",
                "skill_inventory": ste.build_skill_inventory(
                    inventory_id="inv-e1",
                    run_id=rid_e,
                    recorded_at_utc=T_REC,
                    skills=[_skill("skill-alpha", cues=["audit schema"])],
                ),
                "cases": cases_e,
                "reference_inventory": None,
                "declared_total_skills": 1,
                "declared_scope": None,
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_f,
                "surface": "policy_compile",
                "skill_inventory": ste.build_skill_inventory(
                    inventory_id="inv-f1",
                    run_id=rid_f,
                    recorded_at_utc=T_REC,
                    skills=[_skill("skill-alpha", cues=["audit schema"])],
                ),
                "cases": cases_f,
                "reference_inventory": None,
                "declared_total_skills": 1,
                "declared_scope": None,
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_g,
                "surface": "policy_compile",
                "skill_inventory": ste.build_skill_inventory(
                    inventory_id="inv-g1",
                    run_id=rid_g,
                    recorded_at_utc=T_REC,
                    skills=[
                        _skill(
                            "skill-alpha",
                            cues=["audit schema"],
                            skill_text="Example prompt: please audit schema for Subject-A before replying.",
                        )
                    ],
                ),
                "cases": cases_g,
                "reference_inventory": None,
                "declared_total_skills": 1,
                "declared_scope": "all_skills",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_h,
                "surface": "policy_compile",
                "skill_inventory": ste.build_skill_inventory(
                    inventory_id="inv-h1",
                    run_id=rid_h,
                    recorded_at_utc=T_REC,
                    skills=[
                        _skill("skill-alpha", cues=["audit schema"]),
                        _skill("skill-beta", cues=["build chart"]),
                    ],
                ),
                "cases": cases_h,
                "reference_inventory": None,
                "declared_total_skills": 2,
                "declared_scope": "fleet",
                "declared_label": "clean",
                "policy": pol,
            },
        ],
    }
