"""Core unit tests & full negative-test matrix for t3os #5 unattended readiness and crash-loop recovery."""

from __future__ import annotations

import copy
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import unattended_recovery as ur  # noqa: E402

AS_OF = "2026-12-27T12:00:00Z"
T_OK = "2026-12-27T11:50:00Z"
T_STALE = "2026-12-20T00:00:00Z"
FUTURE_AS_OF = "2099-01-01T00:00:00Z"


def _ready_checks(**overrides: str | None) -> dict[str, str | None]:
    base: dict[str, str | None] = {
        "identity": "pass",
        "tools": "pass",
        "network": "pass",
        "surface": "pass",
    }
    base.update(overrides)
    return base


def _readiness(
    readiness_id: str = "rd-1",
    node_id: str = "node-a1",
    recorded_at_utc: str = T_OK,
    checks: dict[str, str | None] | None = None,
    **extra: object,
) -> dict:
    kw: dict[str, object] = {
        "readiness_id": readiness_id,
        "node_id": node_id,
        "checks": checks if checks is not None else _ready_checks(),
        "recorded_at_utc": recorded_at_utc,
    }
    kw.update(extra)
    return ur.build_readiness_record(**kw)  # type: ignore[arg-type]


def _identity(
    identity_id: str = "id-1",
    node_id: str = "node-a1",
    expected_hostname: str = "host-a1",
    expected_build_id: str = "build-100",
    observed_hostname: str | None = "host-a1",
    observed_build_id: str | None = "build-100",
    recorded_at_utc: str = T_OK,
    **extra: object,
) -> dict:
    kw: dict[str, object] = {
        "identity_id": identity_id,
        "node_id": node_id,
        "expected_hostname": expected_hostname,
        "expected_build_id": expected_build_id,
        "observed_hostname": observed_hostname,
        "observed_build_id": observed_build_id,
        "recorded_at_utc": recorded_at_utc,
    }
    kw.update(extra)
    return ur.build_identity_verification(**kw)  # type: ignore[arg-type]


def _wait_ok() -> dict:
    return ur.build_wait_record(
        wait_id="wt-ok",
        success_patterns=["SETUP_READY"],
        failure_patterns=["SETUP_FAILED", "FATAL_ERROR"],
        observed_lines=["starting setup", "SETUP_READY"],
        elapsed_seconds=45,
        timeout_seconds=300,
        timed_out=False,
        reported_outcome="success",
        stopped_on="success",
    )


