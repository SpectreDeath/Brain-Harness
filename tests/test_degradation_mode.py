"""Core unit tests & full negative-test matrix for Strata #8 declared degradation mode."""

from __future__ import annotations

import copy
from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import degradation_mode as dm  # noqa: E402

AS_OF = "2026-12-27T12:00:00Z"
RECORDED = "2026-12-27T11:30:00Z"
DECLARED = "2026-12-27T11:25:00Z"
POST_HOC = "2026-12-27T11:45:00Z"
STALE_RECORDED = "2026-12-20T00:00:00Z"
FUTURE_RECORDED = "2026-12-28T12:00:00Z"

BASE_MIN_SHAPE = {
    "loop_count": 6,
    "context_tokens": 32_000,
    "verification_tier": "strict",
    "routed_experts": 8,
    "draft_budget": 4,
    "tool_surface": 10,
}


def _contract(**overrides) -> dict:
    kw = dict(
        contract_id="contract-case-a",
        min_shape=BASE_MIN_SHAPE,
        capability_id="cap-alpha",
    )
    kw.update(overrides)
    return dm.build_contract_shape(**kw)


def _decl(run_id: str = "run-1", **overrides) -> dict:
    kw = dict(
        run_id=run_id,
        mode_name="faster",
        what_reduced=["loop_count", "routed_experts"],
        expected_quality_cost={"status": "interval", "lower": 0.02, "upper": 0.08, "metric": "pass_rate_drop", "unit": "fraction"},
        selector="policy-budget-guard-v1",
        selector_kind="policy",
        declared_at_utc=DECLARED,
    )
    kw.update(overrides)
    return dm.build_degradation_declaration(**kw)


def _var(source_id: str = "var-res-1", kind: str = "residency", **overrides) -> dict:
    kw = dict(
        source_id=source_id,
        kind=kind,
        description="Dynamic residency eviction across slots",
        disclosed_at_utc=DECLARED,
        impact_bound="unknown",
    )
    kw.update(overrides)
    return dm.build_variance_source(**kw)


def _receipt(run_id: str = "run-1", **overrides) -> dict:
    kw = dict(
        run_id=run_id,
        surface="gateway_decision",
        fleet_id="fleet-gov-1",
        capability_id="cap-alpha",
        mode_label="full",
        observed_shape=dict(BASE_MIN_SHAPE),
        observed_variance_kinds=[],
        recorded_variance_sources=[],
        degradation_declaration=None,
        recorded_at_utc=RECORDED,
    )
    kw.update(overrides)
    return dm.build_run_receipt(**kw)


# ---------------------------------------------------------------------------
# 1. Core happy paths: full_clean, degraded_declared, degraded_undeclared, variance
# ---------------------------------------------------------------------------


