"""Core unit tests & full negative-test matrix for Strata #7 preflight plan + per-surface connect check."""

from __future__ import annotations

import copy
from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import preflight_plan as pp  # noqa: E402

AS_OF = "2026-12-26T12:00:00Z"
CHECKED = "2026-12-26T11:30:00Z"
STALE_CHECKED = "2026-12-20T00:00:00Z"
FUTURE_CHECKED = "2026-12-27T12:00:00Z"

DEFAULT_BOUNDS = {
    "cap_pct": 25,
    "context_tokens": 50_000,
    "disk_bytes": 10_000_000,
    "time_seconds": 300,
    "steps": 10,
}


def _step(sid: str, surface: str = "budget_ledger", **cost_overrides) -> dict:
    costs = {
        "cap_pct": 5,
        "context_tokens": 10_000,
        "disk_bytes": 1_000_000,
        "time_seconds": 60,
        "steps": 2,
    }
    costs.update(cost_overrides)
    return {"step_id": sid, "surface": surface, "costs": costs}


def _chk(surface_id: str, **overrides) -> dict:
    kw = dict(
        surface_id=surface_id,
        executor_version="1.2.3",
        probe_mode="offline_fixture",
        task_probe_status="pass",
        tool_probe_status="pass",
        checked_at_utc=CHECKED,
        fleet_id="fleet-gov-1",
    )
    kw.update(overrides)
    return pp.build_connect_check(**kw)


# ---------------------------------------------------------------------------
# 1. Core happy path, insufficiency, unknown cost, unprobed, reconciliation
# ---------------------------------------------------------------------------


def test_sufficient_insufficient_unknown_unprobed_and_reconciliation() -> None:
    steps = [_step("s1", "budget_ledger"), _step("s2", "capability_contracts")]
    checks = [_chk("budget_ledger"), _chk("capability_contracts")]

    # Sufficient plan proceeds!
    r_ok = pp.evaluate_preflight_plan(
        plan_id="plan-ok",
        recipe_id="recipe-a",
        surface="budget_ledger",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=steps,
        bounds=DEFAULT_BOUNDS,
        connect_checks=checks,
    )
    assert r_ok["verdict"] == "sufficient"
    assert r_ok["proceed_allowed"] is True
    assert r_ok["pre_spend_refused"] is False
    assert r_ok["spend_incurred"] is False
    assert r_ok["refusal_record"] is None
    assert r_ok["planned_totals"] == {
        "cap_pct": 10,
        "context_tokens": 20_000,
        "disk_bytes": 2_000_000,
        "time_seconds": 120,
        "steps": 4,
    }
    assert r_ok["absence_claimable"] is False
    assert all(s["version_is_claim_not_attestation"] is True for s in r_ok["surface_audits"])

    # Insufficient plan refused pre-spend with sealed refusal record!
    r_ins = pp.evaluate_preflight_plan(
        plan_id="plan-ins",
        recipe_id="recipe-a",
        surface="budget_ledger",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[_step("s1", cap_pct=20), _step("s2", cap_pct=15)],
        bounds=DEFAULT_BOUNDS,
        connect_checks=[_chk("budget_ledger")],
        declared_label="sufficient",
    )
    assert r_ins["verdict"] == "refused_insufficient"
    assert r_ins["proceed_allowed"] is False
    assert r_ins["pre_spend_refused"] is True
    assert r_ins["spend_incurred"] is False
    assert r_ins["refusal_record"] is not None
    assert r_ins["refusal_record"]["refusal_seal"].startswith("pfref:")
    assert r_ins["refusal_record"]["denominator"]["step_count"] == 2
    assert r_ins["label_contradicts_shape"] is True

    # Unknown cost (null) NEVER reads 0 and blocks sufficiency!
    r_unk = pp.evaluate_preflight_plan(
        plan_id="plan-unk",
        recipe_id="recipe-a",
        surface="budget_ledger",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[_step("s1", context_tokens=None)],
        bounds=DEFAULT_BOUNDS,
        connect_checks=[_chk("budget_ledger")],
        declared_label="clean",
    )
    assert r_unk["verdict"] == "refused_unknown_cost"
    assert r_unk["planned_totals"]["context_tokens"] is None
    assert r_unk["denominator"]["unknown_cost_cells"] == 1
    assert r_unk["proceed_allowed"] is False
    assert r_unk["label_contradicts_shape"] is True

    # Unprobed surface reads unknown, never assumed working!
    r_unp = pp.evaluate_preflight_plan(
        plan_id="plan-unp",
        recipe_id="recipe-a",
        surface="budget_ledger",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[_step("s1", "probe_certify")],
        bounds=DEFAULT_BOUNDS,
        connect_checks=[],
    )
    assert r_unp["verdict"] == "refused_surface_unprobed"
    assert r_unp["surface_audits"][0]["connect_status"] == "unknown_unprobed"
    assert r_unp["proceed_allowed"] is False

    # Plan vs actual reconciliation records variance & surfaces overrun for scorecards!
    actuals = [
        {"step_id": "s1", "costs": {"cap_pct": 8, "context_tokens": 12_000, "disk_bytes": 1_000_000, "time_seconds": 70, "steps": 2}},
        {"step_id": "s2", "costs": {"cap_pct": 5, "context_tokens": 10_000, "disk_bytes": 1_000_000, "time_seconds": 50, "steps": 2}},
    ]
    r_rec = pp.evaluate_preflight_plan(
        plan_id="plan-rec",
        recipe_id="recipe-a",
        surface="budget_ledger",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=steps,
        bounds=DEFAULT_BOUNDS,
        connect_checks=checks,
        actuals=actuals,
    )
    rc = r_rec["reconciliation"]
    assert rc is not None
    assert rc["reconciliation_status"] == "overrun"
    assert rc["variance"]["cap_pct"] == 3
    assert rc["variance"]["context_tokens"] == 2_000
    assert rc["overrun_dimensions"] == ["cap_pct", "context_tokens"]
    assert rc["feeds_scorecards"] is True
    assert rc["scorecard_signal"]["overrun_count"] == 2
    assert rc["absence_claimable"] is False


