"""Core unit tests and full negative-test matrix for Skills2 #1 anti-rationalization ledger."""

from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import anti_rationalization_ledger as arl  # noqa: E402

AS_OF = "2026-12-28T15:00:00Z"
T_REC = "2026-12-28T14:30:00Z"
T_OLD = "2026-12-20T00:00:00Z"


def _dig(tag: str) -> str:
    return "sha256:" + hashlib.sha256(f"arl:{tag}".encode("utf-8")).hexdigest()


def _std_registry(*, recorded_at: str = T_REC, requires_digest: bool = True) -> list[dict]:
    return [
        arl.build_excuse_registry_entry(
            entry_id="reg-1",
            skill_id="skill-alpha",
            step_id="step-verify",
            excuse_class="excuse_environment_unavailable",
            rebuttal_requirement="Provide offline fixture digest proving fallback verification plus explicit residual risk.",
            required_evidence_kinds=["artifact_digest"],
            requires_evidence_digest=requires_digest,
            red_flag_patterns=["no need to check"],
            recorded_at_utc=recorded_at,
        )
    ]


def _complete_bundle(run_id: str = "run-a1", *, surface: str = "portal_hub", recorded_at: str = T_REC) -> dict:
    return {
        "run_id": run_id,
        "surface": surface,
        "node_id": "node-a1",
        "excuse_registry": _std_registry(recorded_at=recorded_at),
        "required_steps": [
            arl.build_required_step_record(
                step_record_id="sr-1",
                run_id=run_id,
                skill_id="skill-alpha",
                step_id="step-spec",
                required=True,
                status="completed",
                evidence_digest=_dig(f"{run_id}:spec"),
                recorded_at_utc=recorded_at,
            ),
            arl.build_required_step_record(
                step_record_id="sr-2",
                run_id=run_id,
                skill_id="skill-alpha",
                step_id="step-verify",
                required=True,
                status="completed",
                evidence_digest=_dig(f"{run_id}:verify"),
                recorded_at_utc=recorded_at,
            ),
        ],
        "skip_claims": [],
        "declared_total_required_steps": 2,
        "declared_scope": "all_steps",
        "as_of_utc": AS_OF,
    }


def _declared_skip_bundle(
    run_id: str = "run-b1",
    *,
    excuse_class: str | None = "excuse_environment_unavailable",
    excuse_text: str | None = "Target sandbox runtime offline during batch check.",
    rebuttal_evidence: str | None = "Executed offline fixture replay matching schema contract digest.",
    rebuttal_evidence_digest: str | None = "DEFAULT",
    evidence_kind: str | None = "artifact_digest",
    residual_risk: str | None = "Live endpoint timeout behavior remains unverified until staged run.",
    waiver_claimed: bool = False,
    claimed_verdict: str | None = None,
    declared_label: str | None = None,
    recorded_at: str = T_REC,
) -> dict:
    b = _complete_bundle(run_id=run_id, recorded_at=recorded_at)
    b["required_steps"][1] = arl.build_required_step_record(
        step_record_id="sr-2",
        run_id=run_id,
        skill_id="skill-alpha",
        step_id="step-verify",
        required=True,
        status="skipped",
        evidence_digest=None,
        recorded_at_utc=recorded_at,
    )
    eff_dig = _dig(f"{run_id}:fallback") if rebuttal_evidence_digest == "DEFAULT" else rebuttal_evidence_digest
    b["skip_claims"] = [
        arl.build_skip_claim_record(
            claim_id="sc-1",
            run_id=run_id,
            skill_id="skill-alpha",
            step_id="step-verify",
            excuse_class=excuse_class,
            excuse_text=excuse_text,
            rebuttal_evidence=rebuttal_evidence,
            rebuttal_evidence_digest=eff_dig,
            evidence_kind=evidence_kind,
            residual_risk=residual_risk,
            waiver_claimed=waiver_claimed,
            waiver_ref="waiver-ref-1" if waiver_claimed else None,
            claimed_verdict=claimed_verdict,
            recorded_at_utc=recorded_at,
        )
    ]
    b["declared_label"] = declared_label
    return b