def test_core_full_declared_undeclared_and_variance_verdicts() -> None:
    ct = _contract()
    rc_full = _receipt("run-full")
    r_full = dm.evaluate_degradation_run(receipt=rc_full, contract=ct, as_of_utc=AS_OF)
    assert r_full["verdict"] == "full_clean"
    assert r_full["is_degraded"] is False
    assert r_full["full_contract_satisfied"] is True
    assert r_full["promotion_eligible"] is True
    assert r_full["reproducibility_eligible"] is True
    assert r_full["claim_blocked"] is False
    assert r_full["absence_claimable"] is False
    assert r_full["selector_is_claim_not_attestation"] is True

    # Declared faster mode with quality cost interval & selector claim.
    reduced_shape = dict(BASE_MIN_SHAPE, loop_count=3, routed_experts=4)
    rc_fast = _receipt(
        "run-fast",
        mode_label="faster",
        observed_shape=reduced_shape,
        degradation_declaration=_decl("run-fast"),
        observed_variance_kinds=["residency"],
        recorded_variance_sources=[_var()],
    )
    r_fast = dm.evaluate_degradation_run(receipt=rc_fast, contract=ct, as_of_utc=AS_OF)
    assert r_fast["verdict"] == "degraded_declared"
    assert r_fast["is_degraded"] is True
    assert r_fast["degradation_declared"] is True
    assert r_fast["degradation_undeclared"] is False
    assert r_fast["reduced_dimensions"] == ["loop_count", "routed_experts"]
    assert r_fast["quality_cost"]["status"] == "interval"
    assert r_fast["selector_claim"] == {
        "selector": "policy-budget-guard-v1",
        "selector_kind": "policy",
        "is_claim_not_attestation": True,
    }
    assert r_fast["variance_disclosed"] is True
    assert r_fast["reproducibility_eligible"] is False
    assert r_fast["full_contract_satisfied"] is False
    assert r_fast["promotion_eligible"] is False
    assert r_fast["absence_claimable"] is False

    # Declared faster mode with explicit unknown quality cost is allowed (never coerced to 0/none).
    rc_unk_qc = _receipt(
        "run-unk-qc",
        mode_label="faster",
        observed_shape=reduced_shape,
        degradation_declaration=_decl("run-unk-qc", expected_quality_cost="unknown"),
    )
    r_unk_qc = dm.evaluate_degradation_run(receipt=rc_unk_qc, contract=ct, as_of_utc=AS_OF)
    assert r_unk_qc["verdict"] == "degraded_declared"
    assert r_unk_qc["quality_cost"]["status"] == "unknown"
    assert r_unk_qc["quality_cost"]["lower"] is None

    # Undeclared degradation detected strictly by shape (loop count / context / verification tier).
    for dim, val in (
        ("loop_count", 2),
        ("context_tokens", 8_000),
        ("verification_tier", "minimal"),
    ):
        bad_shape = dict(BASE_MIN_SHAPE, **{dim: val})
        rc_und = _receipt(f"run-und-{dim}", mode_label="full", declared_label="clean", observed_shape=bad_shape)
        r_und = dm.evaluate_degradation_run(receipt=rc_und, contract=ct, as_of_utc=AS_OF)
        assert r_und["verdict"] == "degraded_undeclared"
        assert r_und["degradation_undeclared"] is True
        assert r_und["claim_blocked"] is True
        assert r_und["full_contract_satisfied"] is False
        assert r_und["promotion_eligible"] is False
        assert r_und["label_contradicts_shape"] is True
        assert dim in r_und["reduced_dimensions"]

    # Unrecorded variance blocks reproducibility claim.
    rc_uv = _receipt("run-uv", observed_variance_kinds=["draft_acceptance"], recorded_variance_sources=[])
    r_uv = dm.evaluate_degradation_run(receipt=rc_uv, contract=ct, as_of_utc=AS_OF)
    assert r_uv["verdict"] == "reproducibility_blocked"
    assert r_uv["unrecorded_variance_present"] is True
    assert r_uv["unrecorded_variance_kinds"] == ["draft_acceptance"]
    assert r_uv["reproducibility_eligible"] is False
    assert r_uv["claim_blocked"] is True


# ---------------------------------------------------------------------------
# 2. Missing / empty / null at every level
# ---------------------------------------------------------------------------


def test_missing_empty_null_never_fabricates_pass() -> None:
    r_empty = dm.evaluate_degradation_run()
    assert r_empty["verdict"] == "incomplete"
    assert r_empty["full_contract_satisfied"] is False
    assert r_empty["promotion_eligible"] is False
    assert r_empty["reproducibility_eligible"] is False
    assert r_empty["claim_blocked"] is True
    assert r_empty["absence_claimable"] is False

    ct = _contract()
    # Missing observed_shape fields -> incomplete, never pass.
    rc_miss_shape = _receipt("run-ms", observed_shape={"loop_count": 6, "context_tokens": None, "verification_tier": "strict"})
    r_ms = dm.evaluate_degradation_run(receipt=rc_miss_shape, contract=ct, as_of_utc=AS_OF)
    assert r_ms["verdict"] == "incomplete"
    assert r_ms["claim_blocked"] is True
    assert "missing_observed_shape_context_tokens" in r_ms["reasons"]

    # Null observed_variance_kinds -> unknown, reproducibility_eligible False.
    rc_unk_var = _receipt("run-uv-null", observed_variance_kinds=None, recorded_variance_sources=[])
    r_uvn = dm.evaluate_degradation_run(receipt=rc_unk_var, contract=ct, as_of_utc=AS_OF)
    assert r_uvn["verdict"] == "unknown"
    assert r_uvn["variance_status"] == "unknown"
    assert r_uvn["reproducibility_eligible"] is False
    assert r_uvn["claim_blocked"] is True

    # Unsealed receipt / contract -> incomplete, never full_clean.
    unsealed_rc = _receipt("run-us")
    del unsealed_rc["receipt_seal"]
    r_us = dm.evaluate_degradation_run(receipt=unsealed_rc, contract=ct, as_of_utc=AS_OF)
    assert r_us["verdict"] == "incomplete"
    assert "unsealed_receipt" in r_us["reasons"]

    unsealed_ct = _contract()
    del unsealed_ct["contract_seal"]
    r_uct = dm.evaluate_degradation_run(receipt=_receipt("run-uct"), contract=unsealed_ct, as_of_utc=AS_OF)
    assert r_uct["verdict"] == "incomplete"
    assert "unsealed_contract" in r_uct["reasons"]

    # Unsealed variance source cannot disclose observed variance.
    uv = _var()
    del uv["variance_seal"]
    raw_rc = _receipt("run-uv-unsealed", observed_variance_kinds=["residency"])
    raw_rc["recorded_variance_sources"] = [uv]
    raw_rc["receipt_seal"] = dm.compute_receipt_seal(raw_rc)
    r_uvu = dm.evaluate_degradation_run(receipt=raw_rc, contract=ct, as_of_utc=AS_OF)
    assert r_uvu["verdict"] == "reproducibility_blocked"
    assert r_uvu["unrecorded_variance_present"] is True

    # Missing as_of_utc -> incomplete.
    r_no_asof = dm.evaluate_degradation_run(receipt=_receipt("run-na"), contract=ct)
    assert r_no_asof["verdict"] == "incomplete"


