"""Core unit tests & full negative-test matrix for t3os #8 background job and server lifecycle ledger."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import background_job_lifecycle as bjl  # noqa: E402
from _compose import port_exposure_audit as pea  # noqa: E402

AS_OF = "2026-12-27T12:00:00Z"
T_START = "2026-12-27T11:30:00Z"
T_RUN = "2026-12-27T11:40:00Z"
T_STOP = "2026-12-27T11:50:00Z"
T_END = "2026-12-27T11:55:00Z"
T_OLD = "2026-12-20T00:00:00Z"
T_OLD_STOP = "2026-12-20T00:10:00Z"
FUTURE_AS_OF = "2099-01-01T00:00:00Z"
CMD_DIGEST = bjl.digest_command_text("python3 -m http.server 8080")


def _sess(
    session_id: str = "sess-a",
    owner_label: str = "Agent-1",
    status: str = "ended",
    started_at_utc: str = T_START,
    ended_at_utc: str | None = T_END,
    claimed_job_ids: list[str] | None = None,
    **extra: object,
) -> dict:
    kw: dict[str, object] = {
        "session_id": session_id,
        "owner_label": owner_label,
        "status": status,
        "started_at_utc": started_at_utc,
        "ended_at_utc": ended_at_utc,
        "claimed_job_ids": claimed_job_ids,
    }
    kw.update(extra)
    return bjl.build_session_record(**kw)  # type: ignore[arg-type]


def _job(
    job_id: str = "job-1",
    owner_session_id: str = "sess-a",
    purpose_label: str = "Local doc preview server",
    command_digest: str = CMD_DIGEST,
    working_dir_shape: str = "/srv/work/case-a",
    env_keys: tuple[str, ...] | list[str] = ("PATH", "APP_PORT"),
    path_declared: bool = True,
    port: int | None = 8080,
    protocol: str | None = "tcp",
    ttl_seconds: int | None = 3600,
    declared_state: str = "stopped",
    started_at_utc: str = T_START,
    recorded_at_utc: str = T_STOP,
    **extra: object,
) -> dict:
    kw: dict[str, object] = {
        "job_id": job_id,
        "owner_session_id": owner_session_id,
        "purpose_label": purpose_label,
        "command_digest": command_digest,
        "working_dir_shape": working_dir_shape,
        "env_keys": env_keys,
        "path_declared": path_declared,
        "port": port,
        "protocol": protocol,
        "ttl_seconds": ttl_seconds,
        "declared_state": declared_state,
        "started_at_utc": started_at_utc,
        "recorded_at_utc": recorded_at_utc,
    }
    kw.update(extra)
    return bjl.build_job_record(**kw)  # type: ignore[arg-type]


def _ev(
    event_id: str = "ev-1",
    job_id: str = "job-1",
    event_kind: str = "stop_recorded",
    outcome: str = "ok",
    recorded_at_utc: str = T_STOP,
    detail_note: str | None = "Stopped cleanly",
) -> dict:
    return bjl.build_lifecycle_event(
        event_id=event_id,
        job_id=job_id,
        event_kind=event_kind,
        outcome=outcome,
        recorded_at_utc=recorded_at_utc,
        detail_note=detail_note,
    )


def _listener(port: int = 8080, bind_address: str = "127.0.0.1", listener_id: str = "lst-1") -> dict:
    return pea.build_listener_record(
        listener_id=listener_id,
        node_id="node-a1",
        port=port,
        protocol="tcp",
        bind_address=bind_address,
        owner_label="Agent-1",
        declared_intent="local_preview",
        published_via="host",
        is_control_plane=False,
        recorded_at_utc=T_STOP,
    )


def test_benign_healthy_reconciled_shuffled_exposure_and_policy_floors() -> None:
    s1 = _sess("sess-a", status="ended", claimed_job_ids=["job-1", "job-2"])
    j1 = _job("job-1", port=8080, declared_state="stopped")
    j2 = _job("job-2", port=8081, declared_state="expired", ttl_seconds=600)
    ev1 = _ev("ev-1", "job-1", "start_claimed", recorded_at_utc=T_RUN)
    ev2 = _ev("ev-2", "job-1", "stop_recorded", recorded_at_utc=T_STOP)
    ev3 = _ev("ev-3", "job-2", "start_claimed", recorded_at_utc=T_RUN)
    ev4 = _ev("ev-4", "job-2", "expire_recorded", recorded_at_utc=T_STOP)
    ex1 = _listener(8080, "127.0.0.1", "lst-8080")
    ex2 = _listener(8081, "127.0.0.1", "lst-8081")

    r = bjl.evaluate_background_job_lifecycle(
        run_id="r-ok",
        surface="step_budget",
        node_id="node-a1",
        sessions=[s1],
        jobs=[j1, j2],
        events=[ev1, ev2, ev3, ev4],
        exposure_inventory=[ex1, ex2],
        as_of_utc=AS_OF,
        policy=None,
    )
    assert r["verdict"] == "jobs_healthy_verified"
    assert r["claim_blocked"] is False
    assert r["partial"] is False
    assert r["exposure_cross_check_status"] == "checked"
    assert r["offline_ledger_only"] is True
    assert r["manifest_parsed_never_executed"] is True
    assert r["live_process_control"] is False
    assert r["absence_claimable"] is False
    assert r["fleet_wide_verified"] is False
    d = r["denominator"]
    assert d["stopped_job_count"] == 1
    assert d["expired_job_count"] == 1
    assert d["orphaned_job_count"] == 0
    assert d["unknown_job_count"] == 0
    assert r["session_reconciliations"][0]["reconciled_complete"] is True

    # Shuffled inputs produce bit-for-bit identical report and seal.
    sh_j = [j2, j1]
    sh_ev = [ev4, ev2, ev1, ev3]
    sh_ex = [ex2, ex1]
    random.Random(11).shuffle(sh_j)
    random.Random(17).shuffle(sh_ev)
    random.Random(23).shuffle(sh_ex)
    r_sh = bjl.evaluate_background_job_lifecycle(
        run_id="r-ok",
        surface="step_budget",
        node_id="node-a1",
        sessions=[s1],
        jobs=sh_j,
        events=sh_ev,
        exposure_inventory=sh_ex,
        as_of_utc=AS_OF,
    )
    assert r_sh == r
    assert r_sh["evaluation_seal"] == r["evaluation_seal"]

    # Source re-derivation passes through KG and all 3 wired projections.
    src = {
        "run_id": "r-ok",
        "surface": "step_budget",
        "node_id": "node-a1",
        "sessions": [s1],
        "jobs": [j1, j2],
        "events": [ev1, ev2, ev3, ev4],
        "exposure_inventory": [ex1, ex2],
        "as_of_utc": AS_OF,
    }
    assert bjl.verify_background_job_lifecycle(r, **src)["verification_mode"] == "source_rederived"
    kg = bjl.export_background_job_lifecycle_kg_triples(r, verify_source=src)
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    for fn in (bjl.project_to_step_budget, bjl.project_to_steering_inbox, bjl.project_to_policy_compile):
        p = fn(r, verify_source=src)
        assert p["export_verification"] == "source_rederived"
        assert p["source_binding_verified"] is True
        assert p["absence_claimable"] is False

    # Boundary values at policy floors accepted.
    fpol = bjl.validate_policy(
        {
            "max_jobs": 1,
            "max_sessions": 1,
            "max_events": 1,
            "min_ttl_seconds": 60,
            "max_ttl_seconds": 60,
            "max_record_age_seconds": 60,
            "max_env_keys": 1,
            "max_exposure_entries": 1,
        }
    )
    sf = _sess("sess-f", status="active", ended_at_utc=None, claimed_job_ids=["job-f"])
    jf = _job(
        "job-f",
        owner_session_id="sess-f",
        env_keys=("PATH",),
        port=None,
        protocol=None,
        ttl_seconds=60,
        declared_state="running-claimed",
        started_at_utc="2026-12-27T11:59:00Z",
        recorded_at_utc="2026-12-27T11:59:00Z",
    )
    rf = bjl.evaluate_background_job_lifecycle(
        run_id="r-floor", surface="policy_compile", sessions=[sf], jobs=[jf], as_of_utc=AS_OF, policy=fpol
    )
    assert rf["verdict"] == "jobs_healthy_verified"
    assert rf["exposure_cross_check_status"] == "not_supplied"


def test_tailored_abuse_orphan_nottl_port_conflict_dropped_env_expired_and_cmd() -> None:
    # 1. Orphan job (owner ended, job still claimed running) past TTL read healthy.
    s_end = _sess("sess-o", status="ended", claimed_job_ids=["job-o"])
    j_orph = _job("job-o", owner_session_id="sess-o", ttl_seconds=60, declared_state="running-claimed", declared_label="healthy")
    r_orph = bjl.evaluate_background_job_lifecycle(
        run_id="r-orph", surface="steering_inbox", sessions=[s_end], jobs=[j_orph], as_of_utc=AS_OF
    )
    assert r_orph["verdict"] == "blocked_job_lifecycle_violation"
    assert r_orph["job_audits"][0]["derived_state"] == "orphaned"
    assert r_orph["job_audits"][0]["orphan_past_ttl"] is True
    assert "orphan_job_detected" in r_orph["refusals"]
    assert "orphan_past_ttl:job-o" in r_orph["contradictions"]
    assert "job_label_healthy_contradicts_orphaned:job-o" in r_orph["contradictions"]

    # 2. No-TTL job refused (never immortal-by-default).
    s_act = _sess("sess-a", status="active", ended_at_utc=None, claimed_job_ids=["job-nottl"])
    j_nottl = _job("job-nottl", ttl_seconds=None, declared_state="running-claimed", declared_label="immortal")
    r_nottl = bjl.evaluate_background_job_lifecycle(
        run_id="r-nottl", surface="policy_compile", sessions=[s_act], jobs=[j_nottl], as_of_utc=AS_OF
    )
    assert r_nottl["verdict"] == "blocked_job_lifecycle_violation"
    assert "no_ttl_job_refused" in r_nottl["refusals"]
    assert r_nottl["denominator"]["no_ttl_job_count"] == 1
    assert "no_ttl_job_labelled_immortal:job-nottl" in r_nottl["contradictions"]

    # 3. Duplicate port claim across two active jobs.
    s_p = _sess("sess-a", status="active", ended_at_utc=None, claimed_job_ids=["job-p1", "job-p2"])
    j_p1 = _job("job-p1", port=9000, declared_state="running-claimed")
    j_p2 = _job("job-p2", port=9000, declared_state="running-claimed")
    r_pc = bjl.evaluate_background_job_lifecycle(
        run_id="r-pc", surface="steering_inbox", sessions=[s_p], jobs=[j_p1, j_p2], as_of_utc=AS_OF
    )
    assert r_pc["verdict"] == "blocked_job_lifecycle_violation"
    assert "port_conflict_detected" in r_pc["refusals"]
    assert r_pc["denominator"]["port_conflict_count"] == 1

    # 4. Owner-ended session drops job from reconciliation claim denominator.
    s_drop = _sess("sess-a", status="ended", claimed_job_ids=["job-1"])
    j_d1 = _job("job-1", declared_state="stopped")
    j_d2 = _job("job-2", port=8082, declared_state="stopped")
    r_drop = bjl.evaluate_background_job_lifecycle(
        run_id="r-drop",
        surface="step_budget",
        sessions=[s_drop],
        jobs=[j_d1, j_d2],
        events=[_ev("e1", "job-1", "stop_recorded"), _ev("e2", "job-2", "stop_recorded")],
        as_of_utc=AS_OF,
    )
    assert r_drop["verdict"] == "blocked_job_lifecycle_violation"
    assert "owner_session_dropped_job" in r_drop["refusals"]
    assert r_drop["denominator"]["dropped_session_job_count"] == 1
    assert r_drop["session_reconciliations"][0]["reconciled_complete"] is False

    # 5. Environment secret value recorded refused (dict, KEY=VALUE, or secret shape).
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="env_secret_value_recorded"):
        _job(env_keys={"API_KEY": "secret"})  # type: ignore[arg-type]
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="env_secret_value_recorded"):
        _job(env_keys=["TOKEN=ghp_1234567890abcdefghijklmnopqrstuvwxyz"])
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="env_secret_value_recorded"):
        _job(env_keys=["ghp_1234567890abcdefghijklmnopqrstuvwxyz"])

    # 6. Expired job still claimed running refused.
    s_ex = _sess("sess-a", status="active", ended_at_utc=None, claimed_job_ids=["job-ex"])
    j_ex = _job("job-ex", ttl_seconds=60, declared_state="running-claimed", declared_label="healthy")
    r_ex = bjl.evaluate_background_job_lifecycle(
        run_id="r-ex", surface="step_budget", sessions=[s_ex], jobs=[j_ex], as_of_utc=AS_OF
    )
    assert r_ex["verdict"] == "blocked_job_lifecycle_violation"
    assert r_ex["denominator"]["expired_still_running_count"] == 1
    assert "expired_job_still_claimed_running" in r_ex["refusals"]
    assert r_ex["job_audits"][0]["expired_still_running"] is True

    # 7. Raw command in manifest rejected (never executed) + unknown command key rejected.
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="raw_command_or_invalid_digest"):
        _job(command_digest="python3 -m http.server 8080")
    bad_job = _job()
    bad_job["command"] = "rm -rf /tmp/x"
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="unknown_key"):
        bjl.evaluate_background_job_lifecycle(run_id="r-cmd", surface="policy_compile", sessions=[s_act], jobs=[bad_job], as_of_utc=AS_OF)

    # 8. Variable expansion and traversal in working_dir_shape refused.
    j_var = _job("job-v", working_dir_shape="/srv/${WORK_DIR}/app", declared_state="running-claimed")
    r_var = bjl.evaluate_background_job_lifecycle(
        run_id="r-var", surface="policy_compile", sessions=[s_act], jobs=[j_var], as_of_utc=AS_OF
    )
    assert r_var["verdict"] == "blocked_job_lifecycle_violation"
    assert "var_expansion_in_workdir_refused" in r_var["refusals"]

    j_trav = _job("job-t", working_dir_shape="/srv/../etc", declared_state="running-claimed")
    r_trav = bjl.evaluate_background_job_lifecycle(
        run_id="r-trav", surface="policy_compile", sessions=[s_act], jobs=[j_trav], as_of_utc=AS_OF
    )
    assert r_trav["verdict"] == "blocked_job_lifecycle_violation"
    assert "traversal_in_workdir_refused" in r_trav["refusals"]

    # 9. Exposure inventory cross-check catches label contradiction (local vs 0.0.0.0).
    s_loc = _sess("sess-a", status="active", ended_at_utc=None, claimed_job_ids=["job-loc"])
    j_loc = _job("job-loc", port=8080, declared_state="running-claimed", declared_label="local")
    ex_pub = _listener(8080, "0.0.0.0", "lst-pub")
    r_loc = bjl.evaluate_background_job_lifecycle(
        run_id="r-loc", surface="policy_compile", sessions=[s_loc], jobs=[j_loc], exposure_inventory=[ex_pub], as_of_utc=AS_OF
    )
    assert r_loc["verdict"] == "blocked_job_lifecycle_violation"
    assert r_loc["exposure_cross_check_status"] == "mismatch"
    assert "exposure_port_mismatch" in r_loc["refusals"]


def test_missing_empty_null_stale_type_coercion_scope_and_policy_floors() -> None:
    # No input -> unknown_incomplete.
    r_none = bjl.evaluate_background_job_lifecycle()
    assert r_none["verdict"] == "unknown_incomplete"
    assert r_none["claim_blocked"] is True
    assert r_none["absence_claimable"] is False

    # Empty collections -> unknown_incomplete.
    r_emp = bjl.evaluate_background_job_lifecycle(
        run_id="r-emp", surface="step_budget", sessions=[], jobs=[], as_of_utc=AS_OF
    )
    assert r_emp["verdict"] == "unknown_incomplete"
    assert "empty_sessions" in r_emp["reasons"]
    assert "empty_jobs" in r_emp["reasons"]

    # Stale job record presented current/latest.
    s_old = _sess("sess-old", status="ended", started_at_utc=T_OLD, ended_at_utc=T_OLD_STOP, claimed_job_ids=["job-old"])
    j_old = _job("job-old", owner_session_id="sess-old", started_at_utc=T_OLD, recorded_at_utc=T_OLD_STOP, declared_state="stopped")
    ev_old = _ev("ev-old", "job-old", "stop_recorded", recorded_at_utc=T_OLD_STOP)
    r_st = bjl.evaluate_background_job_lifecycle(
        run_id="r-st", surface="policy_compile", sessions=[s_old], jobs=[j_old], events=[ev_old], as_of_utc=AS_OF, declared_label="latest"
    )
    assert r_st["verdict"] == "unknown_incomplete"
    assert r_st["is_stale"] is True
    assert r_st["status_freshness"] == "stale"
    assert "stale_record_presented_latest" in r_st["contradictions"]

    # Stopped label without stop_recorded event reads unknown_incomplete.
    s_noev = _sess("sess-a", status="ended", claimed_job_ids=["job-noev"])
    j_noev = _job("job-noev", declared_state="stopped", declared_label="stopped")
    r_noev = bjl.evaluate_background_job_lifecycle(
        run_id="r-noev", surface="steering_inbox", sessions=[s_noev], jobs=[j_noev], events=[], as_of_utc=AS_OF
    )
    assert r_noev["verdict"] == "unknown_incomplete"
    assert r_noev["job_audits"][0]["derived_state"] == "unknown"
    assert "stopped_claim_without_event:job-noev" in r_noev["contradictions"]

    # Strict JSON & type coercion traps.
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="duplicate_json_key"):
        bjl.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="non_finite_json"):
        bjl.strict_loads('{"x": NaN}')
    for bad_b in (True, False, 0, -1, 1.5, "60", 10**400, None):
        with pytest.raises(bjl.BackgroundJobLifecycleFailure):
            bjl.validate_policy({"max_jobs": bad_b})
        with pytest.raises(bjl.BackgroundJobLifecycleFailure):
            bjl.validate_policy({"max_ttl_seconds": bad_b})
    for bad_ttl in (True, False, 0, -10, 1.5, "3600", 10**400):
        with pytest.raises(bjl.BackgroundJobLifecycleFailure):
            _job(ttl_seconds=bad_ttl)  # type: ignore[arg-type]

    # Policy floors & unknown keys.
    for flag in bjl.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="policy_floor_violation"):
            bjl.validate_policy({flag: True})
        with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="null_policy_field"):
            bjl.validate_policy({flag: None})
        with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="type_error"):
            bjl.validate_policy({flag: "false"})
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="unknown_key"):
        bjl.validate_policy({"allow_immortal": True})
    assert bjl.validate_policy(None) == bjl.DEFAULT_POLICY

    # Scope synonyms blocked; benign controls clean.
    s_ok = _sess("sess-a", status="ended", claimed_job_ids=["job-1"])
    j_ok = _job("job-1", port=None, protocol=None, declared_state="stopped")
    ev_ok = _ev("ev-ok", "job-1", "stop_recorded")
    for sc in ("fleetwhole", "internetwide", "the lot", "kitchen sink"):
        r_sc = bjl.evaluate_background_job_lifecycle(
            run_id="r-sc", surface="policy_compile", sessions=[s_ok], jobs=[j_ok], events=[ev_ok], as_of_utc=AS_OF, declared_scope=sc
        )
        assert r_sc["verdict"] == "blocked_job_lifecycle_violation", sc
        assert "subset_presented_as_fleet_whole" in r_sc["contradictions"]
    for benign_sc in ("totality", "subtotal", "lot_number"):
        assert (
            bjl.evaluate_background_job_lifecycle(
                run_id="r-sc-ok", surface="policy_compile", sessions=[s_ok], jobs=[j_ok], events=[ev_ok], as_of_utc=AS_OF, declared_scope=benign_sc
            )["verdict"]
            == "jobs_healthy_verified"
        )


def test_duplicates_forgery_replay_and_no_source_labeling() -> None:
    s1 = _sess("sess-a", status="ended", claimed_job_ids=["job-1"])
    j1 = _job("job-1", port=None, protocol=None, declared_state="stopped")
    ev1 = _ev("ev-1", "job-1", "stop_recorded")

    r_dup = bjl.evaluate_background_job_lifecycle(
        run_id="r-dup",
        surface="step_budget",
        sessions=[s1, copy.deepcopy(s1)],
        jobs=[j1, copy.deepcopy(j1)],
        events=[ev1, copy.deepcopy(ev1)],
        as_of_utc=AS_OF,
    )
    assert r_dup["verdict"] == "unknown_incomplete"
    assert r_dup["denominator"]["duplicate_session_count"] == 1
    assert r_dup["denominator"]["duplicate_job_count"] == 1
    assert r_dup["denominator"]["duplicate_event_count"] == 1

    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="duplicate_job_conflict"):
        bjl.evaluate_background_job_lifecycle(
            run_id="r-cdup", surface="step_budget", sessions=[s1], jobs=[j1, _job("job-1", port=9999)], events=[ev1], as_of_utc=AS_OF
        )

    r_ok = bjl.evaluate_background_job_lifecycle(
        run_id="r-base", surface="step_budget", sessions=[s1], jobs=[j1], events=[ev1], as_of_utc=AS_OF
    )

    # Missing seal (never raw KeyError), cross-surface replay, post-seal edit, re-sealed flips.
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="missing_report_fields"):
        bjl.export_background_job_lifecycle_kg_triples({"run_id": "missing"})
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="replay_mismatch"):
        bjl.verify_background_job_lifecycle(r_ok, surface="steering_inbox")
    edited = copy.deepcopy(r_ok)
    edited["claim_blocked"] = True
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="forged_evaluation_seal"):
        bjl.verify_background_job_lifecycle(edited)

    for mut in (
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r.update({"fleet_wide_verified": True}),
        lambda r: r.update({"live_process_control": True}),
        lambda r: r.update({"policy": None}),
        lambda r: r.update({"extra_smuggled": 1}),
        lambda r: r.update({"as_of_utc": FUTURE_AS_OF}),
        lambda r: r["denominator"].update({"stopped_job_count": 0}),
        lambda r: r["denominator"].update({"orphaned_job_count": 1}),
    ):
        forged = copy.deepcopy(r_ok)
        mut(forged)
        forged["evaluation_seal"] = bjl.compute_evaluation_seal(forged)
        for fn in (
            bjl.verify_background_job_lifecycle,
            bjl.export_background_job_lifecycle_kg_triples,
            bjl.project_to_step_budget,
            bjl.project_to_steering_inbox,
            bjl.project_to_policy_compile,
        ):
            with pytest.raises(bjl.BackgroundJobLifecycleFailure):
                fn(forged)

    # Consistent re-seal flipping blocked_job_lifecycle_violation -> jobs_healthy_verified rejected!
    j_orph = _job("job-o", owner_session_id="sess-a", ttl_seconds=60, declared_state="running-claimed")
    s_o = _sess("sess-a", status="ended", claimed_job_ids=["job-o"])
    r_blk = bjl.evaluate_background_job_lifecycle(
        run_id="r-blk", surface="steering_inbox", sessions=[s_o], jobs=[j_orph], as_of_utc=AS_OF
    )
    forged_flip = copy.deepcopy(r_blk)
    forged_flip["verdict"] = "jobs_healthy_verified"
    forged_flip["claim_blocked"] = False
    forged_flip["partial"] = False
    forged_flip["refusals"] = []
    forged_flip["reasons"] = []
    forged_flip["contradictions"] = []
    forged_flip["label_contradicts_shape"] = False
    forged_flip["job_audits"][0]["derived_state"] = "stopped"
    forged_flip["job_audits"][0]["orphan_past_ttl"] = False
    forged_flip["denominator"]["orphaned_job_count"] = 0
    forged_flip["denominator"]["orphan_past_ttl_count"] = 0
    forged_flip["denominator"]["stopped_job_count"] = 1
    forged_flip["evaluation_seal"] = bjl.compute_evaluation_seal(forged_flip)
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="rederivation_mismatch"):
        bjl.verify_background_job_lifecycle(
            forged_flip, run_id="r-blk", surface="steering_inbox", sessions=[s_o], jobs=[j_orph], as_of_utc=AS_OF
        )

    # No-source verify & projections honestly labeled seal-only.
    assert bjl.verify_background_job_lifecycle(r_ok)["verification_mode"] == "unverifiable_no_source_records"
    for fn in (bjl.project_to_step_budget, bjl.project_to_steering_inbox, bjl.project_to_policy_compile):
        p = fn(r_ok)
        assert p["export_verification"] == "seal_and_shape_only_not_source_rederived"
        assert p["source_binding_verified"] is False


@pytest.mark.parametrize(
    "field,val,leaked",
    [
        ("purpose_label", "Sync for operator@example.org", "operator@example.org"),
        ("purpose_label", "Worker at /home/alice/project", "/home/alice"),
        ("purpose_label", "Ping srv01.corp.local", "srv01.corp.local"),
        ("purpose_label", "Ping srv01.xyz", "srv01.xyz"),
        ("purpose_label", "Sync for user@srv01", "user@srv01"),
        ("purpose_label", "Fetch from api.example.com", "api.example.com"),
        ("working_dir_shape", "/home/alice/app", "/home/alice"),
        ("working_dir_shape", "/Users/bob/work", "/Users/bob"),
        ("working_dir_shape", "C:\\Users\\carol\\app", "C:\\Users\\carol"),
        ("working_dir_shape", "/srv/operator@example.org/app", "operator@example.org"),
        ("working_dir_shape", "/srv/user@srv01/app", "user@srv01"),
        ("working_dir_shape", "/srv/srv01.corp.local/app", "srv01.corp.local"),
        ("working_dir_shape", "/srv/srv01.xyz/app", "srv01.xyz"),
    ],
)
def test_t3os8_identifier_leak_redacted_and_blocked_every_surface(field: str, val: str, leaked: str) -> None:
    s = _sess("sess-id", status="active", claimed_job_ids=["job-id"])
    kw = {field: val}
    j = _job("job-id", owner_session_id="sess-id", ttl_seconds=3600, declared_state="running-claimed", **kw)
    r = bjl.evaluate_background_job_lifecycle(
        run_id="r-id-leak", surface="steering_inbox", sessions=[s], jobs=[j], as_of_utc=AS_OF
    )
    assert r["verdict"] == "blocked_job_lifecycle_violation"
    assert r["claim_blocked"] is True
    assert "identifier_leak_refused" in r["refusals"]
    assert leaked not in json.dumps(r)
    kg = bjl.export_background_job_lifecycle_kg_triples(r)
    assert leaked not in json.dumps(kg)
    for fn in (bjl.project_to_step_budget, bjl.project_to_steering_inbox, bjl.project_to_policy_compile):
        assert leaked not in json.dumps(fn(r))
    # Forged report with surviving unmasked identifier must fail verification and KG export.
    forged = copy.deepcopy(r)
    forged["job_audits"][0][field] = val
    forged["evaluation_seal"] = bjl.compute_evaluation_seal(forged)
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="identifier_leak_in_report"):
        bjl.verify_background_job_lifecycle(forged)
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="identifier_leak_in_report"):
        bjl.export_background_job_lifecycle_kg_triples(forged)


@pytest.mark.parametrize(
    "purpose",
    [
        "Run via nohup worker",
        "Run via setsid worker",
        "Run and disown worker",
        "Run via daemonize worker",
        "Run via daemonise worker",
        "Run daemon process",
        "Run inside screen session",
        "Run inside tmux session",
        "Launch with systemd-run unit",
        "Launch with systemd_run unit",
        "Launch with systemdrun unit",
        "Launch with systemdRun unit",
        "Launch via start-stop-daemon",
        "Worker double-fork background",
        "Run via cron worker",
        "Schedule with crontab",
        "Launch cronjob sync",
        "Schedule with at",
        "Run via at worker",
        "Trigger at 03:00",
        "Worker fork child",
        "Launch detached worker",
        "Run via detach mode",
        "Run via spawn worker",
        "Launch under pm2",
        "Launch worker &",
    ],
)
def test_t3os8_detach_synonyms_uniform_caveat_and_refusal(purpose: str) -> None:
    s = _sess("sess-det", status="active", claimed_job_ids=["job-det"])
    j = _job("job-det", owner_session_id="sess-det", purpose_label=purpose, ttl_seconds=3600, declared_state="running-claimed")
    r = bjl.evaluate_background_job_lifecycle(
        run_id="r-det", surface="steering_inbox", sessions=[s], jobs=[j], as_of_utc=AS_OF
    )
    assert "unmanaged_detach_pattern:job-det" in r["caveats"]
    assert "unmanaged_detach_pattern" in r["job_audits"][0]["flags"]
    assert "unmanaged_detach_pattern_refused" in r["refusals"]
    assert r["verdict"] == "blocked_job_lifecycle_violation"
    assert r["claim_blocked"] is True


def test_t3os8_benign_foreground_jobs_still_pass() -> None:
    s = _sess("sess-fg", status="active", claimed_job_ids=["job-fg"])
    for purpose in ("Local doc preview server", "Foreground report builder", "Preview docs at port 8080"):
        j = _job(
            "job-fg",
            owner_session_id="sess-fg",
            purpose_label=purpose,
            working_dir_shape="/srv/work/case-a",
            port=None,
            protocol=None,
            ttl_seconds=3600,
            declared_state="running-claimed",
        )
        r = bjl.evaluate_background_job_lifecycle(
            run_id="r-fg", surface="step_budget", sessions=[s], jobs=[j], as_of_utc=AS_OF
        )
        assert r["verdict"] == "jobs_healthy_verified", purpose
        assert "unmanaged_detach_pattern_refused" not in r["refusals"]
        assert "identifier_leak_refused" not in r["refusals"]