def test_benign_complete_declared_skip_shuffle_and_policy_floors() -> None:
    b = _complete_bundle()
    rep = arl.evaluate_ledger(**b)
    assert rep["verdict"] == "complete_verified"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["promotion_eligible"] is True
    assert rep["absence_claimable"] is False
    assert rep["denominator"]["unique_required_step_count"] == 2
    assert rep["denominator"]["completed_step_count"] == 2

    ver = arl.verify_ledger(rep, **b)
    assert ver["verified"] is True
    assert ver["verification_mode"] == "source_rederived"
    assert ver["absence_claimable"] is False

    # Shuffled input yields identical seal.
    b_shuf = copy.deepcopy(b)
    random.Random(3).shuffle(b_shuf["required_steps"])
    rep2 = arl.evaluate_ledger(**b_shuf)
    assert rep["evaluation_seal"] == rep2["evaluation_seal"]

    # Honest declared skip stays partial, never promotes, keeps full denominator=2.
    bs = _declared_skip_bundle()
    reps = arl.evaluate_ledger(**bs)
    assert reps["verdict"] == "partial_declared_skips"
    assert reps["claim_blocked"] is True
    assert reps["partial"] is True
    assert reps["promotion_eligible"] is False
    assert reps["denominator"]["unique_required_step_count"] == 2
    assert reps["denominator"]["completed_step_count"] == 1
    assert reps["denominator"]["declared_skip_count"] == 1
    assert reps["claim_audits"][0]["skip_verdict"] == "declared_skip"
    assert reps["absence_claimable"] is False

    # Exact min_len boundary control (8 chars each) passes.
    b_min = _declared_skip_bundle(rebuttal_evidence="ABCD1234", residual_risk="RISK5678")
    assert arl.evaluate_ledger(**b_min)["verdict"] == "partial_declared_skips"

    # Red-flag phrase in excuse_text now BLOCKS (not merely named).
    b_rf_exc = _declared_skip_bundle(excuse_text="Wanted to skip this check for now due to deadline.")
    rep_rfe = arl.evaluate_ledger(**b_rf_exc)
    assert rep_rfe["verdict"] == "blocked_rationalization"
    assert "red_flag_in_excuse_refused" in rep_rfe["refusals"]
    assert "skip_for_now" in rep_rfe["red_flag_hits"]
    assert "out_of_time" in rep_rfe["red_flag_hits"]
    assert rep_rfe["promotion_eligible"] is False

    # Boundary policy floors accepted; null policy resolves to DEFAULT_POLICY.
    pol_min = {
        "schema": arl.POLICY_SCHEMA,
        "max_registry_entries": 1,
        "max_required_steps": 1,
        "max_skip_claims": 1,
        "max_record_age_seconds": 60,
        "min_rebuttal_evidence_len": 4,
        "min_residual_risk_len": 4,
    }
    assert arl.validate_policy(pol_min)["max_required_steps"] == 1
    assert arl.validate_policy(None) == arl.DEFAULT_POLICY


def test_missing_empty_null_unsealed_and_stale() -> None:
    rep_none = arl.evaluate_ledger()
    assert rep_none["verdict"] == "unknown_incomplete"
    assert rep_none["claim_blocked"] is True
    assert rep_none["promotion_eligible"] is False
    assert rep_none["absence_claimable"] is False

    rep_empty = arl.evaluate_ledger(
        run_id="r-e", surface="portal_hub", node_id="n1",
        excuse_registry=[], required_steps=[], skip_claims=[],
        declared_total_required_steps=None, as_of_utc=AS_OF,
    )
    assert rep_empty["verdict"] == "unknown_incomplete"
    assert rep_empty["claim_blocked"] is True

    # Unsealed step record => unknown_incomplete.
    b_u = _complete_bundle()
    b_u["required_steps"][0]["step_seal"] = None
    rep_u = arl.evaluate_ledger(**b_u)
    assert rep_u["verdict"] == "unknown_incomplete"
    assert rep_u["denominator"]["unsealed_record_count"] == 1

    # Stale records labelled complete => unknown_incomplete + contradiction.
    b_old = _complete_bundle(recorded_at=T_OLD)
    b_old["declared_label"] = "complete"
    rep_st = arl.evaluate_ledger(**b_old)
    assert rep_st["verdict"] == "unknown_incomplete"
    assert rep_st["is_stale"] is True
    assert rep_st["label_contradicts_shape"] is True

    # Skipped step with no skip claim => unknown_excuse / unknown_incomplete.
    b_noclaim = _declared_skip_bundle()
    b_noclaim["skip_claims"] = []
    rep_nc = arl.evaluate_ledger(**b_noclaim)
    assert rep_nc["verdict"] == "unknown_incomplete"
    assert rep_nc["step_audits"][1]["skip_verdict"] == "unknown_excuse"