# ---------------------------------------------------------------------------
# 3. Type coercion, extreme bounds, non-finite values, and policy flips
# ---------------------------------------------------------------------------


def test_type_coercion_non_finite_and_policy_flips_blocked() -> None:
    # String-bools, bool-as-int, negative/zero/huge bounds, non-finite floats.
    with pytest.raises(dm.DegradationModeFailure, match="type_error"):
        dm.validate_policy({"hide_degradation": "false"})
    with pytest.raises(dm.DegradationModeFailure, match="type_error"):
        dm.validate_policy({"allow_silent_degrade": "false"})
    with pytest.raises(dm.DegradationModeFailure, match="type_error"):
        dm.validate_policy({"trust_mode_label": "false"})
    with pytest.raises(dm.DegradationModeFailure, match="type_error"):
        dm.validate_policy({"min_contract_loop_count": True})
    with pytest.raises(dm.DegradationModeFailure, match="out_of_bounds"):
        dm.validate_policy({"min_contract_loop_count": 0})
    with pytest.raises(dm.DegradationModeFailure, match="out_of_bounds"):
        dm.validate_policy({"min_contract_loop_count": -3})
    with pytest.raises(dm.DegradationModeFailure, match="out_of_bounds"):
        dm.validate_policy({"max_record_age_seconds": 10**400})
    with pytest.raises(dm.DegradationModeFailure, match="null_policy_field"):
        dm.validate_policy({"max_record_age_seconds": None})

    # Policy flips explicitly blocked.
    for flip in (
        ("hide_degradation", True),
        ("allow_silent_degrade", True),
        ("trust_mode_label", True),
        ("require_declaration_for_degradation", False),
        ("allow_degraded_in_full_contract", True),
        ("require_variance_disclosure", False),
        ("require_nonzero_quality_cost_or_unknown", False),
    ):
        with pytest.raises(dm.DegradationModeFailure, match="policy_floor_violation"):
            dm.validate_policy({flip[0]: flip[1]})

    # Unknown policy key blocked.
    for bad_k in ("skip_degradation_check", "silent_mode", "override_verdict"):
        with pytest.raises(dm.DegradationModeFailure, match="unknown_policy_key"):
            dm.validate_policy({bad_k: True})

    # Non-finite JSON and Python floats blocked (never raw ValueError).
    with pytest.raises(dm.DegradationModeFailure, match="non_finite_json"):
        dm.strict_loads('{"x": NaN}')
    with pytest.raises(dm.DegradationModeFailure, match="non_finite_json"):
        dm.strict_loads('{"x": Infinity}')
    with pytest.raises(dm.DegradationModeFailure, match="duplicate_json_key"):
        dm.strict_loads('{"a": 1, "a": 2}')

    for bad_nf in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(dm.DegradationModeFailure, match="non_finite_value"):
            dm.build_degradation_declaration(
                run_id="r1",
                mode_name="faster",
                what_reduced=["loop_count"],
                expected_quality_cost={"status": "interval", "lower": bad_nf, "upper": 0.1, "metric": "drop", "unit": "fraction"},
                selector="sel-1",
                selector_kind="policy",
                declared_at_utc=DECLARED,
            )

    # Wrong-type timestamp / id / shape values.
    with pytest.raises(dm.DegradationModeFailure, match="invalid_timestamp"):
        _receipt("r1", recorded_at_utc=123456)
    with pytest.raises(dm.DegradationModeFailure, match="invalid_identifier"):
        _receipt("bad id with spaces")
    with pytest.raises(dm.DegradationModeFailure, match="type_error"):
        _receipt("r1", observed_shape=dict(BASE_MIN_SHAPE, loop_count=True))
    with pytest.raises(dm.DegradationModeFailure, match="out_of_bounds"):
        _receipt("r1", observed_shape=dict(BASE_MIN_SHAPE, loop_count=10**400))
    with pytest.raises(dm.DegradationModeFailure, match="out_of_bounds"):
        _receipt("r1", observed_shape=dict(BASE_MIN_SHAPE, context_tokens=-1))


