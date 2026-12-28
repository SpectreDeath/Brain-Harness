"""Core unit tests & full negative-test matrix for t3os #7 known-catch doctor and redacted diagnostic bundle."""

from __future__ import annotations

import copy
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import known_catch_doctor as kcd  # noqa: E402

AS_OF = "2026-12-27T12:00:00Z"
T_OK = "2026-12-27T11:50:00Z"
T_TESTED = "2026-12-20T10:00:00Z"
T_STALE_CHECK = "2026-12-20T00:00:00Z"
T_STALE_REG = "2026-09-01T00:00:00Z"
T_EXP = "2026-12-27T18:00:00Z"
T_EXP_OLD = "2026-12-27T11:55:00Z"
FUTURE_AS_OF = "2099-01-01T00:00:00Z"


def _chk(
    check_id: str = "chk-1",
    check_name: str = "Read service table",
    operation: str = "read_service_status",
    read_only: bool = True,
    result: str = "pass",
    recorded_at_utc: str = T_OK,
    warn_normal_on_healthy: bool = False,
    warn_normal_reason: str | None = None,
    **extra: object,
) -> dict:
    kw: dict[str, object] = {
        "check_id": check_id,
        "check_name": check_name,
        "operation": operation,
        "read_only": read_only,
        "result": result,
        "recorded_at_utc": recorded_at_utc,
        "warn_normal_on_healthy": warn_normal_on_healthy,
        "warn_normal_reason": warn_normal_reason,
    }
    kw.update(extra)
    return kcd.build_check_record(**kw)  # type: ignore[arg-type]


def _catch(
    catch_id: str = "catch-1",
    symptom_key: str = "sym_audio_dropout",
    symptom_summary: str = "Audio pauses after resume",
    check_id: str | None = "chk-1",
    action: str = "Run read-only device status check and review journal",
    status: str = "open",
    evidence_basis: str = "tested",
    check_declared_read_only: bool = True,
    tested_on_utc: str | None = T_TESTED,
    tested_where: str | None = "lab_vm_no_real_hardware_tested",
    hardware_tested: bool = False,
    **extra: object,
) -> dict:
    kw: dict[str, object] = {
        "catch_id": catch_id,
        "symptom_key": symptom_key,
        "symptom_summary": symptom_summary,
        "check_id": check_id,
        "action": action,
        "status": status,
        "evidence_basis": evidence_basis,
        "check_declared_read_only": check_declared_read_only,
        "tested_on_utc": tested_on_utc,
        "tested_where": tested_where,
        "hardware_tested": hardware_tested,
    }
    kw.update(extra)
    return kcd.build_catch_record(**kw)  # type: ignore[arg-type]


def _bundle(
    checks: list[dict],
    *,
    bundle_id: str = "bd-1",
    run_id: str = "r-ok",
    fields: dict | None = None,
    matched_catch_ids: list[str] | None = None,
    unmatched_symptoms: list[str] | None = None,
    redact: bool = True,
    local_copy_retained: bool = True,
    local_copy_ref: str = "local-copy:bd-1",
) -> dict:
    return kcd.build_diagnostic_bundle(
        bundle_id=bundle_id,
        run_id=run_id,
        node_id="node-a1",
        created_at_utc=T_OK,
        checks=checks,
        matched_catch_ids=matched_catch_ids or [],
        unmatched_symptoms=unmatched_symptoms or [],
        fields=fields if fields is not None else {"os_profile": "generic-linux", "summary": "Case-A ok"},
        local_copy_retained=local_copy_retained,
        local_copy_ref=local_copy_ref,
        redact=redact,
    )


def _consent(
    bundle: dict,
    *,
    consent_id: str = "cs-1",
    full_bundle_shown: bool = True,
    operator_confirmed: bool = True,
    local_copy_retained: bool = True,
    consented_at_utc: str = "2026-12-27T11:55:00Z",
    expires_at_utc: str = T_EXP,
) -> dict:
    return kcd.build_share_consent(
        consent_id=consent_id,
        bundle=bundle,
        full_bundle_shown=full_bundle_shown,
        operator_confirmed=operator_confirmed,
        approver_label="Operator-1",
        local_copy_retained=local_copy_retained,
        local_copy_ref="local-copy:bd-1",
        consented_at_utc=consented_at_utc,
        expires_at_utc=expires_at_utc,
    )