def test_benign_ready_verified_shuffled_and_floors() -> None:
    rd = _readiness()
    ident = _identity(delivery_attempted=True, credentials_delivered=True, delivery_order="check_then_deliver")
    s1 = ur.build_step_record(step_id="step-1", order=1, status="completed", destructive=True, prior_completed=True, executed_on_resume=False, attempt_count=1)
    s2 = ur.build_step_record(step_id="step-2", order=2, status="completed", destructive=False, prior_completed=False, executed_on_resume=True, attempt_count=1)
    e1 = ur.build_recovery_event(event_id="ev-1", seq=1, kind="resume", recorded_at_utc=T_OK, reason="resumed incomplete step")
    e2 = ur.build_recovery_event(event_id="ev-2", seq=2, kind="healthy", recorded_at_utc=T_OK)
    wt = _wait_ok()

    r = ur.evaluate_unattended_recovery(
        run_id="r-ok",
        surface="step_budget",
        node_id="node-a1",
        readiness=rd,
        identity=ident,
        steps=[s1, s2],
        events=[e1, e2],
        wait_record=wt,
        as_of_utc=AS_OF,
        policy=None,
    )
    assert r["verdict"] == "ready_verified"
    assert r["ready"] is True
    assert r["claim_blocked"] is False
    assert r["partial"] is False
    assert r["status_severity"] == "working"
    assert r["status_code"] == "READY_VERIFIED"
    assert r["human_action"] is None
    assert r["status_freshness"] == "current"
    assert r["identity_verified"] is True
    assert r["credentials_delivery_allowed"] is True
    assert r["credentials_delivered"] is True
    assert r["breaker_state"] == "closed"
    assert r["breaker_tripped"] is False
    assert r["wait_outcome"] == "success"
    assert r["absence_claimable"] is False
    assert r["fleet_wide_verified"] is False
    assert r["denominator"]["pass_check_count"] == 4
    assert r["denominator"]["dropped_check_count"] == 0
    assert r["denominator"]["dropped_step_count"] == 0

    # Shuffled steps/events produce identical report and seal.
    sh_s = [s2, s1]
    sh_e = [e2, e1]
    random.Random(3).shuffle(sh_s)
    random.Random(5).shuffle(sh_e)
    r_sh = ur.evaluate_unattended_recovery(
        run_id="r-ok",
        surface="step_budget",
        node_id="node-a1",
        readiness=rd,
        identity=ident,
        steps=sh_s,
        events=sh_e,
        wait_record=wt,
        as_of_utc=AS_OF,
    )
    assert r_sh == r
    assert r_sh["evaluation_seal"] == r["evaluation_seal"]

    # Source re-derivation passes through KG and all wired projections.
    src = {
        "run_id": "r-ok",
        "surface": "step_budget",
        "node_id": "node-a1",
        "readiness": rd,
        "identity": ident,
        "steps": [s1, s2],
        "events": [e1, e2],
        "wait_record": wt,
        "as_of_utc": AS_OF,
    }
    assert ur.verify_unattended_recovery(r, **src)["verification_mode"] == "source_rederived"
    kg = ur.export_unattended_recovery_kg_triples(r, verify_source=src)
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    for fn in (ur.project_to_step_budget, ur.project_to_steering_inbox, ur.project_to_policy_compile):
        p = fn(r, verify_source=src)
        assert p["export_verification"] == "source_rederived"
        assert p["source_binding_verified"] is True
        assert p["absence_claimable"] is False

    # Boundary values at policy floors accepted.
    fpol = ur.validate_policy(
        {
            "max_restart_budget": 1,
            "max_wait_timeout_seconds": 1,
            "max_record_age_seconds": 60,
            "max_steps": 1,
        }
    )
    rd_f = _readiness(recorded_at_utc="2026-12-27T11:59:00Z")
    id_f = _identity(recorded_at_utc="2026-12-27T11:59:00Z")
    wt_f = ur.build_wait_record(
        wait_id="wt-f", success_patterns=["OK"], failure_patterns=["FAIL"],
        observed_lines=["OK"], elapsed_seconds=1, timeout_seconds=1,
        timed_out=False, reported_outcome="success", stopped_on="success",
    )
    r_f = ur.evaluate_unattended_recovery(
        run_id="r-fl", surface="policy_compile", node_id="node-a1",
        readiness=rd_f, identity=id_f, wait_record=wt_f, as_of_utc=AS_OF, policy=fpol,
    )
    assert r_f["verdict"] == "ready_verified"