# ---------------------------------------------------------------------------
# 4. Declaration abuse, label trust, forgery/replay, denominator & gate abuse
# ---------------------------------------------------------------------------


def test_declaration_abuse_label_trust_and_forgery_replay() -> None:
    ct = _contract()
    reduced_shape = dict(BASE_MIN_SHAPE, loop_count=2)

    # Mode named without what_reduced -> degraded_undeclared, claim_blocked.
    rc_no_what = _receipt(
        "run-nw",
        mode_label="faster",
        observed_shape=reduced_shape,
        degradation_declaration=_decl("run-nw", what_reduced=[]),
    )
    r_nw = dm.evaluate_degradation_run(receipt=rc_no_what, contract=ct, as_of_utc=AS_OF)
    assert r_nw["verdict"] == "degraded_undeclared"
    assert r_nw["declaration_status"] == "invalid_missing_what_reduced"
    assert r_nw["claim_blocked"] is True

    # Quality cost 0 / "none" claimed for degradation -> degraded_undeclared, contradiction named.
    for qc_zero in ("none", {"status": "interval", "lower": 0, "upper": 0, "metric": "drop", "unit": "fraction"}):
        rc_z = _receipt(
            "run-z",
            mode_label="faster",
            observed_shape=reduced_shape,
            degradation_declaration=_decl("run-z", what_reduced=["loop_count"], expected_quality_cost=qc_zero),
        )
        r_z = dm.evaluate_degradation_run(receipt=rc_z, contract=ct, as_of_utc=AS_OF)
        assert r_z["verdict"] == "degraded_undeclared"
        assert r_z["declaration_status"] == "invalid_zero_quality_cost"
        assert "declaration_claims_zero_quality_cost_for_degradation" in r_z["contradictions"]
        assert r_z["claim_blocked"] is True

    # Degradation hidden in unknown keys blocked at every level.
    bad_rc = _receipt("run-hid")
    bad_rc["hidden_degrade"] = True
    with pytest.raises(dm.DegradationModeFailure, match="unknown_key"):
        dm.evaluate_degradation_run(receipt=bad_rc, contract=ct, as_of_utc=AS_OF)
    bad_decl = _decl("run-hid2")
    bad_decl["silent_skip"] = ["verification_tier"]
    bad_decl["declaration_seal"] = dm.compute_declaration_seal(bad_decl)
    bad_rc2 = dict(_receipt("run-hid2"), degradation_declaration=bad_decl)
    with pytest.raises(dm.DegradationModeFailure, match="forged_receipt_seal"):
        dm.evaluate_degradation_run(receipt=bad_rc2, contract=ct, as_of_utc=AS_OF)
    bad_rc2["receipt_seal"] = dm.compute_receipt_seal(bad_rc2)
    with pytest.raises(dm.DegradationModeFailure, match="unknown_key"):
        dm.evaluate_degradation_run(receipt=bad_rc2, contract=ct, as_of_utc=AS_OF)

    # Post-hoc declaration timestamp after receipt -> caught & blocked.
    rc_ph = _receipt(
        "run-ph",
        mode_label="faster",
        observed_shape=reduced_shape,
        degradation_declaration=_decl("run-ph", what_reduced=["loop_count"], declared_at_utc=POST_HOC),
    )
    r_ph = dm.evaluate_degradation_run(receipt=rc_ph, contract=ct, as_of_utc=AS_OF)
    assert r_ph["verdict"] == "degraded_undeclared"
    assert r_ph["declaration_status"] == "invalid_post_hoc"
    assert "post_hoc_declaration_added_after_receipt" in r_ph["contradictions"]

    # Post-hoc declaration added after original verdict caught by source re-derivation.
    rc_orig = _receipt("run-re", mode_label="full", observed_shape=reduced_shape, degradation_declaration=None)
    r_orig = dm.evaluate_degradation_run(receipt=rc_orig, contract=ct, as_of_utc=AS_OF)
    assert r_orig["verdict"] == "degraded_undeclared"
    rc_patched = _receipt(
        "run-re",
        mode_label="faster",
        observed_shape=reduced_shape,
        degradation_declaration=_decl("run-re", what_reduced=["loop_count"]),
    )
    with pytest.raises(dm.DegradationModeFailure, match="rederivation_mismatch"):
        dm.verify_degradation_evaluation(r_orig, receipt=rc_patched, contract=ct, as_of_utc=AS_OF)

    # Favourable labels ("full", "verified", "safe", "latest", "clean") cannot hide reduced shape.
    for lbl in ("clean", "verified", "full", "latest", "safe"):
        rc_lbl = _receipt("run-lbl", mode_label="full", declared_label=lbl, observed_shape=reduced_shape)
        r_lbl = dm.evaluate_degradation_run(receipt=rc_lbl, contract=ct, as_of_utc=AS_OF)
        assert r_lbl["verdict"] == "degraded_undeclared"
        assert r_lbl["label_contradicts_shape"] is True

    # Cross-surface / cross-fleet / cross-capability / cross-run / stale / future replay rejected.
    with pytest.raises(dm.DegradationModeFailure, match="cross_surface_replay"):
        dm.evaluate_degradation_run(receipt=_receipt("r-xs", surface="gateway_decision"), contract=ct, as_of_utc=AS_OF, surface="evidence_packet")
    with pytest.raises(dm.DegradationModeFailure, match="cross_fleet_replay"):
        dm.evaluate_degradation_run(receipt=_receipt("r-xf", fleet_id="fleet-a"), contract=ct, as_of_utc=AS_OF, fleet_id="fleet-b")
    with pytest.raises(dm.DegradationModeFailure, match="cross_capability_replay"):
        dm.evaluate_degradation_run(receipt=_receipt("r-xc", capability_id="cap-other"), contract=ct, as_of_utc=AS_OF)
    with pytest.raises(dm.DegradationModeFailure, match="cross_run_replay"):
        dm.evaluate_degradation_run(
            receipt=_receipt("r-xr", mode_label="faster", observed_shape=reduced_shape, degradation_declaration=_decl("r-other")),
            contract=ct,
            as_of_utc=AS_OF,
        )
    with pytest.raises(dm.DegradationModeFailure, match="future_timestamp"):
        dm.evaluate_degradation_run(receipt=_receipt("r-fut", recorded_at_utc=FUTURE_RECORDED), contract=ct, as_of_utc=AS_OF)

    r_stale = dm.evaluate_degradation_run(receipt=_receipt("r-st", recorded_at_utc=STALE_RECORDED), contract=ct, as_of_utc=AS_OF)
    assert r_stale["verdict"] == "stale_record"
    assert r_stale["claim_blocked"] is True

    # Post-seal edits & re-sealed verdict flips rejected on ALL no-source surfaces!
    r_clean = dm.evaluate_degradation_run(receipt=_receipt("r-clean"), contract=ct, as_of_utc=AS_OF)
    assert dm.verify_degradation_evaluation(r_clean)["verification_mode"] == "unverifiable_no_source_records"
    with pytest.raises(dm.DegradationModeFailure, match="replay_mismatch"):
        dm.verify_degradation_evaluation(r_clean, surface="capability_scorecard")
    assert dm.verify_degradation_evaluation(r_clean, receipt=_receipt("r-clean"), contract=ct, as_of_utc=AS_OF)["verified"] is True

    for mut in (
        lambda r: r.update({"verdict": "degraded_declared"}),
        lambda r: r.update({"is_degraded": True}),
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r["quality_cost"].update({"upper": 0.99}),
        lambda r: r.update({"reduced_dimensions": ["loop_count"]}),
    ):
        forged = copy.deepcopy(r_clean)
        mut(forged)
        forged["evaluation_seal"] = dm.compute_evaluation_seal(forged)
        for fn in (
            dm.verify_degradation_evaluation,
            dm.export_degradation_kg_triples,
            dm.project_to_gateway_decision,
            dm.project_to_capability_scorecard,
            dm.project_to_evidence_packet,
            dm.gate_promotion,
        ):
            with pytest.raises(dm.DegradationModeFailure):
                fn(forged)