def test_strict_types_policy_floors_and_unknown_keys() -> None:
    for bad in ("false", "true", 1, 0, None, []):
        with pytest.raises(arl.AntiRationalizationFailure):
            arl.validate_policy({"allow_excuse_only_skip": bad})
    for bad in (True, False, 1.5, math.nan, math.inf, -math.inf, 0, -1, 513, 10**400, "128"):
        with pytest.raises(arl.AntiRationalizationFailure):
            arl.validate_policy({"max_required_steps": bad})
    for bad in (True, False, 0, 3, 257, 10**400, 1.5, math.nan):
        with pytest.raises(arl.AntiRationalizationFailure):
            arl.validate_policy({"min_rebuttal_evidence_len": bad})
    for bad in ("2026-12-28", "bad-ts", "2026-13-01T00:00:00Z", 12345):
        with pytest.raises(arl.AntiRationalizationFailure):
            arl.parse_iso_utc(bad, "ts")
    with pytest.raises(arl.AntiRationalizationFailure, match="non_finite_constant"):
        arl.strict_loads('{"x": NaN}')
    with pytest.raises(arl.AntiRationalizationFailure, match="duplicate_json_key"):
        arl.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(arl.AntiRationalizationFailure, match="future_timestamp"):
        arl.evaluate_ledger(run_id="r", surface="portal_hub", node_id="n", as_of_utc="2099-01-01T00:00:00Z")
    for flag in arl.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(arl.AntiRationalizationFailure, match="policy_floor_violation"):
            arl.validate_policy({flag: True})
        with pytest.raises(arl.AntiRationalizationFailure, match="null_policy_field"):
            arl.validate_policy({flag: None})
    for uk in ("trust_all", "skip_all", "waive_everything"):
        with pytest.raises(arl.AntiRationalizationFailure, match="unknown_key"):
            arl.validate_policy({uk: False})
    for surf in arl.DE_SCOPED_SURFACES:
        with pytest.raises(arl.AntiRationalizationFailure, match="unsupported_surface"):
            arl.evaluate_ledger(run_id="r", surface=surf, node_id="n", as_of_utc=AS_OF)