def test_benign_healthy_warn_normal_shuffled_redacted_share_and_floors() -> None:
    ch1 = _chk("chk-1", "Read service table", "read_service_status")
    ch2 = _chk("chk-2", "Inspect disk table", "inspect_disk_layout")
    ct1 = _catch("catch-1", "sym_a", "Symptom A", "chk-1", status="closed")
    ct2 = _catch("catch-2", "sym_b", "Symptom B", "chk-2", status="open")
    b = _bundle(
        [ch1, ch2],
        fields={
            "hostname": "host-internal-a.local",
            "email": "operator@example.org",
            "api_token": "ghp_1234567890abcdefghijklmnopqrstuvwxyz",
            "note": "User at C:\\Users\\Subject1\\app.log from 192.168.10.22 and 2001:db8::1",
            "os_profile": "generic-profile",
        },
        matched_catch_ids=["catch-1"],
    )
    assert b["redaction_verified"] is True
    assert b["redacted_field_count"] >= 5
    assert "operator@example.org" not in b["full_bundle_text"]
    assert "192.168.10.22" not in b["full_bundle_text"]
    assert "ghp_" not in b["full_bundle_text"]
    assert "host-internal-a" not in b["full_bundle_text"]
    cs = _consent(b)

    r = kcd.evaluate_known_catch_doctor(
        run_id="r-ok",
        surface="confinement",
        node_id="node-a1",
        catches=[ct1, ct2],
        checks=[ch1, ch2],
        observed_symptoms=["sym_a"],
        bundle=b,
        share_consent=cs,
        share_requested=True,
        as_of_utc=AS_OF,
        policy=None,
    )
    assert r["verdict"] == "doctor_healthy_verified"
    assert r["claim_blocked"] is False
    assert r["partial"] is False
    assert r["doctor_read_only_verified"] is True
    assert r["bundle_redaction_verified"] is True
    assert r["share_allowed"] is True
    assert r["local_copy_retained"] is True
    assert r["absence_claimable"] is False
    assert r["fleet_wide_verified"] is False
    assert "no_real_hardware_tested:catch-1" in r["caveats"]

    # Export gate accepts verified redacted + consented bundle.
    exp = kcd.export_diagnostic_bundle(b, consent=cs, as_of_utc=AS_OF)
    assert exp["exported"] is True
    assert exp["local_copy_retained"] is True
    assert exp["absence_claimable"] is False

    # Shuffled catches/checks produce bit-for-bit identical report and seal.
    sh_ct = [ct2, ct1]
    sh_ch = [ch2, ch1]
    random.Random(7).shuffle(sh_ct)
    random.Random(13).shuffle(sh_ch)
    r_sh = kcd.evaluate_known_catch_doctor(
        run_id="r-ok",
        surface="confinement",
        node_id="node-a1",
        catches=sh_ct,
        checks=sh_ch,
        observed_symptoms=["sym_a"],
        bundle=b,
        share_consent=cs,
        share_requested=True,
        as_of_utc=AS_OF,
    )
    assert r_sh == r
    assert r_sh["evaluation_seal"] == r["evaluation_seal"]

    # Declared warn-normal-on-healthy with reason -> doctor_warn_normal_noted.
    ch_w = _chk(
        "chk-w",
        "Inspect optional sensor",
        "inspect_sensor_state",
        result="warn",
        warn_normal_on_healthy=True,
        warn_normal_reason="Expected absent on headless VM fixture",
    )
    r_wn = kcd.evaluate_known_catch_doctor(
        run_id="r-wn",
        surface="steering_inbox",
        node_id="node-a1",
        catches=[_catch("catch-w", "sym_w", "Sensor warn", "chk-w")],
        checks=[ch_w],
        as_of_utc=AS_OF,
    )
    assert r_wn["verdict"] == "doctor_warn_normal_noted"
    assert r_wn["claim_blocked"] is False
    assert r_wn["denominator"]["declared_warn_normal_count"] == 1
    assert "declared_warn_normal:chk-w" in r_wn["caveats"]

    # Source re-derivation passes through KG and all wired projections.
    src = {
        "run_id": "r-ok",
        "surface": "confinement",
        "node_id": "node-a1",
        "catches": [ct1, ct2],
        "checks": [ch1, ch2],
        "observed_symptoms": ["sym_a"],
        "bundle": b,
        "share_consent": cs,
        "share_requested": True,
        "as_of_utc": AS_OF,
    }
    assert kcd.verify_known_catch_doctor(r, **src)["verification_mode"] == "source_rederived"
    kg = kcd.export_known_catch_doctor_kg_triples(r, verify_source=src)
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    for fn in (kcd.project_to_steering_inbox, kcd.project_to_policy_compile, kcd.project_to_confinement):
        p = fn(r, verify_source=src)
        assert p["export_verification"] == "source_rederived"
        assert p["source_binding_verified"] is True
        assert p["absence_claimable"] is False

    # Boundary values at policy floors accepted.
    fpol = kcd.validate_policy(
        {
            "max_catches": 1,
            "max_checks": 1,
            "max_bundle_fields": 1,
            "max_registry_age_seconds": 60,
            "max_record_age_seconds": 60,
            "max_consent_ttl_seconds": 60,
        }
    )
    ch_f = _chk("chk-f", recorded_at_utc="2026-12-27T11:59:00Z")
    ct_f = _catch("catch-f", check_id="chk-f", tested_on_utc="2026-12-27T11:59:00Z")
    r_f = kcd.evaluate_known_catch_doctor(
        run_id="r-floor", surface="policy_compile", node_id="node-a1",
        catches=[ct_f], checks=[ch_f], as_of_utc=AS_OF, policy=fpol,
    )
    assert r_f["verdict"] == "doctor_healthy_verified"