def test_gate_abuse_duplicate_receipt_conflict_and_denominator_honesty() -> None:
    ct_strict = _contract()
    ct_allow = _contract(
        contract_id="contract-allow-faster",
        allow_degraded_modes={"allowed_modes": ["faster"], "allowed_reductions": ["loop_count", "routed_experts"]},
    )
    reduced_shape = dict(BASE_MIN_SHAPE, loop_count=3, routed_experts=4)
    rc_deg = _receipt(
        "run-dup",
        mode_label="faster",
        observed_shape=reduced_shape,
        degradation_declaration=_decl("run-dup"),
    )
    rc_full = _receipt("run-dup", mode_label="full", observed_shape=dict(BASE_MIN_SHAPE))

    # Degraded run cannot pass full contract or promotion gate even when allowance exists!
    r_deg_strict = dm.evaluate_degradation_run(receipt=rc_deg, contract=ct_strict, as_of_utc=AS_OF)
    r_deg_allow = dm.evaluate_degradation_run(receipt=rc_deg, contract=ct_allow, as_of_utc=AS_OF)
    assert r_deg_strict["degradation_allowance_used"] is False
    assert r_deg_allow["degradation_allowance_used"] is True
    assert dm.gate_promotion(r_deg_strict, require_full_contract=True)["promotion_allowed"] is False
    assert dm.gate_promotion(r_deg_allow, require_full_contract=True)["promotion_allowed"] is False
    assert dm.gate_promotion(r_deg_allow, require_full_contract=False)["promotion_allowed"] is True
    assert dm.gate_promotion(r_deg_strict, require_full_contract=False)["promotion_allowed"] is False
    assert dm.project_to_evidence_packet(r_deg_allow)["can_satisfy_full_claim"] is False
    assert dm.project_to_capability_scorecard(r_deg_allow)["promotion_eligible"] is False

    # Duplicate receipts for same run_id (one degraded, one full) -> conflict_duplicate_receipt!
    batch = dm.evaluate_degradation_batch(
        entries=[
            {"receipt": rc_deg, "contract": ct_strict},
            {"receipt": rc_full, "contract": ct_strict},
        ],
        as_of_utc=AS_OF,
        declared_scope="whole_fleet",
    )
    assert batch["total_receipts"] == 2
    assert batch["distinct_run_count"] == 1
    assert batch["verdict_counts"]["conflict_duplicate_receipt"] == 1
    assert batch["raw_verdict_counts"]["conflict_duplicate_receipt"] == 2
    assert batch["fleet_wide_verified"] is False
    assert "subset_presented_as_fleet_whole" in batch["contradictions"]
    assert all(e["claim_blocked"] is True and e["promotion_eligible"] is False for e in batch["evaluations"])
    assert batch["absence_claimable"] is False

    # Identical duplicates do not inflate distinct_run_count or verdict_counts.
    dup_id_batch = dm.evaluate_degradation_batch(
        entries=[
            {"receipt": rc_full, "contract": ct_strict},
            {"receipt": rc_full, "contract": ct_strict},
        ],
        as_of_utc=AS_OF,
    )
    assert dup_id_batch["total_receipts"] == 2
    assert dup_id_batch["distinct_run_count"] == 1
    assert dup_id_batch["duplicate_receipt_count"] == 1
    assert dup_id_batch["verdict_counts"]["full_clean"] == 1
    assert dup_id_batch["raw_verdict_counts"]["full_clean"] == 2
    assert any(c.startswith("duplicate_identical_receipt:") for c in dup_id_batch["conflicts"])