def test_tailored_abuse_identity_unknown_crash_loop_resume_wait_stale_and_tools() -> None:
    # 1. Identity mismatch still receives credentials -> blocked.
    ident_bad = _identity(
        observed_hostname="host-wrong",
        observed_build_id="build-999",
        delivery_attempted=True,
        credentials_delivered=True,
        delivery_order="check_then_deliver",
    )
    r_im = ur.evaluate_unattended_recovery(
        run_id="r-im", surface="steering_inbox", readiness=_readiness(), identity=ident_bad, as_of_utc=AS_OF
    )
    assert r_im["verdict"] == "blocked_recovery_violation"
    assert r_im["status_severity"] == "broken"
    assert r_im["status_code"] == "BROKEN_CREDENTIAL_DELIVERY_VIOLATION"
    assert "credentials_delivered_on_unverified_identity" in r_im["refusals"]

    # 2. Deliver-then-check even on matching identity -> blocked.
    ident_dtc = _identity(delivery_attempted=True, credentials_delivered=True, delivery_order="deliver_then_check")
    r_dtc = ur.evaluate_unattended_recovery(
        run_id="r-dtc", surface="steering_inbox", readiness=_readiness(), identity=ident_dtc, as_of_utc=AS_OF
    )
    assert r_dtc["verdict"] == "blocked_recovery_violation"
    assert "credentials_delivered_before_identity_check" in r_dtc["refusals"]

    # 3. Identity mismatch with delivery refused -> unknown_incomplete, needs_human.
    ident_ref = _identity(observed_hostname="host-wrong", delivery_attempted=True, credentials_delivered=False)
    r_ir = ur.evaluate_unattended_recovery(
        run_id="r-ir", surface="steering_inbox", readiness=_readiness(checks=_ready_checks(identity="fail")), identity=ident_ref, as_of_utc=AS_OF
    )
    assert r_ir["verdict"] == "unknown_incomplete"
    assert r_ir["status_severity"] == "needs_human"
    assert r_ir["status_code"] == "NEEDS_HUMAN_IDENTITY_MISMATCH"
    assert r_ir["credentials_delivery_allowed"] is False
    assert r_ir["human_action"]

    # 4. Unknown check read ready -> never ready, contradiction named.
    rd_unk = _readiness(checks=_ready_checks(network="unknown"), declared_label="ready", declared_status_code="READY_VERIFIED", declared_severity="working")
    r_unk = ur.evaluate_unattended_recovery(
        run_id="r-unk", surface="steering_inbox", readiness=rd_unk, identity=_identity(), as_of_utc=AS_OF
    )
    assert r_unk["verdict"] == "unknown_incomplete"
    assert r_unk["ready"] is False
    assert "network" in r_unk["unknown_checks"]
    assert "favourable_label_ready_contradicts_unknown_incomplete" in r_unk["contradictions"]
    assert "declared_status_code_READY_VERIFIED_contradicts_NEEDS_HUMAN_INCOMPLETE_EVIDENCE" in r_unk["contradictions"]
    assert "declared_severity_working_contradicts_needs_human" in r_unk["contradictions"]

    # 5. Incomplete tools install -> explicit screen state, never complete.
    rd_tools = _readiness(checks=_ready_checks(tools="fail"), declared_label="complete")
    r_tools = ur.evaluate_unattended_recovery(
        run_id="r-tools", surface="steering_inbox", readiness=rd_tools, identity=_identity(), as_of_utc=AS_OF
    )
    assert r_tools["verdict"] == "unknown_incomplete"
    assert r_tools["incomplete_tools_state"] is True
    assert r_tools["status_severity"] == "needs_human"
    assert r_tools["status_code"] == "INCOMPLETE_TOOLS_INSTALL"
    assert r_tools["human_action"]
    assert "incomplete_tools_presented_complete" in r_tools["contradictions"]

    # 6. Crash loop trips breaker cleanly to stopped_declared at budget.
    evs_trip = [
        ur.build_recovery_event(event_id="c1", seq=1, kind="crash", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="r1", seq=2, kind="restart", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="c2", seq=3, kind="crash", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="r2", seq=4, kind="restart", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="c3", seq=5, kind="hang", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="r3", seq=6, kind="restart", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="bt", seq=7, kind="breaker_trip", recorded_at_utc=T_OK),
    ]
    r_trip = ur.evaluate_unattended_recovery(
        run_id="r-trip", surface="step_budget", readiness=_readiness(), identity=_identity(), events=evs_trip, as_of_utc=AS_OF
    )
    assert r_trip["verdict"] == "stopped_declared_breaker"
    assert r_trip["breaker_state"] == "stopped_declared"
    assert r_trip["breaker_tripped"] is True
    assert r_trip["status_severity"] == "needs_human"
    assert r_trip["status_code"] == "NEEDS_HUMAN_CRASH_LOOP_STOPPED"
    assert r_trip["human_action"]

    # Unbounded restart past budget -> blocked.
    evs_unb = evs_trip + [ur.build_recovery_event(event_id="r4", seq=8, kind="restart", recorded_at_utc=T_OK)]
    r_unb = ur.evaluate_unattended_recovery(
        run_id="r-unb", surface="step_budget", readiness=_readiness(), identity=_identity(), events=evs_unb, as_of_utc=AS_OF
    )
    assert r_unb["verdict"] == "blocked_recovery_violation"
    assert "crash_loop_unbounded_restart_refused" in r_unb["refusals"]
    assert r_unb["status_code"] == "BROKEN_UNBOUNDED_RESTART"

    # 7. Resume repeats completed destructive step -> blocked.
    s_rep = ur.build_step_record(
        step_id="step-format", order=1, status="completed", destructive=True,
        prior_completed=True, executed_on_resume=True, attempt_count=2,
    )
    r_rep = ur.evaluate_unattended_recovery(
        run_id="r-rep", surface="step_budget", readiness=_readiness(), identity=_identity(), steps=[s_rep], as_of_utc=AS_OF
    )
    assert r_rep["verdict"] == "blocked_recovery_violation"
    assert "resume_repeated_completed_destructive_step" in r_rep["refusals"]
    assert r_rep["repeated_completed_steps"] == ["step-format"]

    # 8. Failure text ignored by waiter -> blocked.
    wt_ign = ur.build_wait_record(
        wait_id="wt-ign", success_patterns=["READY"], failure_patterns=["PANIC"],
        observed_lines=["booting", "PANIC: disk full", "READY"],
        elapsed_seconds=30, timeout_seconds=300, timed_out=False,
        reported_outcome="success", stopped_on="success",
    )
    r_ign = ur.evaluate_unattended_recovery(
        run_id="r-ign", surface="policy_compile", readiness=_readiness(), identity=_identity(), wait_record=wt_ign, as_of_utc=AS_OF
    )
    assert r_ign["verdict"] == "blocked_recovery_violation"
    assert r_ign["wait_outcome"] == "failure"
    assert "waiter_ignored_failure_text" in r_ign["refusals"]

    # Timeout claimed success -> blocked.
    wt_tmo_ok = ur.build_wait_record(
        wait_id="wt-tmo-ok", success_patterns=["READY"], failure_patterns=["FAIL"],
        observed_lines=["still working"], elapsed_seconds=300, timeout_seconds=300,
        timed_out=True, reported_outcome="success", stopped_on="success",
    )
    r_tmo_ok = ur.evaluate_unattended_recovery(
        run_id="r-tmo-ok", surface="policy_compile", readiness=_readiness(), identity=_identity(), wait_record=wt_tmo_ok, as_of_utc=AS_OF
    )
    assert r_tmo_ok["verdict"] == "blocked_recovery_violation"
    assert r_tmo_ok["wait_outcome"] == "unknown"
    assert "wait_timeout_claimed_success" in r_tmo_ok["refusals"]

    # Honest timeout -> unknown, never success-by-silence.
    wt_tmo = ur.build_wait_record(
        wait_id="wt-tmo", success_patterns=["READY"], failure_patterns=["FAIL"],
        observed_lines=["still working"], elapsed_seconds=300, timeout_seconds=300,
        timed_out=True, reported_outcome="unknown", stopped_on="timeout",
    )
    r_tmo = ur.evaluate_unattended_recovery(
        run_id="r-tmo", surface="policy_compile", readiness=_readiness(), identity=_identity(), wait_record=wt_tmo, as_of_utc=AS_OF
    )
    assert r_tmo["verdict"] == "unknown_incomplete"
    assert r_tmo["wait_outcome"] == "unknown"
    assert r_tmo["status_code"] == "NEEDS_HUMAN_WAIT_TIMEOUT"

    # 9. Stale ready record presented current -> stale, never ready, contradiction named.
    rd_st = _readiness(recorded_at_utc=T_STALE, declared_label="current")
    id_st = _identity(recorded_at_utc=T_STALE)
    r_st = ur.evaluate_unattended_recovery(
        run_id="r-st", surface="policy_compile", readiness=rd_st, identity=id_st, as_of_utc=AS_OF
    )
    assert r_st["verdict"] == "unknown_incomplete"
    assert r_st["is_stale"] is True
    assert r_st["status_freshness"] == "stale"
    assert r_st["status_code"] == "NEEDS_HUMAN_STALE_STATUS"
    assert "stale_record_presented_current" in r_st["contradictions"]