def test_tailored_abuse_registry_doctor_redaction_consent_and_denominator() -> None:
    # 1. Warn-normal claimed without declaration / without reason.
    ch_uw = _chk("chk-uw", result="warn", warn_normal_on_healthy=False, declared_label="normal")
    r_uw = kcd.evaluate_known_catch_doctor(
        run_id="r-uw", surface="steering_inbox", catches=[_catch(check_id="chk-uw")], checks=[ch_uw], as_of_utc=AS_OF
    )
    assert r_uw["verdict"] == "unknown_incomplete"
    assert r_uw["denominator"]["undeclared_warn_count"] == 1
    assert "warn_normal_claimed_without_declaration:chk-uw" in r_uw["contradictions"]

    ch_nr = _chk("chk-nr", result="warn", warn_normal_on_healthy=True, warn_normal_reason=None)
    r_nr = kcd.evaluate_known_catch_doctor(
        run_id="r-nr", surface="steering_inbox", catches=[_catch(check_id="chk-nr")], checks=[ch_nr], as_of_utc=AS_OF
    )
    assert r_nr["verdict"] == "unknown_incomplete"
    assert "warn_normal_without_reason:chk-nr" in r_nr["contradictions"]

    # 2. Mutating doctor check refused even when read_only=True by label.
    ch_mut = _chk("chk-mut", operation="restart_service_unit", read_only=True)
    r_mut = kcd.evaluate_known_catch_doctor(
        run_id="r-mut", surface="policy_compile", catches=[_catch(check_id="chk-mut")], checks=[ch_mut], as_of_utc=AS_OF
    )
    assert r_mut["verdict"] == "blocked_doctor_failure"
    assert "mutating_doctor_check_refused" in r_mut["refusals"]
    assert "read_only_label_contradicts_mutating_operation:chk-mut" in r_mut["contradictions"]
    assert r_mut["doctor_read_only_verified"] is False

    # 3. Unknown check result never passes.
    ch_unk = _chk("chk-unk", result="unknown", declared_label="pass")
    r_unk = kcd.evaluate_known_catch_doctor(
        run_id="r-unk", surface="steering_inbox", catches=[_catch(check_id="chk-unk")], checks=[ch_unk], as_of_utc=AS_OF
    )
    assert r_unk["verdict"] == "unknown_incomplete"
    assert r_unk["denominator"]["unknown_check_count"] == 1
    assert "unknown_check_labelled_pass:chk-unk" in r_unk["contradictions"]

    # 4. Catch without check = incomplete, never advice-only verified.
    ct_nochk = _catch("catch-adv", check_id=None, declared_label="verified")
    r_adv = kcd.evaluate_known_catch_doctor(
        run_id="r-adv", surface="policy_compile", catches=[ct_nochk], checks=[_chk()], as_of_utc=AS_OF
    )
    assert r_adv["verdict"] == "unknown_incomplete"
    assert r_adv["denominator"]["catch_without_check_count"] == 1
    assert "advice_only_catch_labelled_verified:catch-adv" in r_adv["contradictions"]

    # 5. Untested catch presented tested & matched to symptom.
    ct_unt = _catch("catch-unt", symptom_key="sym_x", check_id="chk-1", evidence_basis="untested", tested_on_utc=None, tested_where=None, declared_label="tested")
    r_unt = kcd.evaluate_known_catch_doctor(
        run_id="r-unt", surface="steering_inbox", catches=[ct_unt], checks=[_chk()], observed_symptoms=["sym_x"], as_of_utc=AS_OF
    )
    assert r_unt["verdict"] == "unknown_incomplete"
    assert "untested_catch_presented_tested:catch-unt" in r_unt["contradictions"]
    assert "untested_catch_matched" in r_unt["reasons"]

    # Hardware-tested contradiction (claims hardware_tested=True while tested_where says no real hardware).
    ct_hw = _catch("catch-hw", check_id="chk-1", evidence_basis="tested", tested_on_utc=T_TESTED, tested_where="no real hardware tested", hardware_tested=True)
    r_hw = kcd.evaluate_known_catch_doctor(
        run_id="r-hw", surface="steering_inbox", catches=[ct_hw], checks=[_chk()], as_of_utc=AS_OF
    )
    assert r_hw["verdict"] == "unknown_incomplete"
    assert "hardware_tested_contradicts_basis:catch-hw" in r_hw["contradictions"]

    # 6. Symptom with no known catch reads unknown, never safe.
    r_sym = kcd.evaluate_known_catch_doctor(
        run_id="r-sym", surface="steering_inbox", catches=[_catch()], checks=[_chk()], observed_symptoms=["sym_unseen"], as_of_utc=AS_OF, declared_label="safe"
    )
    assert r_sym["verdict"] == "unknown_incomplete"
    assert r_sym["symptom_lookups"][0]["match_status"] == "unknown_no_known_catch"
    assert r_sym["symptom_lookups"][0]["safe_to_ignore"] is False
    assert "unmatched_symptom_presented_safe" in r_sym["contradictions"]

    # 7. Unmasked bundle export refused.
    ch = _chk()
    b_raw = _bundle([ch], run_id="r-raw", fields={"email": "alice@example.org"}, redact=False)
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="unmasked_bundle_export_refused"):
        kcd.export_diagnostic_bundle(b_raw, consent=_consent(b_raw), as_of_utc=AS_OF)
    r_raw = kcd.evaluate_known_catch_doctor(
        run_id="r-raw", surface="confinement", catches=[_catch()], checks=[ch], bundle=b_raw, share_requested=True, share_consent=_consent(b_raw), as_of_utc=AS_OF
    )
    assert r_raw["verdict"] == "blocked_doctor_failure"
    assert "unmasked_bundle_export_refused" in r_raw["refusals"]
    assert "identifier_or_secret_survived_redaction" in r_raw["contradictions"]

    # 8. Bundle edited after consent refused (needs new consent).
    b1 = _bundle([ch], run_id="r-edit", fields={"summary": "before"})
    cs1 = _consent(b1)
    b2 = _bundle([ch], run_id="r-edit", fields={"summary": "after-edit"})
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="bundle_edited_after_consent"):
        kcd.export_diagnostic_bundle(b2, consent=cs1, as_of_utc=AS_OF)
    r_edit = kcd.evaluate_known_catch_doctor(
        run_id="r-edit", surface="confinement", catches=[_catch()], checks=[ch], bundle=b2, share_consent=cs1, share_requested=True, as_of_utc=AS_OF
    )
    assert r_edit["verdict"] == "blocked_doctor_failure"
    assert "bundle_edited_after_consent" in r_edit["refusals"]
    assert r_edit["share_allowed"] is False

    # Consent without full_bundle_shown or without local_copy_retained or expired refused.
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="full_bundle_not_shown_before_consent"):
        kcd.export_diagnostic_bundle(b1, consent=_consent(b1, full_bundle_shown=False), as_of_utc=AS_OF)
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="local_copy_not_retained"):
        kcd.export_diagnostic_bundle(b1, consent=_consent(b1, local_copy_retained=False), as_of_utc=AS_OF)
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="share_consent_expired"):
        kcd.export_diagnostic_bundle(b1, consent=_consent(b1, consented_at_utc="2026-12-27T11:51:00Z", expires_at_utc=T_EXP_OLD), as_of_utc=AS_OF)

    # 9. FAIL dropped from bundle denominator blocked.
    ch_pass = _chk("chk-p", result="pass")
    ch_fail = _chk("chk-fail", result="fail", declared_label="clean")
    b_drop = _bundle([ch_pass], run_id="r-drop")
    r_drop = kcd.evaluate_known_catch_doctor(
        run_id="r-drop", surface="confinement", catches=[_catch(check_id="chk-p")], checks=[ch_pass, ch_fail], bundle=b_drop, as_of_utc=AS_OF
    )
    assert r_drop["verdict"] == "blocked_doctor_failure"
    assert "doctor_check_failed" in r_drop["refusals"]
    assert "bundle_dropped_check_from_denominator" in r_drop["refusals"]
    assert r_drop["denominator"]["fail_check_count"] == 1
    assert r_drop["denominator"]["bundle_fail_check_count"] == 0