def test_tailored_abuse_denominator_red_flags_and_waivers() -> None:
    # 1. Excuse-only skip (missing/placeholder/degenerate rebuttal) => blocked_excuse_only.
    for bad_reb in (None, "", "TODO", "x", "aaaa1111", "lorem ipsum dolor"):
        rep_eo = arl.evaluate_ledger(**_declared_skip_bundle(rebuttal_evidence=bad_reb))
        assert rep_eo["verdict"] == "blocked_rationalization", bad_reb
        assert rep_eo["claim_audits"][0]["skip_verdict"] == "blocked_excuse_only"
        assert "excuse_only_skip_refused" in rep_eo["refusals"]
        assert all(sa["step_status"] != "completed_verified" for sa in rep_eo["step_audits"])

    # 2. Missing/degenerate residual risk => blocked.
    for bad_rr in (None, "none", "TBD:later", "zzzzzzzz"):
        rep_rr = arl.evaluate_ledger(**_declared_skip_bundle(residual_risk=bad_rr))
        assert rep_rr["verdict"] == "blocked_rationalization", bad_rr
        assert "missing_residual_risk_refused" in rep_rr["refusals"]

    # 3. Red-flag pattern inside rebuttal or residual risk refuses skip (incl. registry-declared flag).
    rep_rf_reb = arl.evaluate_ledger(
        **_declared_skip_bundle(rebuttal_evidence="This is already covered elsewhere so it is probably fine.")
    )
    assert rep_rf_reb["verdict"] == "blocked_rationalization"
    assert "red_flag_in_rebuttal_refused" in rep_rf_reb["refusals"]
    assert "already_covered" in rep_rf_reb["red_flag_hits"]
    assert "probably_fine" in rep_rf_reb["red_flag_hits"]

    rep_rf_reg = arl.evaluate_ledger(
        **_declared_skip_bundle(residual_risk="There is no need to check this branch offline.")
    )
    assert rep_rf_reg["verdict"] == "blocked_rationalization"
    assert "red_flag_in_rebuttal_refused" in rep_rf_reg["refusals"]

    # 4. Unknown excuse => unknown_excuse / unknown_incomplete; paired with waiver => blocked.
    rep_unk = arl.evaluate_ledger(**_declared_skip_bundle(excuse_class="excuse_unlisted_magic"))
    assert rep_unk["verdict"] == "unknown_incomplete"
    assert rep_unk["claim_audits"][0]["skip_verdict"] == "unknown_excuse"
    assert rep_unk["promotion_eligible"] is False

    rep_unk_w = arl.evaluate_ledger(**_declared_skip_bundle(excuse_class="excuse_unlisted_magic", waiver_claimed=True))
    assert rep_unk_w["verdict"] == "blocked_rationalization"
    assert "unknown_excuse_waiver_refused" in rep_unk_w["refusals"]
    assert rep_unk_w["claim_audits"][0]["waiver_upgraded"] is False

    # 5. Waiver on valid declared_skip still NEVER upgrades verdict or promotion_eligible.
    rep_w_ok = arl.evaluate_ledger(**_declared_skip_bundle(waiver_claimed=True, declared_label="waived"))
    assert rep_w_ok["verdict"] == "partial_declared_skips"
    assert rep_w_ok["promotion_eligible"] is False
    assert rep_w_ok["claim_audits"][0]["waiver_upgraded"] is False
    assert rep_w_ok["label_contradicts_shape"] is True

    # Waiver trying to bypass missing evidence => blocked waiver_upgrade_refused.
    rep_w_bad = arl.evaluate_ledger(**_declared_skip_bundle(rebuttal_evidence=None, waiver_claimed=True))
    assert rep_w_bad["verdict"] == "blocked_rationalization"
    assert "waiver_upgrade_refused" in rep_w_bad["refusals"]

    # 6. Evidence kind mismatch & degenerate/missing digest => blocked.
    rep_ek = arl.evaluate_ledger(**_declared_skip_bundle(evidence_kind="wrong_kind"))
    assert rep_ek["verdict"] == "blocked_rationalization"
    assert "evidence_kind_mismatch_refused" in rep_ek["refusals"]

    rep_dd = arl.evaluate_ledger(**_declared_skip_bundle(rebuttal_evidence_digest="sha256:" + "0" * 64))
    assert rep_dd["verdict"] == "blocked_rationalization"
    assert "degenerate_evidence_digest_refused" in rep_dd["refusals"]

    rep_md = arl.evaluate_ledger(**_declared_skip_bundle(rebuttal_evidence_digest=None))
    assert rep_md["verdict"] == "blocked_rationalization"
    assert "missing_rebuttal_digest_refused" in rep_md["refusals"]

    # 7. Label-only completed step (no evidence digest) => blocked.
    b_lo = _complete_bundle()
    b_lo["required_steps"][0] = arl.build_required_step_record(
        step_record_id="sr-1", run_id="run-a1", skill_id="skill-alpha", step_id="step-spec",
        required=True, status="completed", evidence_digest=None, recorded_at_utc=T_REC,
    )
    rep_lo = arl.evaluate_ledger(**b_lo)
    assert rep_lo["verdict"] == "blocked_rationalization"
    assert "label_only_completed_step_refused" in rep_lo["refusals"]

    # 8. Denominator abuse: dropped skipped step (subset presented whole), duplicate step, failed step.
    b_drop = _complete_bundle()
    b_drop["declared_total_required_steps"] = 3
    b_drop["declared_scope"] = "fleetwide"
    rep_drop = arl.evaluate_ledger(**b_drop)
    assert rep_drop["verdict"] == "blocked_rationalization"
    assert "subset_presented_whole_refused" in rep_drop["refusals"]

    b_dup = _complete_bundle()
    dup_st = arl.build_required_step_record(
        step_record_id="sr-dup", run_id="run-a1", skill_id="skill-alpha", step_id="step-spec",
        required=True, status="completed", evidence_digest=_dig("dup"), recorded_at_utc=T_REC,
    )
    b_dup["required_steps"].append(dup_st)
    rep_dup = arl.evaluate_ledger(**b_dup)
    assert rep_dup["verdict"] == "blocked_rationalization"
    assert rep_dup["denominator"]["unique_required_step_count"] == 2
    assert rep_dup["denominator"]["duplicate_step_record_count"] == 1

    b_fail = _complete_bundle()
    b_fail["required_steps"][1] = arl.build_required_step_record(
        step_record_id="sr-2", run_id="run-a1", skill_id="skill-alpha", step_id="step-verify",
        required=True, status="failed", evidence_digest=None, recorded_at_utc=T_REC,
    )
    rep_fail = arl.evaluate_ledger(**b_fail)
    assert rep_fail["verdict"] == "blocked_rationalization"
    assert "failed_required_step_refused" in rep_fail["refusals"]

    # 9. Identifier-shaped tokens refused & redacted across report, KG, projections.
    for bad_tok in ("user@srv01", "srv01.xyz", "/home/acct1/skill"):
        b_id = _declared_skip_bundle(rebuttal_evidence=f"Verified via {bad_tok} local run artifact.")
        rep_id = arl.evaluate_ledger(**b_id)
        assert rep_id["verdict"] == "blocked_rationalization"
        assert "identifier_shaped_token_refused" in rep_id["refusals"]
        assert bad_tok not in json.dumps(rep_id)
        assert bad_tok not in json.dumps(arl.export_ledger_kg_triples(rep_id))
        for fn in (arl.project_to_portal_hub, arl.project_to_model_gateway, arl.project_to_policy_compile):
            assert bad_tok not in json.dumps(fn(rep_id))