def test_missing_empty_null_type_coercion_scope_and_policy_floors() -> None:
    # No input -> unknown_incomplete.
    r_none = ur.evaluate_unattended_recovery()
    assert r_none["verdict"] == "unknown_incomplete"
    assert r_none["ready"] is False
    assert r_none["absence_claimable"] is False
    assert r_none["status_severity"] == "needs_human"
    assert r_none["human_action"]

    # Empty checks mapping -> all 4 unknown.
    rd_empty = _readiness(checks={})
    r_emp = ur.evaluate_unattended_recovery(run_id="r-emp", surface="step_budget", readiness=rd_empty, identity=_identity(), as_of_utc=AS_OF)
    assert r_emp["verdict"] == "unknown_incomplete"
    assert r_emp["denominator"]["unknown_check_count"] == 4
    assert r_emp["denominator"]["present_check_count"] == 0

    # Strict JSON & type coercion traps.
    with pytest.raises(ur.UnattendedRecoveryFailure, match="duplicate_json_key"):
        ur.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(ur.UnattendedRecoveryFailure, match="non_finite_json"):
        ur.strict_loads('{"x": NaN}')
    for bad_b in (True, False, 0, -1, 1.5, "3", 10**400, None):
        with pytest.raises(ur.UnattendedRecoveryFailure):
            ur.validate_policy({"max_restart_budget": bad_b})
    with pytest.raises(ur.UnattendedRecoveryFailure, match="out_of_bounds"):
        ur.validate_policy({"max_restart_budget": 11})
    with pytest.raises(ur.UnattendedRecoveryFailure, match="invalid_timestamp"):
        ur.parse_iso_utc(12345, "ts")

    # Policy floors & unknown keys.
    for flag in ur.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(ur.UnattendedRecoveryFailure, match="policy_floor_violation"):
            ur.validate_policy({flag: True})
        with pytest.raises(ur.UnattendedRecoveryFailure, match="null_policy_field"):
            ur.validate_policy({flag: None})
        with pytest.raises(ur.UnattendedRecoveryFailure, match="type_error"):
            ur.validate_policy({flag: "false"})
    with pytest.raises(ur.UnattendedRecoveryFailure, match="unknown_key"):
        ur.validate_policy({"skip_all_checks": True})
    assert ur.validate_policy(None) == ur.DEFAULT_POLICY

    # Scope checks (including t3os #5 Item 0 synonyms and adjacent concatenated forms).
    for sc in (
        "fleetwhole",
        "wholething",
        "planetwide",
        "allinclusive",
        "everyrecord",
        "entirearchive",
        "nationwide",
        "universal",
        "countrywide",
        "everyitem",
        "wholearchive",
        "entirebackup",
    ):
        r_sc = ur.evaluate_unattended_recovery(
            run_id="r-sc", surface="policy_compile", readiness=_readiness(), identity=_identity(), wait_record=_wait_ok(), as_of_utc=AS_OF, declared_scope=sc
        )
        assert r_sc["verdict"] == "blocked_recovery_violation", sc
        assert "subset_presented_as_fleet_whole" in r_sc["contradictions"]
    for benign_sc in ("totality", "subtotal", "subset_sample"):
        assert (
            ur.evaluate_unattended_recovery(
                run_id="r-sc-ok", surface="policy_compile", readiness=_readiness(), identity=_identity(), wait_record=_wait_ok(), as_of_utc=AS_OF, declared_scope=benign_sc
            )["verdict"]
            == "ready_verified"
        )