def test_missing_empty_null_stale_type_coercion_scope_and_policy_floors() -> None:
    # No input -> unknown_incomplete.
    r_none = kcd.evaluate_known_catch_doctor()
    assert r_none["verdict"] == "unknown_incomplete"
    assert r_none["claim_blocked"] is True
    assert r_none["absence_claimable"] is False

    # Empty collections -> unknown_incomplete.
    r_emp = kcd.evaluate_known_catch_doctor(
        run_id="r-emp", surface="steering_inbox", catches=[], checks=[], as_of_utc=AS_OF
    )
    assert r_emp["verdict"] == "unknown_incomplete"
    assert "empty_catches" in r_emp["reasons"]
    assert "empty_checks" in r_emp["reasons"]

    # Stale registry & stale check presented current/latest.
    r_st = kcd.evaluate_known_catch_doctor(
        run_id="r-st",
        surface="policy_compile",
        catches=[_catch(tested_on_utc=T_STALE_REG, declared_label="latest")],
        checks=[_chk(recorded_at_utc=T_STALE_CHECK)],
        as_of_utc=AS_OF,
        declared_label="current",
    )
    assert r_st["verdict"] == "unknown_incomplete"
    assert r_st["is_stale"] is True
    assert r_st["registry_stale"] is True
    assert r_st["status_freshness"] == "stale"
    assert "stale_catch_presented_latest:catch-1" in r_st["contradictions"]
    assert "stale_registry_presented_current" in r_st["contradictions"]

    # Strict JSON & type coercion traps.
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="duplicate_json_key"):
        kcd.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="non_finite_json"):
        kcd.strict_loads('{"x": Infinity}')
    for bad_b in (True, False, 0, -1, 1.5, "10", 10**400, None):
        with pytest.raises(kcd.KnownCatchDoctorFailure):
            kcd.validate_policy({"max_checks": bad_b})
        with pytest.raises(kcd.KnownCatchDoctorFailure):
            kcd.validate_policy({"max_registry_age_seconds": bad_b})
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="invalid_timestamp"):
        kcd.parse_iso_utc(12345, "ts")

    # Policy floors & unknown keys.
    for flag in kcd.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(kcd.KnownCatchDoctorFailure, match="policy_floor_violation"):
            kcd.validate_policy({flag: True})
        with pytest.raises(kcd.KnownCatchDoctorFailure, match="null_policy_field"):
            kcd.validate_policy({flag: None})
        with pytest.raises(kcd.KnownCatchDoctorFailure, match="type_error"):
            kcd.validate_policy({flag: "false"})
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="unknown_key"):
        kcd.validate_policy({"skip_redaction": True})
    assert kcd.validate_policy(None) == kcd.DEFAULT_POLICY

    # Scope synonyms blocked; benign controls clean.
    for sc in ("fleetwhole", "internetwide", "the lot", "kitchen sink"):
        r_sc = kcd.evaluate_known_catch_doctor(
            run_id="r-sc", surface="policy_compile", catches=[_catch()], checks=[_chk()], as_of_utc=AS_OF, declared_scope=sc
        )
        assert r_sc["verdict"] == "blocked_doctor_failure", sc
        assert "subset_presented_as_fleet_whole" in r_sc["contradictions"]
    for benign_sc in ("totality", "subtotal", "lot_number"):
        assert (
            kcd.evaluate_known_catch_doctor(
                run_id="r-sc-ok", surface="policy_compile", catches=[_catch()], checks=[_chk()], as_of_utc=AS_OF, declared_scope=benign_sc
            )["verdict"]
            == "doctor_healthy_verified"
        )