# ---------------------------------------------------------------------------
# 2. Missing / empty / null at every level
# ---------------------------------------------------------------------------


def test_missing_empty_null_never_fabricates_pass() -> None:
    r_empty = pp.evaluate_preflight_plan()
    assert r_empty["verdict"] == "incomplete"
    assert r_empty["proceed_allowed"] is False
    assert r_empty["absence_claimable"] is False

    # Empty steps list -> incomplete, never sufficient.
    r_nosteps = pp.evaluate_preflight_plan(
        plan_id="p0",
        recipe_id="r0",
        surface="budget_ledger",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[],
        bounds=DEFAULT_BOUNDS,
        connect_checks=[_chk("budget_ledger")],
        declared_label="safe",
    )
    assert r_nosteps["verdict"] == "incomplete"
    assert r_nosteps["proceed_allowed"] is False
    assert r_nosteps["label_contradicts_shape"] is True

    # Null bounds / null costs / omitted dimension -> refused_unknown_cost.
    r_nobounds = pp.evaluate_preflight_plan(
        plan_id="p1",
        recipe_id="r1",
        surface="budget_ledger",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[_step("s1")],
        bounds=None,
        connect_checks=[_chk("budget_ledger")],
    )
    assert r_nobounds["verdict"] == "refused_unknown_cost"
    assert all(d["status"] == "missing_bound" for d in r_nobounds["dimension_audits"])

    # Unsealed connect check or missing checked_at or stale probe or partial probe -> unknown, never working.
    unsealed = _chk("budget_ledger")
    del unsealed["check_seal"]
    r_unsealed = pp.evaluate_preflight_plan(
        plan_id="p-us",
        recipe_id="r1",
        surface="budget_ledger",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[_step("s1")],
        bounds=DEFAULT_BOUNDS,
        connect_checks=[unsealed],
    )
    assert r_unsealed["surface_audits"][0]["connect_status"] == "unknown_unsealed"
    assert r_unsealed["proceed_allowed"] is False

    r_stale = pp.evaluate_preflight_plan(
        plan_id="p-st",
        recipe_id="r1",
        surface="budget_ledger",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[_step("s1")],
        bounds=DEFAULT_BOUNDS,
        connect_checks=[_chk("budget_ledger", checked_at_utc=STALE_CHECKED, declared_label="connected")],
    )
    assert r_stale["surface_audits"][0]["connect_status"] == "unknown_stale_probe"
    assert r_stale["label_contradicts_shape"] is True

    r_half = pp.evaluate_preflight_plan(
        plan_id="p-half",
        recipe_id="r1",
        surface="budget_ledger",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[_step("s1")],
        bounds=DEFAULT_BOUNDS,
        connect_checks=[_chk("budget_ledger", tool_probe_status="unprobed")],
    )
    assert r_half["surface_audits"][0]["connect_status"] == "unknown_incomplete_probe"
    assert r_half["proceed_allowed"] is False

    r_fail = pp.evaluate_preflight_plan(
        plan_id="p-fail",
        recipe_id="r1",
        surface="budget_ledger",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[_step("s1")],
        bounds=DEFAULT_BOUNDS,
        connect_checks=[_chk("budget_ledger", tool_probe_status="fail", declared_label="ready")],
    )
    assert r_fail["verdict"] == "refused_surface_failed"
    assert r_fail["label_contradicts_shape"] is True