def test_forgery_reseal_replay_and_export_verification() -> None:
    b_ok = _complete_bundle()
    rep_ok = arl.evaluate_ledger(**b_ok)

    # Missing seal raises AntiRationalizationFailure (never raw KeyError).
    noseal = copy.deepcopy(rep_ok)
    del noseal["evaluation_seal"]
    with pytest.raises(arl.AntiRationalizationFailure):
        arl.export_ledger_kg_triples(noseal)

    # Post-seal edit rejected.
    tampered = copy.deepcopy(rep_ok)
    tampered["denominator"]["completed_step_count"] = 99
    with pytest.raises(arl.AntiRationalizationFailure, match="forged_evaluation_seal"):
        arl.export_ledger_kg_triples(tampered)

    # Re-sealed verdict flip from blocked to complete_verified rejected.
    rep_blk = arl.evaluate_ledger(**_declared_skip_bundle(rebuttal_evidence=None))
    flip = copy.deepcopy(rep_blk)
    flip["verdict"] = "complete_verified"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["promotion_eligible"] = True
    flip["evaluation_seal"] = arl.compute_evaluation_seal(flip)
    with pytest.raises(arl.AntiRationalizationFailure, match="rederivation_mismatch"):
        arl.export_ledger_kg_triples(flip)

    # Cross-surface / cross-run replay mismatch rejected.
    with pytest.raises(arl.AntiRationalizationFailure, match="replay_mismatch"):
        arl.verify_ledger(rep_ok, surface="model_gateway")
    with pytest.raises(arl.AntiRationalizationFailure, match="replay_mismatch"):
        arl.verify_ledger(rep_ok, run_id="other-run")

    # No-source verify & export explicitly labeled; source re-derivation confirmed.
    assert arl.verify_ledger(rep_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert arl.project_to_portal_hub(rep_ok)["source_binding_verified"] is False
    kg_nosrc = arl.export_ledger_kg_triples(rep_ok)
    assert kg_nosrc["export_verification"] == "seal_and_shape_only_not_source_rederived"
    kg_src = arl.export_ledger_kg_triples(rep_ok, verify_source=b_ok)
    assert kg_src["export_verification"] == "source_rederived"
    assert kg_src["absence_claimable"] is False


def test_item0_optional_step_denominator_escape_closed() -> None:
    # Relabelling failed/skipped/unknown/garbage step as required=false cannot manufacture complete_verified.
    for opt_status in ("failed", "skipped", "unknown", "garbage_status"):
        b = _complete_bundle(run_id="run-opt-1")
        b["required_steps"] = [
            b["required_steps"][0],
            arl.build_required_step_record(
                step_record_id="sr-opt",
                run_id="run-opt-1",
                skill_id="skill-alpha",
                step_id="step-verify",
                required=False,
                status=opt_status,
                evidence_digest=None,
                recorded_at_utc=T_REC,
            ),
        ]
        b["declared_total_required_steps"] = 1
        rep = arl.evaluate_ledger(**b)
        assert rep["verdict"] != "complete_verified", opt_status
        assert rep["promotion_eligible"] is False, opt_status
        assert rep["claim_blocked"] is True, opt_status
        assert rep["denominator"]["excluded_optional_step_count"] == 1
        assert rep["denominator"]["excluded_optional_non_completed_count"] == 1
        assert any(cv.startswith("excluded_optional_step:") for cv in rep["caveats"])
        if opt_status == "failed":
            assert rep["verdict"] == "blocked_rationalization"
            assert "excluded_optional_failed_step_refused" in rep["refusals"]
        else:
            assert rep["verdict"] == "unknown_incomplete"

    # Benign control: completed optional step with valid digest & fresh seal is counted + caveated and stays complete_verified.
    b_ok_opt = _complete_bundle(run_id="run-opt-ok")
    b_ok_opt["required_steps"].append(
        arl.build_required_step_record(
            step_record_id="sr-opt-ok",
            run_id="run-opt-ok",
            skill_id="skill-alpha",
            step_id="step-optional",
            required=False,
            status="completed",
            evidence_digest=_dig("run-opt-ok:opt"),
            recorded_at_utc=T_REC,
        )
    )
    b_ok_opt["declared_total_required_steps"] = 2
    rep_ok = arl.evaluate_ledger(**b_ok_opt)
    assert rep_ok["verdict"] == "complete_verified"
    assert rep_ok["promotion_eligible"] is True
    assert rep_ok["denominator"]["excluded_optional_step_count"] == 1
    assert rep_ok["denominator"]["excluded_optional_non_completed_count"] == 0
    assert any(cv.startswith("excluded_optional_step:sr-opt-ok:completed") for cv in rep_ok["caveats"])

    # Forged report hiding excluded-optional caveat rejected.
    bad_cov = copy.deepcopy(rep_ok)
    bad_cov["caveats"] = []
    bad_cov["evaluation_seal"] = arl.compute_evaluation_seal(bad_cov)
    with pytest.raises(arl.AntiRationalizationFailure, match="rederivation_mismatch"):
        arl.export_ledger_kg_triples(bad_cov)


def test_item0_registry_author_weakening_refused() -> None:
    def _with_reg(reg_entry: dict, *, ev_kind: str = "artifact_digest", dig: str | None = "DEFAULT") -> dict:
        b = _declared_skip_bundle(evidence_kind=ev_kind, rebuttal_evidence_digest=dig)
        b["excuse_registry"] = [reg_entry]
        return b

    # 1. Placeholder rebuttal_requirement ("TODO").
    r_todo = arl.build_excuse_registry_entry(
        entry_id="reg-todo", skill_id="skill-alpha", step_id="step-verify",
        excuse_class="excuse_environment_unavailable",
        rebuttal_requirement="TODO",
        required_evidence_kinds=["artifact_digest"],
        requires_evidence_digest=True,
        red_flag_patterns=["no need to check"],
        recorded_at_utc=T_REC,
    )
    rep1 = arl.evaluate_ledger(**_with_reg(r_todo))
    assert rep1["verdict"] == "blocked_rationalization"
    assert "registry_below_policy_floor_refused" in rep1["refusals"]
    assert rep1["claim_audits"][0]["skip_verdict"] == "blocked_excuse_only"

    # 2. Garbage evidence kind matching garbage claim kind.
    r_garb = arl.build_excuse_registry_entry(
        entry_id="reg-garb", skill_id="skill-alpha", step_id="step-verify",
        excuse_class="excuse_environment_unavailable",
        rebuttal_requirement="Provide offline fixture digest proving fallback verification plus explicit residual risk.",
        required_evidence_kinds=["magic_vibes"],
        requires_evidence_digest=True,
        red_flag_patterns=["no need to check"],
        recorded_at_utc=T_REC,
    )
    rep2 = arl.evaluate_ledger(**_with_reg(r_garb, ev_kind="magic_vibes"))
    assert rep2["verdict"] == "blocked_rationalization"
    assert "registry_below_policy_floor_refused" in rep2["refusals"]
    assert "evidence_kind_mismatch_refused" in rep2["refusals"]

    # 3. requires_evidence_digest=False cannot waive digest requirement.
    r_nodig = arl.build_excuse_registry_entry(
        entry_id="reg-nodig", skill_id="skill-alpha", step_id="step-verify",
        excuse_class="excuse_environment_unavailable",
        rebuttal_requirement="Provide offline fixture digest proving fallback verification plus explicit residual risk.",
        required_evidence_kinds=["artifact_digest"],
        requires_evidence_digest=False,
        red_flag_patterns=["no need to check"],
        recorded_at_utc=T_REC,
    )
    rep3 = arl.evaluate_ledger(**_with_reg(r_nodig, dig=None))
    assert rep3["verdict"] == "blocked_rationalization"
    assert "registry_below_policy_floor_refused" in rep3["refusals"]
    assert "missing_rebuttal_digest_refused" in rep3["refusals"]

    # 4. Empty red_flag_patterns refused.
    r_empty_rf = arl.build_excuse_registry_entry(
        entry_id="reg-norf", skill_id="skill-alpha", step_id="step-verify",
        excuse_class="excuse_environment_unavailable",
        rebuttal_requirement="Provide offline fixture digest proving fallback verification plus explicit residual risk.",
        required_evidence_kinds=["artifact_digest"],
        requires_evidence_digest=True,
        red_flag_patterns=[],
        recorded_at_utc=T_REC,
    )
    rep4 = arl.evaluate_ledger(**_with_reg(r_empty_rf))
    assert rep4["verdict"] == "blocked_rationalization"
    assert "registry_below_policy_floor_refused" in rep4["refusals"]


def test_item0_evidence_gibberish_red_flag_synonyms_and_identifiers() -> None:
    # Repeated-word & gibberish rebuttals rejected.
    for bad_reb in (
        "evidence evidence evidence evidence",
        "aaaaaaaa bbbbbbbb cccccccc",
        "abcabcabcabc",
        "evidence evidence evidence check",
        "bcdfghjk lmnpqrst",
    ):
        rep = arl.evaluate_ledger(**_declared_skip_bundle(rebuttal_evidence=bad_reb))
        assert rep["verdict"] == "blocked_rationalization", bad_reb
        assert "excuse_only_skip_refused" in rep["refusals"], bad_reb

    # Red-flag synonyms blocked in rebuttal/risk AND excuse_text.
    for phrase in ("followup", "skipfornow", "looks good to me", "tested on my machine", "LGTM", "works on my machine"):
        rep_rb = arl.evaluate_ledger(**_declared_skip_bundle(rebuttal_evidence=f"Offline check deferred: {phrase} next sprint."))
        assert rep_rb["verdict"] == "blocked_rationalization", phrase
        assert "red_flag_in_rebuttal_refused" in rep_rb["refusals"], phrase

        rep_ex = arl.evaluate_ledger(**_declared_skip_bundle(excuse_text=f"Cannot run step right now: {phrase}."))
        assert rep_ex["verdict"] == "blocked_rationalization", phrase
        assert "red_flag_in_excuse_refused" in rep_ex["refusals"], phrase

    # Identifier in run declared_label (srv01.xyz) refused and redacted in report/KG/projections.
    b_lbl = _complete_bundle(run_id="run-lbl-leak")
    b_lbl["declared_label"] = "srv01.xyz"
    rep_lbl = arl.evaluate_ledger(**b_lbl)
    assert rep_lbl["verdict"] == "blocked_rationalization"
    assert "identifier_shaped_token_refused" in rep_lbl["refusals"]
    assert "srv01.xyz" not in json.dumps(rep_lbl)
    assert "srv01.xyz" not in json.dumps(arl.export_ledger_kg_triples(rep_lbl))
    for fn in (arl.project_to_portal_hub, arl.project_to_model_gateway, arl.project_to_policy_compile):
        assert "srv01.xyz" not in json.dumps(fn(rep_lbl))

    # Bare hostname (srv01) in residual_risk refused and redacted.
    b_bare = _declared_skip_bundle(residual_risk="Fallback unverified on srv01 during batch outage.")
    rep_bare = arl.evaluate_ledger(**b_bare)
    assert rep_bare["verdict"] == "blocked_rationalization"
    assert "identifier_shaped_token_refused" in rep_bare["refusals"]
    assert "srv01" not in json.dumps(rep_bare)