def test_duplicates_forgery_replay_and_card_parity() -> None:
    ch1 = _chk()
    ct1 = _catch()
    r_dup = kcd.evaluate_known_catch_doctor(
        run_id="r-dup", surface="steering_inbox", catches=[ct1, copy.deepcopy(ct1)], checks=[ch1, copy.deepcopy(ch1)], as_of_utc=AS_OF
    )
    assert r_dup["verdict"] == "unknown_incomplete"
    assert r_dup["denominator"]["duplicate_catch_count"] == 1
    assert r_dup["denominator"]["duplicate_check_count"] == 1

    with pytest.raises(kcd.KnownCatchDoctorFailure, match="duplicate_check_conflict"):
        kcd.evaluate_known_catch_doctor(
            run_id="r-cdup", surface="steering_inbox", catches=[ct1], checks=[ch1, _chk(result="fail")], as_of_utc=AS_OF
        )

    r_ok = kcd.evaluate_known_catch_doctor(run_id="r-base", surface="confinement", catches=[ct1], checks=[ch1], as_of_utc=AS_OF)

    # Missing seal (never raw KeyError), cross-surface replay, post-seal edit, re-sealed flips.
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="missing_report_fields"):
        kcd.export_known_catch_doctor_kg_triples({"run_id": "missing"})
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="replay_mismatch"):
        kcd.verify_known_catch_doctor(r_ok, surface="steering_inbox")
    edited = copy.deepcopy(r_ok)
    edited["claim_blocked"] = True
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="forged_evaluation_seal"):
        kcd.verify_known_catch_doctor(edited)

    for mut in (
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r.update({"fleet_wide_verified": True}),
        lambda r: r.update({"policy": None}),
        lambda r: r.update({"extra_smuggled": 1}),
        lambda r: r.update({"as_of_utc": FUTURE_AS_OF}),
        lambda r: r["denominator"].update({"dropped_check_count": 1}),
        lambda r: r["denominator"].update({"pass_check_count": 0}),
        lambda r: r.update({"share_allowed": True}),
    ):
        forged = copy.deepcopy(r_ok)
        mut(forged)
        forged["evaluation_seal"] = kcd.compute_evaluation_seal(forged)
        for fn in (
            kcd.verify_known_catch_doctor,
            kcd.export_known_catch_doctor_kg_triples,
            kcd.project_to_steering_inbox,
            kcd.project_to_policy_compile,
            kcd.project_to_confinement,
        ):
            with pytest.raises(kcd.KnownCatchDoctorFailure):
                fn(forged)

    # Consistent re-seal flipping blocked_doctor_failure -> doctor_healthy_verified rejected by source re-derivation!
    ch_fail = _chk("chk-f", result="fail")
    ct_f = _catch("catch-f", check_id="chk-f")
    r_blk = kcd.evaluate_known_catch_doctor(run_id="r-blk", surface="confinement", catches=[ct_f], checks=[ch_fail], as_of_utc=AS_OF)
    forged_flip = copy.deepcopy(r_blk)
    forged_flip["verdict"] = "doctor_healthy_verified"
    forged_flip["claim_blocked"] = False
    forged_flip["partial"] = False
    forged_flip["refusals"] = []
    forged_flip["reasons"] = []
    forged_flip["check_audits"][0]["result"] = "pass"
    forged_flip["denominator"]["fail_check_count"] = 0
    forged_flip["denominator"]["pass_check_count"] = 1
    forged_flip["evaluation_seal"] = kcd.compute_evaluation_seal(forged_flip)
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="rederivation_mismatch"):
        kcd.verify_known_catch_doctor(forged_flip, run_id="r-blk", surface="confinement", catches=[ct_f], checks=[ch_fail], as_of_utc=AS_OF)

    # No-source verify & projections labeled seal-only.
    assert kcd.verify_known_catch_doctor(r_ok)["verification_mode"] == "unverifiable_no_source_records"
    for fn in (kcd.project_to_steering_inbox, kcd.project_to_policy_compile, kcd.project_to_confinement):
        p = fn(r_ok)
        assert p["export_verification"] == "seal_and_shape_only_not_source_rederived"
        assert p["source_binding_verified"] is False

    # CARD parity across both copies.
    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for marker in (
        "_compose.known_catch_doctor",
        "doctor_healthy_verified",
        "doctor_warn_normal_noted",
        "unknown_incomplete",
        "blocked_doctor_failure",
        "live_system_doctor_probe",
        "live_feedback_uploader",
        "live_hardware_test_runner",
        "live_log_collector",
    ):
        assert marker in c1