# ---------------------------------------------------------------------------
# 3. Type coercion, extreme bounds, totals abuse, and policy flips
# ---------------------------------------------------------------------------


def test_type_coercion_totals_abuse_and_policy_flips_blocked() -> None:
    # String-bools, bool-as-int, float/NaN/Infinity, negative/zero/huge bounds.
    with pytest.raises(pp.PreflightPlanFailure, match="type_error"):
        pp.validate_policy({"require_preflight": "false"})
    with pytest.raises(pp.PreflightPlanFailure, match="type_error"):
        pp.validate_policy({"allow_unknown_cost": "false"})
    with pytest.raises(pp.PreflightPlanFailure, match="type_error"):
        pp.validate_policy({"max_steps_cap": True})
    with pytest.raises(pp.PreflightPlanFailure, match="out_of_bounds"):
        pp.validate_policy({"max_steps_cap": 10**400})
    with pytest.raises(pp.PreflightPlanFailure, match="out_of_bounds"):
        pp.validate_policy({"max_tokens_cap": 0})
    with pytest.raises(pp.PreflightPlanFailure, match="out_of_bounds"):
        pp.validate_policy({"max_tokens_cap": -10})
    with pytest.raises(pp.PreflightPlanFailure, match="non_finite_json"):
        pp.strict_loads('{"x": NaN}')
    with pytest.raises(pp.PreflightPlanFailure, match="non_finite_json"):
        pp.strict_loads('{"x": Infinity}')
    with pytest.raises(pp.PreflightPlanFailure, match="duplicate_json_key"):
        pp.strict_loads('{"a": 1, "a": 2}')

    # Policy flips & unknown keys blocked.
    for bad_key in ("skip_preflight", "assume_sufficient", "ignore_unknown_cost", "ignore_unprobed", "bypass_preflight"):
        with pytest.raises(pp.PreflightPlanFailure, match="unknown_policy_key"):
            pp.validate_policy({bad_key: True})
    for field, bad_val in (
        ("require_preflight", False),
        ("allow_unknown_cost", True),
        ("allow_unprobed_surface", True),
        ("require_task_and_tool_probe", False),
        ("require_all_dimensions_bounded", False),
    ):
        with pytest.raises(pp.PreflightPlanFailure, match="policy_floor_violation"):
            pp.validate_policy({field: bad_val})
    with pytest.raises(pp.PreflightPlanFailure, match="null_policy_field"):
        pp.validate_policy({"max_steps_cap": None})

    # Totals abuse: bool/float/negative/huge costs, zero steps, duplicate step IDs, supplied totals key.
    for bad_cost in (True, 1.5, -1, 10**400, "5"):
        with pytest.raises(pp.PreflightPlanFailure):
            pp.evaluate_preflight_plan(
                plan_id="p-badc",
                recipe_id="r1",
                surface="budget_ledger",
                as_of_utc=AS_OF,
                steps=[_step("s1", context_tokens=bad_cost)],
                bounds=DEFAULT_BOUNDS,
                connect_checks=[_chk("budget_ledger")],
            )
    with pytest.raises(pp.PreflightPlanFailure, match="out_of_bounds"):
        pp.evaluate_preflight_plan(
            plan_id="p-zstep",
            recipe_id="r1",
            surface="budget_ledger",
            as_of_utc=AS_OF,
            steps=[_step("s1", steps=0)],
            bounds=DEFAULT_BOUNDS,
            connect_checks=[_chk("budget_ledger")],
        )
    with pytest.raises(pp.PreflightPlanFailure, match="duplicate_step_id"):
        pp.evaluate_preflight_plan(
            plan_id="p-dup",
            recipe_id="r1",
            surface="budget_ledger",
            as_of_utc=AS_OF,
            steps=[_step("step-1"), _step("STEP_1")],
            bounds=DEFAULT_BOUNDS,
            connect_checks=[_chk("budget_ledger")],
        )
    with pytest.raises(pp.PreflightPlanFailure, match="unknown_key"):
        s_bad = _step("s1")
        s_bad["total_costs"] = {"cap_pct": 1}
        pp.evaluate_preflight_plan(
            plan_id="p-sup",
            recipe_id="r1",
            surface="budget_ledger",
            as_of_utc=AS_OF,
            steps=[s_bad],
            bounds=DEFAULT_BOUNDS,
            connect_checks=[_chk("budget_ledger")],
        )
    # Wrong-type bound (zero / negative / bool / huge / float / NaN / Infinity).
    for bad_b in (0, -5, True, 10**400, 10.5, float("nan"), float("inf"), float("-inf")):
        with pytest.raises(pp.PreflightPlanFailure):
            b = dict(DEFAULT_BOUNDS, steps=bad_b)
            pp.evaluate_preflight_plan(
                plan_id="p-bb",
                recipe_id="r1",
                surface="budget_ledger",
                as_of_utc=AS_OF,
                steps=[_step("s1")],
                bounds=b,
                connect_checks=[_chk("budget_ledger")],
            )
    # Non-finite step cost, actual cost, digest, KG export, projections, and verify raise PreflightPlanFailure (never raw ValueError).
    for bad_nf in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(pp.PreflightPlanFailure):
            pp.evaluate_preflight_plan(
                plan_id="p-nf-step",
                recipe_id="r1",
                surface="budget_ledger",
                as_of_utc=AS_OF,
                steps=[_step("s1", context_tokens=bad_nf)],
                bounds=DEFAULT_BOUNDS,
                connect_checks=[_chk("budget_ledger")],
            )
        with pytest.raises(pp.PreflightPlanFailure):
            pp.evaluate_preflight_plan(
                plan_id="p-nf-act",
                recipe_id="r1",
                surface="budget_ledger",
                as_of_utc=AS_OF,
                steps=[_step("s1")],
                bounds=DEFAULT_BOUNDS,
                connect_checks=[_chk("budget_ledger")],
                actuals=[{"step_id": "s1", "costs": {"cap_pct": bad_nf, "context_tokens": 1, "disk_bytes": 1, "time_seconds": 1, "steps": 1}}],
            )
        with pytest.raises(pp.PreflightPlanFailure, match="non_finite_value"):
            pp.compute_recipe_digest([_step("s1", cap_pct=bad_nf)])
        base_ok = pp.evaluate_preflight_plan(
            plan_id="p-nf-rep",
            recipe_id="r1",
            surface="budget_ledger",
            as_of_utc=AS_OF,
            steps=[_step("s1")],
            bounds=DEFAULT_BOUNDS,
            connect_checks=[_chk("budget_ledger")],
        )
        nf_rep = copy.deepcopy(base_ok)
        nf_rep["planned_totals"]["cap_pct"] = bad_nf
        for fn in (
            pp.verify_preflight_receipt,
            pp.export_preflight_kg_triples,
            pp.project_to_budget_ledger_preflight,
            pp.project_to_capability_contract_preflight,
            pp.project_to_probe_certify_readiness,
        ):
            with pytest.raises(pp.PreflightPlanFailure):
                fn(nf_rep)
    # Omitted resource dimension in step -> unknown cost, never 0!
    s_omit = _step("s1")
    del s_omit["costs"]["disk_bytes"]
    r_omit = pp.evaluate_preflight_plan(
        plan_id="p-omit",
        recipe_id="r1",
        surface="budget_ledger",
        as_of_utc=AS_OF,
        steps=[s_omit],
        bounds=DEFAULT_BOUNDS,
        connect_checks=[_chk("budget_ledger")],
    )
    assert r_omit["verdict"] == "refused_unknown_cost"
    assert r_omit["planned_totals"]["disk_bytes"] is None