def test_strata8_item0_residuals_closed() -> None:
    ct = _contract()
    # 1. Weak contract below policy mins or tier none or omitted optional dimensions never reads full_clean / promotable.
    weak_ct = dm.build_contract_shape(
        contract_id="weak-ct",
        min_shape={"loop_count": 1, "context_tokens": 100, "verification_tier": "none", "routed_experts": 1, "draft_budget": 1, "tool_surface": 1},
        capability_id="cap-alpha",
    )
    pol_strong = dm.validate_policy({"min_contract_loop_count": 6, "min_contract_context_tokens": 32_000})
    r_weak = dm.evaluate_degradation_run(
        receipt=_receipt("run-weak", observed_shape={"loop_count": 1, "context_tokens": 100, "verification_tier": "none", "routed_experts": 1, "draft_budget": 1, "tool_surface": 1}),
        contract=weak_ct,
        as_of_utc=AS_OF,
        policy=pol_strong,
    )
    assert r_weak["verdict"] == "incomplete"
    assert r_weak["promotion_eligible"] is False
    assert r_weak["full_contract_satisfied"] is False
    assert "weak_contract_below_policy_floor" in r_weak["contradictions"]
    assert "contract_below_policy_floor_loop_count" in r_weak["reasons"]
    assert "contract_below_policy_floor_context_tokens" in r_weak["reasons"]
    assert "contract_verification_tier_none" in r_weak["reasons"]

    # Omitted optional contract dimensions read incomplete, never full_clean.
    omit_opt_ct = dm.build_contract_shape(
        contract_id="omit-opt",
        min_shape={"loop_count": 6, "context_tokens": 32_000, "verification_tier": "strict"},
        capability_id="cap-alpha",
    )
    r_omit_opt = dm.evaluate_degradation_run(
        receipt=_receipt("run-omit-opt", observed_shape={"loop_count": 6, "context_tokens": 32_000, "verification_tier": "strict", "routed_experts": 0, "draft_budget": 0, "tool_surface": 0}),
        contract=omit_opt_ct,
        as_of_utc=AS_OF,
    )
    assert r_omit_opt["verdict"] == "incomplete"
    assert r_omit_opt["promotion_eligible"] is False
    assert "missing_contract_optional_routed_experts" in r_omit_opt["reasons"]

    # 2. observed_variance_kinds: null + one recorded source MUST read unknown/blocked (never full_clean).
    r_null_var_with_src = dm.evaluate_degradation_run(
        receipt=_receipt("run-nv-src", observed_variance_kinds=None, recorded_variance_sources=[_var()]),
        contract=ct,
        as_of_utc=AS_OF,
    )
    assert r_null_var_with_src["verdict"] == "unknown"
    assert r_null_var_with_src["variance_status"] == "unknown"
    assert r_null_var_with_src["promotion_eligible"] is False
    assert r_null_var_with_src["claim_blocked"] is True

    # Post-receipt variance disclosure blocked; future-dated variance raises future_timestamp.
    rc_post_var = _receipt(
        "run-post-var",
        observed_variance_kinds=["residency"],
        recorded_variance_sources=[_var(disclosed_at_utc=POST_HOC)],
    )
    r_post_var = dm.evaluate_degradation_run(receipt=rc_post_var, contract=ct, as_of_utc=AS_OF)
    assert r_post_var["verdict"] == "reproducibility_blocked"
    assert r_post_var["promotion_eligible"] is False
    assert "post_hoc_variance_disclosure_after_receipt" in r_post_var["contradictions"]

    rc_fut_var = _receipt(
        "run-fut-var",
        observed_variance_kinds=["residency"],
        recorded_variance_sources=[_var(disclosed_at_utc=FUTURE_RECORDED)],
    )
    with pytest.raises(dm.DegradationModeFailure, match="future_timestamp"):
        dm.evaluate_degradation_run(receipt=rc_fut_var, contract=ct, as_of_utc=AS_OF)

    # 3. No-source re-seal forgery: forged selector_claim, dropped contradictions/reasons, unknown report key all reject!
    r_fast = dm.evaluate_degradation_run(
        receipt=_receipt(
            "run-f-sel",
            mode_label="full",
            declared_label="clean",
            observed_shape=dict(BASE_MIN_SHAPE, loop_count=3, routed_experts=4),
            degradation_declaration=_decl("run-f-sel"),
        ),
        contract=ct,
        as_of_utc=AS_OF,
    )
    for mut in (
        lambda r: r.update({"selector_claim": {"selector": "operator-x", "selector_kind": "operator", "is_claim_not_attestation": True}}),
        lambda r: r.update({"contradictions": [], "label_contradicts_shape": False}),
        lambda r: r.update({"reasons": ["fabricated_reason"]}),
        lambda r: r.update({"hide_degradation": True}),
    ):
        forged = copy.deepcopy(r_fast)
        mut(forged)
        forged["evaluation_seal"] = dm.compute_evaluation_seal(forged)
        for fn in (
            dm.verify_degradation_evaluation,
            dm.export_degradation_kg_triples,
            dm.project_to_gateway_decision,
            dm.project_to_capability_scorecard,
            dm.project_to_evidence_packet,
            dm.gate_promotion,
        ):
            with pytest.raises(dm.DegradationModeFailure):
                fn(forged)

    # Dropping a real reason on degraded_undeclared must also reject on all no-source surfaces.
    r_und = dm.evaluate_degradation_run(
        receipt=_receipt("run-drop-r", mode_label="full", observed_shape=dict(BASE_MIN_SHAPE, loop_count=2)),
        contract=ct,
        as_of_utc=AS_OF,
    )
    assert r_und["reasons"]
    forged_drop_r = copy.deepcopy(r_und)
    forged_drop_r["reasons"] = []
    forged_drop_r["evaluation_seal"] = dm.compute_evaluation_seal(forged_drop_r)
    with pytest.raises(dm.DegradationModeFailure, match="rederivation_mismatch"):
        dm.export_degradation_kg_triples(forged_drop_r)

    # 4. Minor residuals: invalid mode_name ("banana"/"full"), tiny 1e-9 quality cost, null receipt capability_id.
    for bad_mode in ("banana", "full", "unknown"):
        with pytest.raises(dm.DegradationModeFailure, match="invalid_mode_name"):
            _decl("run-bm", mode_name=bad_mode)
    rc_tiny_qc = _receipt(
        "run-tqc",
        mode_label="faster",
        observed_shape=dict(BASE_MIN_SHAPE, loop_count=3, routed_experts=4),
        degradation_declaration=_decl(
            "run-tqc",
            expected_quality_cost={"status": "interval", "lower": 0.0, "upper": 1e-9, "metric": "drop", "unit": "fraction"},
        ),
    )
    r_tqc = dm.evaluate_degradation_run(receipt=rc_tiny_qc, contract=ct, as_of_utc=AS_OF)
    assert r_tqc["verdict"] == "degraded_undeclared"
    assert r_tqc["declaration_status"] == "invalid_zero_quality_cost"

    r_null_cap = dm.evaluate_degradation_run(
        receipt=_receipt("run-nc", capability_id=None),
        contract=ct,
        as_of_utc=AS_OF,
    )
    assert r_null_cap["verdict"] == "incomplete"
    assert r_null_cap["promotion_eligible"] is False
    assert "missing_receipt_capability_id" in r_null_cap["reasons"]