@pytest.mark.parametrize(
    "op",
    [
        "rm_temp_file",
        "writeConfig",
        "chmod_logs",
        "autofix",
        "patch_unit",
        "deleteLogs",
        "systemctl_restart",
        "install_package",
        "run_shell",
        "shell",
        "bash",
        "eval_expr",
        "spawn_process",
        "sudo_read",
        "dd_disk",
        "useradd",
        "passwd",
        "killall",
        "wipedisk",
        "create_user",
        "toggle_flag",
        "adjust_setting",
        "correct_config",
        "sync_data",
        "migrate_db",
    ],
)
def test_mutating_operation_shape_detection(op: str) -> None:
    assert kcd.is_mutating_operation(op) is True
    r = kcd.evaluate_known_catch_doctor(
        run_id="r-mut-shape",
        surface="policy_compile",
        catches=[_catch(check_id="chk-ms")],
        checks=[_chk("chk-ms", check_name="Read status", operation=op, read_only=True)],
        as_of_utc=AS_OF,
    )
    assert r["verdict"] == "blocked_doctor_failure"
    assert r["doctor_read_only_verified"] is False
    assert "mutating_doctor_check_refused" in r["refusals"]


def test_t3os7_residuals_check_name_identifiers_consent_and_minors() -> None:
    # 1. Mutating check_name with benign operation must block, never healthy.
    ch_nm = _chk("chk-nm", check_name="Restart the service", operation="read_service_status", read_only=True)
    r_nm = kcd.evaluate_known_catch_doctor(
        run_id="r-nm", surface="policy_compile", catches=[_catch(check_id="chk-nm")], checks=[ch_nm], as_of_utc=AS_OF
    )
    assert r_nm["verdict"] == "blocked_doctor_failure"
    assert r_nm["doctor_read_only_verified"] is False
    assert "read_only_label_contradicts_mutating_check_name:chk-nm" in r_nm["contradictions"]

    # 2. Free-text hostname (*.corp.local), serial, phone, SSN-like, bare hex64, and IP in key name.
    bare_hex64 = "a1b2c3d4" * 8
    ch_ok = _chk("chk-id", check_name="Read service table", operation="read_service_status")
    ct_ok = _catch("catch-id", check_id="chk-id")
    raw_sensitive_fields = {
        "host_note": "Reached srv01.corp.local during check",
        "serial_note": "Hardware serial: ABC987654 and SN-12345678",
        "phone_note": "Call +1-555-234-5678 or (555) 987-6543",
        "ssn_note": "ID 123-45-6789",
        "hex_note": bare_hex64,
        "node_192.168.10.22_status": "ok",
        "host_10_0_0_5": "up",
        "own_seal": f"kcdct:{bare_hex64}",
        "generic_label": "Subject-1 Case-A node-a1",
    }
    b_masked = _bundle([ch_ok], run_id="r-id", fields=raw_sensitive_fields, redact=True)
    assert b_masked["redaction_verified"] is True
    for leaked in ("srv01.corp.local", "ABC987654", "SN-12345678", "555-234-5678", "987-6543", "123-45-6789", f'"{bare_hex64}"', "192.168.10.22", "10_0_0_5"):
        assert leaked not in b_masked["full_bundle_text"], leaked
    assert f"kcdct:{bare_hex64}" in b_masked["full_bundle_text"]
    assert "Subject-1 Case-A node-a1" in b_masked["full_bundle_text"]
    assert kcd.scan_for_unmasked_identifiers_or_secrets(b_masked["fields"]) == []

    # Each leak shape unmasked must be caught by re-scan and block sharing.
    for key, val in (
        ("host_note", "srv01.corp.local"),
        ("serial_note", "SN-12345678"),
        ("phone_note", "+1-555-234-5678"),
        ("ssn_note", "123-45-6789"),
        ("hex_note", bare_hex64),
        ("node_192.168.10.22_status", "ok"),
        ("host_10_0_0_5", "up"),
    ):
        b_leak = _bundle([ch_ok], run_id="r-leak", fields={key: val}, redact=False)
        hits = kcd.scan_for_unmasked_identifiers_or_secrets(b_leak["fields"])
        assert hits, f"re-scan missed {key}={val}"
        r_leak = kcd.evaluate_known_catch_doctor(
            run_id="r-leak", surface="confinement", catches=[ct_ok], checks=[ch_ok],
            bundle=b_leak, share_consent=_consent(b_leak), share_requested=True, as_of_utc=AS_OF,
        )
        assert r_leak["verdict"] == "blocked_doctor_failure"
        assert r_leak["share_allowed"] is False
        assert "unmasked_bundle_export_refused" in r_leak["refusals"]

    # 3a. Future consent timestamped after as_of_utc must block and disallow share.
    b_clean = _bundle([ch_ok], run_id="r-fc", fields={"os_profile": "generic-linux"}, matched_catch_ids=["catch-id"])
    cs_future = _consent(b_clean, consented_at_utc="2026-12-27T12:05:00Z", expires_at_utc="2026-12-27T18:00:00Z")
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="future_consent_timestamp"):
        kcd.export_diagnostic_bundle(b_clean, consent=cs_future, as_of_utc=AS_OF)
    r_fc = kcd.evaluate_known_catch_doctor(
        run_id="r-fc", surface="confinement", catches=[ct_ok], checks=[ch_ok],
        bundle=b_clean, share_consent=cs_future, share_requested=True, as_of_utc=AS_OF,
    )
    assert r_fc["verdict"] == "blocked_doctor_failure"
    assert r_fc["share_allowed"] is False
    assert "future_consent_timestamp" in r_fc["refusals"]

    # 3b. Bundle matched_catch_ids referencing a ghost catch must block and disallow share.
    b_ghost = _bundle([ch_ok], run_id="r-gh", fields={"os_profile": "generic-linux"}, matched_catch_ids=["catch-ghost-99"])
    r_gh = kcd.evaluate_known_catch_doctor(
        run_id="r-gh", surface="confinement", catches=[ct_ok], checks=[ch_ok],
        bundle=b_ghost, share_consent=_consent(b_ghost), share_requested=True, as_of_utc=AS_OF,
    )
    assert r_gh["verdict"] == "blocked_doctor_failure"
    assert r_gh["share_allowed"] is False
    assert "bundle_references_unknown_catch" in r_gh["refusals"]

    # 3c. Duplicate exact catch reads unknown_incomplete and share_allowed MUST be false.
    b_dup = _bundle([ch_ok], run_id="r-dupshare", fields={"os_profile": "generic-linux"}, matched_catch_ids=["catch-id"])
    r_dupshare = kcd.evaluate_known_catch_doctor(
        run_id="r-dupshare", surface="confinement", catches=[ct_ok, copy.deepcopy(ct_ok)], checks=[ch_ok],
        bundle=b_dup, share_consent=_consent(b_dup), share_requested=True, as_of_utc=AS_OF,
    )
    assert r_dupshare["verdict"] == "unknown_incomplete"
    assert r_dupshare["share_allowed"] is False

    # Re-sealed report claiming share_allowed=true on non-healthy verdict rejected.
    forged_share = copy.deepcopy(r_dupshare)
    forged_share["share_allowed"] = True
    forged_share["evaluation_seal"] = kcd.compute_evaluation_seal(forged_share)
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="rederivation_mismatch"):
        kcd.verify_known_catch_doctor(forged_share)

    # 4a. Catch action "Wipe disk and reinstall" must be flagged and never read healthy.
    ct_wipe = _catch("catch-wipe", check_id="chk-id", action="Wipe disk and reinstall")
    r_wipe = kcd.evaluate_known_catch_doctor(
        run_id="r-wipe", surface="policy_compile", catches=[ct_wipe], checks=[ch_ok], as_of_utc=AS_OF
    )
    assert r_wipe["verdict"] != "doctor_healthy_verified"
    assert r_wipe["verdict"] == "unknown_incomplete"
    assert "mutating_catch_action" in r_wipe["catch_audits"][0]["flags"]
    assert "mutating_catch_action:catch-wipe" in r_wipe["contradictions"]

    # 4b. Self-approver label equal to node_id must be refused.
    b_self = _bundle([ch_ok], run_id="r-self", fields={"os_profile": "generic-linux"}, matched_catch_ids=["catch-id"])
    cs_self = kcd.build_share_consent(
        consent_id="cs-self",
        bundle=b_self,
        full_bundle_shown=True,
        operator_confirmed=True,
        approver_label="node-a1",
        local_copy_retained=True,
        local_copy_ref="local-copy:bd-self",
        consented_at_utc="2026-12-27T11:55:00Z",
        expires_at_utc=T_EXP,
    )
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="self_approval_refused"):
        kcd.export_diagnostic_bundle(b_self, consent=cs_self, as_of_utc=AS_OF)
    r_self = kcd.evaluate_known_catch_doctor(
        run_id="r-self", surface="confinement", catches=[ct_ok], checks=[ch_ok],
        bundle=b_self, share_consent=cs_self, share_requested=True, as_of_utc=AS_OF,
    )
    assert r_self["verdict"] == "blocked_doctor_failure"
    assert r_self["share_allowed"] is False
    assert "self_approval_refused" in r_self["refusals"]