# ---------------------------------------------------------------------------
# 4. Forgery, replay, denominator abuse, refusal bypass, and KG cross-checks
# ---------------------------------------------------------------------------


def test_forgery_replay_denominator_abuse_and_refusal_bypass() -> None:
    steps = [_step("s1", "budget_ledger"), _step("s2", "capability_contracts")]
    checks = [_chk("budget_ledger"), _chk("capability_contracts")]
    src = dict(
        plan_id="plan-sec",
        recipe_id="recipe-sec",
        surface="budget_ledger",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=steps,
        bounds=DEFAULT_BOUNDS,
        connect_checks=checks,
    )
    rep = pp.evaluate_preflight_plan(**src)
    assert pp.verify_preflight_receipt(rep, **src)["verified"] is True
    assert pp.verify_preflight_receipt(rep)["verification_mode"] == "unverifiable_no_source_records"

    # Cross-fleet / cross-capability / future timestamp replay rejected!
    with pytest.raises(pp.PreflightPlanFailure, match="cross_fleet_replay"):
        pp.evaluate_preflight_plan(
            plan_id="p-xf",
            recipe_id="r1",
            surface="budget_ledger",
            fleet_id="fleet-other",
            as_of_utc=AS_OF,
            steps=[_step("s1")],
            bounds=DEFAULT_BOUNDS,
            connect_checks=[_chk("budget_ledger", fleet_id="fleet-gov-1")],
        )
    with pytest.raises(pp.PreflightPlanFailure, match="cross_capability_replay"):
        pp.evaluate_preflight_plan(
            plan_id="p-xc",
            recipe_id="r1",
            surface="budget_ledger",
            fleet_id="fleet-gov-1",
            capability_id="cap-a",
            as_of_utc=AS_OF,
            steps=[_step("s1")],
            bounds=DEFAULT_BOUNDS,
            connect_checks=[_chk("budget_ledger", capability_id="cap-b")],
        )
    with pytest.raises(pp.PreflightPlanFailure, match="future_timestamp"):
        pp.evaluate_preflight_plan(
            plan_id="p-fut",
            recipe_id="r1",
            surface="budget_ledger",
            fleet_id="fleet-gov-1",
            as_of_utc=AS_OF,
            steps=[_step("s1")],
            bounds=DEFAULT_BOUNDS,
            connect_checks=[_chk("budget_ledger", checked_at_utc=FUTURE_CHECKED)],
        )

    # Subset presented as fleet/whole -> contradiction flagged, fleet_wide_verified=False.
    r_scope = pp.evaluate_preflight_plan(**src, declared_scope="whole_fleet")
    assert r_scope["fleet_wide_verified"] is False
    assert "subset_presented_as_fleet_whole" in r_scope["contradictions"]

    # Missing seal on KG export raises PreflightPlanFailure, NEVER raw KeyError!
    with pytest.raises(pp.PreflightPlanFailure, match="missing_report_fields"):
        pp.export_preflight_kg_triples({"plan_id": "minimal", "verdict": "sufficient"})

    # Re-sealed summary/totals/denominator/verdict flips rejected on ALL no-source surfaces!
    for mut in (
        lambda r: r["planned_totals"].update({"cap_pct": 0}),
        lambda r: r.update({"verdict": "refused_insufficient"}),
        lambda r: r.update({"proceed_allowed": False, "pre_spend_refused": True}),
        lambda r: r["denominator"].update({"step_count": 99}),
    ):
        forged = copy.deepcopy(rep)
        mut(forged)
        forged["evaluation_seal"] = pp.compute_evaluation_seal(forged)
        for fn in (
            pp.verify_preflight_receipt,
            pp.export_preflight_kg_triples,
            pp.project_to_budget_ledger_preflight,
            pp.project_to_capability_contract_preflight,
            pp.project_to_probe_certify_readiness,
        ):
            with pytest.raises(pp.PreflightPlanFailure, match="rederivation_mismatch"):
                fn(forged)

    # Refusal bypass checks!
    auth = pp.authorize_post_preflight_execution(
        rep,
        recipe_id="recipe-sec",
        recipe_digest=rep["recipe_digest"],
        as_of_utc=AS_OF,
    )
    assert auth["authorized"] is True
    # Skipping preflight (None report) refused!
    with pytest.raises(pp.PreflightPlanFailure, match="preflight_required"):
        pp.authorize_post_preflight_execution(None, recipe_id="recipe-sec", recipe_digest=rep["recipe_digest"], as_of_utc=AS_OF)
    # Stale plan replayed for new timestamp refused!
    with pytest.raises(pp.PreflightPlanFailure, match="stale_plan_replay"):
        pp.authorize_post_preflight_execution(rep, recipe_id="recipe-sec", recipe_digest=rep["recipe_digest"], as_of_utc="2026-12-28T00:00:00Z")
    # Plan replayed for edited/different recipe refused!
    with pytest.raises(pp.PreflightPlanFailure, match="replay_mismatch"):
        pp.authorize_post_preflight_execution(rep, recipe_id="recipe-sec", recipe_digest="sha256:" + ("a" * 64), as_of_utc=AS_OF)
    # Refused plan edited after refusal to pass without re-deriving totals rejected!
    r_ref = pp.evaluate_preflight_plan(
        plan_id="plan-ref",
        recipe_id="recipe-sec",
        surface="budget_ledger",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[_step("s1", cap_pct=99)],
        bounds=DEFAULT_BOUNDS,
        connect_checks=[_chk("budget_ledger")],
    )
    edited = copy.deepcopy(r_ref)
    edited["verdict"] = "sufficient"
    edited["proceed_allowed"] = True
    edited["pre_spend_refused"] = False
    edited["refusal_record"] = None
    edited["evaluation_seal"] = pp.compute_evaluation_seal(edited)
    with pytest.raises(pp.PreflightPlanFailure, match="rederivation_mismatch"):
        pp.authorize_post_preflight_execution(edited, recipe_id="recipe-sec", recipe_digest=edited["recipe_digest"], as_of_utc=AS_OF)