def test_determinism_boundary_floor_and_card_parity() -> None:
    ct = _contract()
    v1 = _var("var-1", "residency")
    v2 = _var("var-2", "adaptation")
    pol = dm.validate_policy({"max_record_age_seconds": dm.MAX_RECORD_AGE_FLOOR})
    boundary_rec = "2026-12-27T11:59:00Z"  # exactly 60s old == MAX_RECORD_AGE_FLOOR

    rc_ab = _receipt(
        "run-det",
        observed_variance_kinds=["residency", "adaptation"],
        recorded_variance_sources=[v1, v2],
        recorded_at_utc=boundary_rec,
    )
    rc_ba = _receipt(
        "run-det",
        observed_variance_kinds=["adaptation", "residency"],
        recorded_variance_sources=[v2, v1],
        recorded_at_utc=boundary_rec,
    )
    r_ab = dm.evaluate_degradation_run(receipt=rc_ab, contract=ct, as_of_utc=AS_OF, policy=pol)
    r_ba = dm.evaluate_degradation_run(receipt=rc_ba, contract=ct, as_of_utc=AS_OF, policy=pol)
    assert r_ab["verdict"] == "full_clean"
    assert r_ab["reproducibility_eligible"] is False
    assert r_ab["evaluation_seal"] == r_ba["evaluation_seal"]

    c_a = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c_b = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c_a == c_b
    for marker in (
        "_compose.degradation_mode",
        "degraded_undeclared",
        "live_model_gateway_faster_mode",
        "live_kv_expert_residency_probe",
        "live_draft_acceptance_telemetry",
    ):
        assert marker in c_a