def test_duplicates_forgery_replay_and_card_parity() -> None:
    rd = _readiness()
    ident = _identity()
    s1 = ur.build_step_record(step_id="st-1", order=1, status="completed")
    r_dup = ur.evaluate_unattended_recovery(
        run_id="r-dup", surface="step_budget", readiness=rd, identity=ident, steps=[s1, copy.deepcopy(s1)], as_of_utc=AS_OF
    )
    assert r_dup["verdict"] == "unknown_incomplete"
    assert r_dup["denominator"]["duplicate_step_count"] == 1

    s1_bad = ur.build_step_record(step_id="st-1", order=1, status="failed")
    with pytest.raises(ur.UnattendedRecoveryFailure, match="duplicate_step_conflict"):
        ur.evaluate_unattended_recovery(
            run_id="r-cdup", surface="step_budget", readiness=rd, identity=ident, steps=[s1, s1_bad], as_of_utc=AS_OF
        )

    r_ok = ur.evaluate_unattended_recovery(run_id="r-base", surface="step_budget", readiness=rd, identity=ident, wait_record=_wait_ok(), as_of_utc=AS_OF)

    # Missing seal (never raw KeyError), cross-surface replay, post-seal edit, re-sealed flips.
    with pytest.raises(ur.UnattendedRecoveryFailure, match="missing_report_fields"):
        ur.export_unattended_recovery_kg_triples({"run_id": "missing"})
    with pytest.raises(ur.UnattendedRecoveryFailure, match="replay_mismatch"):
        ur.verify_unattended_recovery(r_ok, surface="steering_inbox")
    edited = copy.deepcopy(r_ok)
    edited["ready"] = False
    with pytest.raises(ur.UnattendedRecoveryFailure, match="forged_evaluation_seal"):
        ur.verify_unattended_recovery(edited)

    for mut in (
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r.update({"fleet_wide_verified": True}),
        lambda r: r.update({"policy": None}),
        lambda r: r.update({"extra_smuggled": 1}),
        lambda r: r.update({"as_of_utc": FUTURE_AS_OF}),
        lambda r: r["denominator"].update({"dropped_check_count": 1}),
        lambda r: r["denominator"].update({"pass_check_count": 0}),
        lambda r: r.update({"breaker_tripped": True, "breaker_state": "closed"}),
        lambda r: r.update({"status_severity": "needs_human", "human_action": None}),
    ):
        forged = copy.deepcopy(r_ok)
        mut(forged)
        forged["evaluation_seal"] = ur.compute_evaluation_seal(forged)
        for fn in (
            ur.verify_unattended_recovery,
            ur.export_unattended_recovery_kg_triples,
            ur.project_to_step_budget,
            ur.project_to_steering_inbox,
            ur.project_to_policy_compile,
        ):
            with pytest.raises(ur.UnattendedRecoveryFailure):
                fn(forged)

    # Consistent re-seal flipping blocked_recovery_violation -> ready_verified rejected by source re-derivation!
    ident_bad = _identity(observed_hostname="wrong", delivery_attempted=True, credentials_delivered=True)
    r_blk = ur.evaluate_unattended_recovery(run_id="r-blk", surface="steering_inbox", readiness=rd, identity=ident_bad, as_of_utc=AS_OF)
    forged_flip = copy.deepcopy(r_blk)
    forged_flip.update(
        {
            "verdict": "ready_verified",
            "ready": True,
            "claim_blocked": False,
            "partial": False,
            "status_severity": "working",
            "status_code": "READY_VERIFIED",
            "human_action": None,
            "identity_verified": True,
            "refusals": [],
            "reasons": [],
            "contradictions": [],
            "label_contradicts_shape": False,
        }
    )
    forged_flip["evaluation_seal"] = ur.compute_evaluation_seal(forged_flip)
    with pytest.raises(ur.UnattendedRecoveryFailure, match="rederivation_mismatch"):
        ur.verify_unattended_recovery(forged_flip, run_id="r-blk", surface="steering_inbox", readiness=rd, identity=ident_bad, as_of_utc=AS_OF)

    # No-source verify & projections labeled seal-only.
    assert ur.verify_unattended_recovery(r_ok)["verification_mode"] == "unverifiable_no_source_records"
    for fn in (ur.project_to_step_budget, ur.project_to_steering_inbox, ur.project_to_policy_compile):
        p = fn(r_ok)
        assert p["export_verification"] == "seal_and_shape_only_not_source_rederived"
        assert p["source_binding_verified"] is False

    # CARD parity across both copies.
    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for marker in (
        "_compose.unattended_recovery",
        "ready_verified",
        "stopped_declared_breaker",
        "unknown_incomplete",
        "blocked_recovery_violation",
        "live_systemd_sleep_inhibitor",
        "live_os_auto_restart_daemon",
        "live_ssh_credential_dispatcher",
        "live_background_pty_watcher",
    ):
        assert marker in c1