def test_determinism_boundary_floor_and_card_parity() -> None:
    exact_bounds = {
        "cap_pct": 10,
        "context_tokens": 20_000,
        "disk_bytes": 2_000_000,
        "time_seconds": 120,
        "steps": 4,
    }
    s1 = _step("s1", "budget_ledger")
    s2 = _step("s2", "capability_contracts")
    c1 = _chk("budget_ledger", checked_at_utc="2026-12-26T11:59:00Z")
    c2 = _chk("capability_contracts", checked_at_utc="2026-12-26T11:59:00Z")
    pol = pp.validate_policy({"max_check_age_seconds": pp.MAX_CHECK_AGE_FLOOR})

    r_ab = pp.evaluate_preflight_plan(
        plan_id="p-det",
        recipe_id="r-det",
        recipe_digest=pp.compute_recipe_digest(sorted([s1, s2], key=lambda x: x["step_id"])),
        surface="budget_ledger",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[s1, s2],
        bounds=exact_bounds,
        connect_checks=[c1, c2],
        policy=pol,
    )
    r_ba = pp.evaluate_preflight_plan(
        plan_id="p-det",
        recipe_id="r-det",
        recipe_digest=pp.compute_recipe_digest(sorted([s2, s1], key=lambda x: x["step_id"])),
        surface="budget_ledger",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[s2, s1],
        bounds=exact_bounds,
        connect_checks=[c2, c1],
        policy=pol,
    )
    assert r_ab["verdict"] == "sufficient"
    assert r_ab["evaluation_seal"] == r_ba["evaluation_seal"]

    # Dropped actual step surfaces incomplete reconciliation, never silently within_plan.
    r_drop = pp.evaluate_preflight_plan(
        plan_id="p-drop",
        recipe_id="r-det",
        surface="budget_ledger",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[s1, s2],
        bounds=exact_bounds,
        connect_checks=[c1, c2],
        actuals=[{"step_id": "s1", "costs": s1["costs"]}],
    )
    assert r_drop["reconciliation"]["reconciliation_status"] == "incomplete"
    assert r_drop["reconciliation"]["dropped_actual_steps"] == ["s2"]

    c_a = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c_b = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c_a == c_b
    for marker in (
        "_compose.preflight_plan",
        "pre_spend_refused",
        "live_model_gateway_preflight",
        "live_mcp_connect_probe",
        "live_cloud_quota_api",
        "live_disk_statvfs_probe",
    ):
        assert marker in c_a