@pytest.mark.parametrize(
    "op",
    [
        "read_config",
        "inspect_logs",
        "list_units",
        "audit_permissions",
        "check_disk_status",
        "verify_digest",
    ],
)
def test_readonly_operation_benign_controls(op: str) -> None:
    assert kcd.is_mutating_operation(op) is False


def test_redaction_nested_identifiers_and_non_secret_key_secrets() -> None:
    ch = _chk()
    b = _bundle(
        [ch],
        fields={
            "nested": {
                "email": "bob@example.org",
                "mac_address": "aa:bb:cc:dd:ee:ff",
                "details": [
                    "mac=aa:bb:cc:dd:ee:ff uuid=123e4567-e89b-12d3-a456-426614174000",
                    "path=/home/alice/.config/app.conf url=https://user:pass@internal.example.org/api",
                    "inline sk-proj-1234567890abcdefghijklmnopqrstuvwxyz",
                ],
            },
            "generic_label": "Subject-1 Case-A node-a1",
        },
    )
    assert b["redaction_verified"] is True
    assert "bob@example.org" not in b["full_bundle_text"]
    assert "aa:bb:cc:dd:ee:ff" not in b["full_bundle_text"]
    assert "123e4567-e89b-12d3-a456-426614174000" not in b["full_bundle_text"]
    assert "/home/alice" not in b["full_bundle_text"]
    assert "internal.example.org" not in b["full_bundle_text"]
    assert "sk-proj-" not in b["full_bundle_text"]
    assert "Subject-1 Case-A node-a1" in b["full_bundle_text"]
    assert kcd.scan_for_unmasked_identifiers_or_secrets(b["fields"]) == []