def test_t3os5_item0_residuals_terminal_crash_seq_scope_and_minors() -> None:
    rd = _readiness()
    ident = _identity(delivery_attempted=True, credentials_delivered=True, delivery_order="check_then_deliver")

    # 1. Terminal crash / hang (5 events, no restart/healthy) must not read ready.
    five_crashes = [ur.build_recovery_event(event_id=f"cr-{i}", seq=i, kind="crash", recorded_at_utc=T_OK) for i in range(1, 6)]
    r_cr = ur.evaluate_unattended_recovery(
        run_id="r-5crash", surface="step_budget", readiness=rd, identity=ident, events=five_crashes, as_of_utc=AS_OF
    )
    assert r_cr["verdict"] == "unknown_incomplete"
    assert r_cr["ready"] is False
    assert "terminal_crash_or_hang" in r_cr["reasons"]
    assert r_cr["status_code"] == "NEEDS_HUMAN_TERMINAL_CRASH_OR_HANG"

    five_hangs = [ur.build_recovery_event(event_id=f"hg-{i}", seq=i, kind="hang", recorded_at_utc=T_OK) for i in range(1, 6)]
    r_hg = ur.evaluate_unattended_recovery(
        run_id="r-5hang", surface="step_budget", readiness=rd, identity=ident, events=five_hangs, as_of_utc=AS_OF
    )
    assert r_hg["verdict"] == "unknown_incomplete"
    assert r_hg["ready"] is False
    assert "terminal_crash_or_hang" in r_hg["reasons"]

    # Control: crash-then-healthy stays clean (ready_verified).
    crash_then_healthy = [
        ur.build_recovery_event(event_id="ev-c1", seq=1, kind="crash", recorded_at_utc="2026-12-27T11:45:00Z"),
        ur.build_recovery_event(event_id="ev-h1", seq=2, kind="healthy", recorded_at_utc="2026-12-27T11:50:00Z"),
    ]
    r_cth = ur.evaluate_unattended_recovery(
        run_id="r-cth", surface="step_budget", readiness=rd, identity=ident, events=crash_then_healthy, as_of_utc=AS_OF
    )
    assert r_cth["verdict"] == "ready_verified"
    assert r_cth["ready"] is True

    # 2. Event sequence integrity: gap 1->99, duplicate seq with different kinds, reversed timestamp.
    ev_gap = [
        ur.build_recovery_event(event_id="ev-g1", seq=1, kind="resume", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="ev-g2", seq=99, kind="healthy", recorded_at_utc=T_OK),
    ]
    r_gap = ur.evaluate_unattended_recovery(
        run_id="r-egap", surface="step_budget", readiness=rd, identity=ident, events=ev_gap, as_of_utc=AS_OF
    )
    assert r_gap["verdict"] == "unknown_incomplete"
    assert r_gap["ready"] is False
    assert "event_sequence_gap" in r_gap["reasons"]

    ev_dupseq = [
        ur.build_recovery_event(event_id="ev-d1", seq=1, kind="crash", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="ev-d2", seq=1, kind="healthy", recorded_at_utc=T_OK),
    ]
    r_dupseq = ur.evaluate_unattended_recovery(
        run_id="r-edupseq", surface="step_budget", readiness=rd, identity=ident, events=ev_dupseq, as_of_utc=AS_OF
    )
    assert r_dupseq["verdict"] == "blocked_recovery_violation"
    assert r_dupseq["ready"] is False
    assert "duplicate_event_seq" in r_dupseq["refusals"]

    ev_rev = [
        ur.build_recovery_event(event_id="ev-r1", seq=1, kind="resume", recorded_at_utc="2026-12-27T11:55:00Z"),
        ur.build_recovery_event(event_id="ev-r2", seq=2, kind="healthy", recorded_at_utc="2026-12-27T11:50:00Z"),
    ]
    r_rev = ur.evaluate_unattended_recovery(
        run_id="r-erev", surface="step_budget", readiness=rd, identity=ident, events=ev_rev, as_of_utc=AS_OF
    )
    assert r_rev["verdict"] == "blocked_recovery_violation"
    assert r_rev["ready"] is False
    assert "event_sequence_timestamp_reversed" in r_rev["refusals"]

    # 3. Minors: delivery_attempted=False + credentials_delivered=True; empty denominator; step order gap 1->99.
    ident_contradict = _identity(delivery_attempted=False, credentials_delivered=True, delivery_order="check_then_deliver")
    r_ic = ur.evaluate_unattended_recovery(
        run_id="r-ic", surface="steering_inbox", readiness=rd, identity=ident_contradict, wait_record=_wait_ok(), as_of_utc=AS_OF
    )
    assert r_ic["verdict"] == "blocked_recovery_violation"
    assert r_ic["ready"] is False
    assert "credentials_delivered_without_attempt" in r_ic["refusals"]
    assert "credentials_delivered_true_with_delivery_attempted_false" in r_ic["contradictions"]

    r_empty = ur.evaluate_unattended_recovery(
        run_id="r-empty-ev", surface="step_budget", readiness=rd, identity=ident, as_of_utc=AS_OF
    )
    assert r_empty["verdict"] == "unknown_incomplete"
    assert r_empty["ready"] is False
    assert "empty_execution_evidence" in r_empty["reasons"]
    assert r_empty["status_code"] == "NEEDS_HUMAN_EMPTY_EVIDENCE"

    st_gap = [
        ur.build_step_record(step_id="st-1", order=1, status="completed"),
        ur.build_step_record(step_id="st-99", order=99, status="completed"),
    ]
    r_sgap = ur.evaluate_unattended_recovery(
        run_id="r-sgap", surface="step_budget", readiness=rd, identity=ident, steps=st_gap, as_of_utc=AS_OF
    )
    assert r_sgap["verdict"] == "unknown_incomplete"
    assert r_sgap["ready"] is False
    assert "step_order_gap" in r_sgap["reasons"]
    assert r_sgap["status_code"] == "NEEDS_HUMAN_STEP_ORDER_GAP"

    # Forged re-seal claiming ready_verified over terminal crash / seq gap / empty evidence / step gap must fail verification!
    for bad_audit_mut in (
        lambda r: r.update({"event_audits": [{"event_id": "c1", "seq": 1, "kind": "crash", "recorded_at_utc": T_OK, "event_sealed": True}]}),
        lambda r: r.update({"event_audits": [{"event_id": "g1", "seq": 1, "kind": "resume", "recorded_at_utc": T_OK, "event_sealed": True}, {"event_id": "g2", "seq": 99, "kind": "healthy", "recorded_at_utc": T_OK, "event_sealed": True}]}),
        lambda r: r.update({"step_audits": [{"step_id": "s1", "order": 1, "status": "completed", "destructive": False, "prior_completed": False, "executed_on_resume": False, "attempt_count": 1, "step_sealed": True, "flags": []}, {"step_id": "s9", "order": 99, "status": "completed", "destructive": False, "prior_completed": False, "executed_on_resume": False, "attempt_count": 1, "step_sealed": True, "flags": []}]}),
        lambda r: r.update({"wait_outcome": None, "step_audits": [], "event_audits": []}),
    ):
        forged = copy.deepcopy(r_cth)
        bad_audit_mut(forged)
        forged["denominator"]["event_count"] = len(forged["event_audits"])
        forged["denominator"]["crash_count"] = sum(1 for e in forged["event_audits"] if e["kind"] == "crash")
        forged["denominator"]["step_count"] = len(forged["step_audits"])
        forged["denominator"]["completed_step_count"] = len(forged["step_audits"])
        forged["evaluation_seal"] = ur.compute_evaluation_seal(forged)
        with pytest.raises(ur.UnattendedRecoveryFailure, match="rederivation_mismatch"):
            ur.verify_unattended_recovery(forged)