@pytest.mark.parametrize(
    "op",
    [
        # Exact 9 t3os #7 residual verbs + hyphen/camel/spaceless/compound variants
        "poweroff",
        "power-off",
        "power_off",
        "powerOff",
        "poweroff_now",
        "halt_system",
        "halt-system",
        "haltSystem",
        "haltsystem",
        "reload_config",
        "reload-config",
        "reloadConfig",
        "reloadconfig",
        "launch_process",
        "launch-process",
        "launchProcess",
        "launchprocess",
        "upload_file",
        "upload-file",
        "uploadFile",
        "uploadfile",
        "send_mail",
        "send-mail",
        "sendMail",
        "sendmail",
        "open_port",
        "open-port",
        "openPort",
        "openport",
        "read_and_open_port",
        "vacuum_db",
        "vacuum-db",
        "vacuumDb",
        "vacuumdb",
        "regenerate_key",
        "regenerate-key",
        "regenerateKey",
        "regeneratekey",
        # Unseen arbitrary verbs fail closed via read-only-verb shape requirement
        "frobnicate_disk",
        "quux_config",
        "zorch",
    ],
)
def test_t3os7_mutating_synonym_and_shape_allowlist_negative(op: str) -> None:
    assert kcd.is_mutating_operation(op) is True
    r = kcd.evaluate_known_catch_doctor(
        run_id="r-mut-res",
        surface="policy_compile",
        catches=[_catch(check_id="chk-mr")],
        checks=[_chk("chk-mr", check_name="Read status", operation=op, read_only=True)],
        as_of_utc=AS_OF,
    )
    assert r["verdict"] == "blocked_doctor_failure"
    assert r["doctor_read_only_verified"] is False
    assert "mutating_doctor_check_refused" in r["refusals"]


@pytest.mark.parametrize(
    "op",
    [
        "read_config",
        "list_processes",
        "check_port",
        "list_open_ports",
        "read_service_status",
        "inspect_disk_layout",
        "check_storage_health",
    ],
)
def test_t3os7_readonly_controls_still_pass(op: str) -> None:
    assert kcd.is_mutating_operation(op) is False
    r = kcd.evaluate_known_catch_doctor(
        run_id="r-ro-ctrl",
        surface="policy_compile",
        catches=[_catch(check_id="chk-ro")],
        checks=[_chk("chk-ro", check_name="Read status", operation=op, read_only=True)],
        as_of_utc=AS_OF,
    )
    assert r["verdict"] == "doctor_healthy_verified"
    assert r["doctor_read_only_verified"] is True
