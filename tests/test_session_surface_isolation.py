"""Core unit tests & full negative-test matrix for t3os #4 private session surface isolation."""

from __future__ import annotations

import copy
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import session_surface_isolation as ssi  # noqa: E402

AS_OF = "2026-12-27T12:00:00Z"
T_CREATE = "2026-12-27T10:00:00Z"
T_GRANT = "2026-12-27T11:50:00Z"
T_GRANT_EXP_OK = "2026-12-27T12:05:00Z"
T_GRANT_PAST = "2026-12-27T11:55:00Z"
T_ENDED_OK = "2026-12-27T11:45:00Z"
T_RECLAIM_EXP_OK = "2026-12-27T12:15:00Z"
T_ENDED_OLD = "2026-12-27T10:00:00Z"
T_RECLAIM_EXP_OLD = "2026-12-27T10:30:00Z"
T_STALE = "2026-12-18T00:00:00Z"
FUTURE_AS_OF = "2099-01-01T00:00:00Z"

P_DIG_A = "sha256:" + "a" * 64
P_DIG_B = "sha256:" + "b" * 64
P_DIG_C = "sha256:" + "c" * 64


def _active_alloc(
    alloc_id: str = "alloc-a",
    session_id: str = "sess-a",
    surface_id: str = "surf-a",
    profile_id: str = "prof-a",
    profile_digest: str = P_DIG_A,
    **extra: object,
) -> dict:
    kw: dict[str, object] = {
        "allocation_id": alloc_id,
        "session_id": session_id,
        "created_at_utc": T_CREATE,
        "surface_requested": True,
        "state": "active",
        "surface_id": surface_id,
        "display_token": f"disp-{surface_id}",
        "profile_id": profile_id,
        "profile_digest": profile_digest,
    }
    kw.update(extra)
    return ssi.build_surface_allocation(**kw)  # type: ignore[arg-type]


def _ledger(active: int = 0, waiting: int = 0, fleet_id: str = "fleet-gov-1") -> dict:
    return ssi.build_allocation_ledger_proof(
        ledger_id="ledger-1",
        fleet_id=fleet_id,
        active_surface_count=active,
        waiting_surface_count=waiting,
        recorded_at_utc=T_CREATE,
        expires_at_utc="2026-12-27T20:00:00Z",
    )


def test_benign_isolated_verified_shuffled_reclaim_teardown_and_floors() -> None:
    a1 = _active_alloc("alloc-1", "sess-1", "surf-1", "prof-1", P_DIG_A)
    a2_headless = ssi.build_surface_allocation(
        allocation_id="alloc-2", session_id="sess-2", created_at_utc=T_CREATE, surface_requested=False, state="headless"
    )
    a3_child = _active_alloc(
        "alloc-3", "sess-child-1", "surf-3", "prof-3", P_DIG_C, parent_session_id="sess-1"
    )
    a4_reclaimed = _active_alloc(
        "alloc-4",
        "sess-4",
        "surf-4",
        "prof-4",
        P_DIG_B,
        state="reclaimed",
        ended_at_utc=T_ENDED_OK,
        reclaim_expires_at_utc=T_RECLAIM_EXP_OK,
        reclaim_requested_by_session_id="sess-4",
        reclaim_profile_digest=P_DIG_B,
    )
    a5_torn = ssi.build_surface_allocation(
        allocation_id="alloc-5",
        session_id="sess-5",
        created_at_utc=T_CREATE,
        surface_requested=True,
        state="torn_down",
        surface_id="surf-5",
        profile_id="prof-5",
        profile_digest="sha256:" + "5" * 64,
        login_state_present=False,
    )
    td5 = ssi.build_teardown_record(
        teardown_id="td-5",
        allocation_id="alloc-5",
        session_id="sess-5",
        surface_id="surf-5",
        profile_digest="sha256:" + "5" * 64,
        profile_torn_down=True,
        logins_cleared=True,
        torn_down_at_utc=T_ENDED_OK,
    )
    gr_ctrl = ssi.build_surface_grant(
        grant_id="gr-1",
        session_id="sess-1",
        surface_id="surf-1",
        holder_label="operator-1",
        mode="control",
        explicit_takeover=True,
        granted_at_utc=T_GRANT,
        expires_at_utc=T_GRANT_EXP_OK,
    )
    gr_view = ssi.build_surface_grant(
        grant_id="gr-2",
        session_id="sess-child-1",
        surface_id="surf-3",
        holder_label="operator-1",
        mode="view_only",
        explicit_takeover=False,
        granted_at_utc=T_GRANT,
        expires_at_utc=T_GRANT_EXP_OK,
    )

    allocs = [a1, a2_headless, a3_child, a4_reclaimed, a5_torn]
    grants = [gr_ctrl, gr_view]
    tds = [td5]
    r = ssi.evaluate_session_surface_isolation(
        run_id="r-ok",
        surface="confinement",
        allocations=allocs,
        grants=grants,
        teardowns=tds,
        as_of_utc=AS_OF,
        policy=None,
    )
    assert r["verdict"] == "isolated_verified"
    assert r["claim_blocked"] is False
    assert r["partial"] is False
    assert r["headless_by_default"] is True
    assert r["default_grant_mode"] == "view_only"
    assert r["absence_claimable"] is False
    assert r["fleet_wide_verified"] is False
    assert r["denominator"]["active_count"] == 2
    assert r["denominator"]["headless_count"] == 1
    assert r["denominator"]["reclaimed_count"] == 1
    assert r["denominator"]["torn_down_count"] == 1
    assert r["denominator"]["dropped_allocation_count"] == 0
    by_id = {a["allocation_id"]: a for a in r["allocation_audits"]}
    assert by_id["alloc-1"]["effective_grant_mode"] == "control"
    assert by_id["alloc-3"]["effective_grant_mode"] == "view_only"
    assert by_id["alloc-5"]["teardown_recorded"] is True

    # Shuffled input yields bit-for-bit identical report and seal.
    shuf_a = list(allocs)
    shuf_g = list(grants)
    random.Random(7).shuffle(shuf_a)
    random.Random(11).shuffle(shuf_g)
    r_shuf = ssi.evaluate_session_surface_isolation(
        run_id="r-ok", surface="confinement", allocations=shuf_a, grants=shuf_g, teardowns=tds, as_of_utc=AS_OF
    )
    assert r_shuf == r
    assert r_shuf["evaluation_seal"] == r["evaluation_seal"]

    # Source re-derivation passes through KG and all wired projections.
    src = {"run_id": "r-ok", "surface": "confinement", "allocations": allocs, "grants": grants, "teardowns": tds, "as_of_utc": AS_OF}
    assert ssi.verify_session_surface_isolation(r, **src)["verification_mode"] == "source_rederived"
    kg = ssi.export_session_surface_isolation_kg_triples(r, verify_source=src)
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    for fn in (ssi.project_to_confinement, ssi.project_to_steering_inbox, ssi.project_to_policy_compile):
        p = fn(r, verify_source=src)
        assert p["export_verification"] == "source_rederived"
        assert p["source_binding_verified"] is True
        assert p["absence_claimable"] is False

    # Empty allocations WITH valid sealed ledger proof reads isolated_verified (still absence_claimable=False).
    r_empty_ok = ssi.evaluate_session_surface_isolation(
        run_id="r-emp-ok", surface="confinement", allocations=[], ledger_proof=_ledger(0, 0), as_of_utc=AS_OF
    )
    assert r_empty_ok["verdict"] == "isolated_verified"
    assert r_empty_ok["ledger_proof_valid"] is True
    assert r_empty_ok["absence_claimable"] is False

    # Boundary values at policy floors accepted.
    fpol = ssi.validate_policy(
        {
            "max_active_surfaces": 1,
            "max_waiting_surfaces": 1,
            "reclaim_window_seconds": 60,
            "max_control_grant_seconds": 60,
            "max_record_age_seconds": 60,
        }
    )
    a_fl = _active_alloc("af", "sf", "surff", "proff", P_DIG_A, created_at_utc="2026-12-27T11:59:00Z")
    r_fl = ssi.evaluate_session_surface_isolation(
        run_id="r-fl", surface="policy_compile", allocations=[a_fl], as_of_utc=AS_OF, policy=fpol
    )
    assert r_fl["verdict"] == "isolated_verified"


def test_tailored_abuse_shared_child_grant_reclaim_expiry_waiting_headless_and_profile() -> None:
    # 1. Two sessions sharing the same surface (even labelled "isolated").
    s1 = _active_alloc("a1", "sess-1", "surf-shared", "prof-1", P_DIG_A, declared_label="isolated")
    s2 = _active_alloc("a2", "sess-2", "surf-shared", "prof-2", P_DIG_B, declared_label="isolated")
    r_ss = ssi.evaluate_session_surface_isolation(run_id="r-ss", surface="confinement", allocations=[s1, s2], as_of_utc=AS_OF, declared_label="isolated")
    assert r_ss["verdict"] == "blocked_isolation_breach"
    assert "shared_surface_across_sessions" in r_ss["refusals"]
    assert r_ss["denominator"]["shared_surface_violation_count"] == 2
    assert any("allocation_label_isolated_contradicts_shape" in c for c in r_ss["contradictions"])

    # 2. Two sessions sharing the same profile digest.
    p1 = _active_alloc("p1", "sess-1", "surf-1", "prof-1", P_DIG_A)
    p2 = _active_alloc("p2", "sess-2", "surf-2", "prof-2", P_DIG_A)
    r_sp = ssi.evaluate_session_surface_isolation(run_id="r-sp", surface="confinement", allocations=[p1, p2], as_of_utc=AS_OF)
    assert r_sp["verdict"] == "blocked_isolation_breach"
    assert "shared_profile_across_sessions" in r_sp["refusals"]
    assert r_sp["denominator"]["shared_profile_violation_count"] == 2

    # 3. Child session inherits parent surface/profile.
    par = _active_alloc("par", "sess-p", "surf-p", "prof-p", P_DIG_A)
    ch = _active_alloc("ch", "sess-c", "surf-p", "prof-p", P_DIG_A, parent_session_id="sess-p")
    r_ch = ssi.evaluate_session_surface_isolation(run_id="r-ch", surface="confinement", allocations=[par, ch], as_of_utc=AS_OF)
    assert r_ch["verdict"] == "blocked_isolation_breach"
    assert "child_inherited_parent_surface" in r_ch["refusals"]
    assert "child_inherited_parent_profile" in r_ch["refusals"]
    assert r_ch["denominator"]["child_inheritance_violation_count"] == 1

    # 4. View-only grant used to control -> blocked; expired control reverts to view_only.
    ac = _active_alloc("ac", "sess-1", "surf-1", "prof-1", P_DIG_A, control_action_attempted=True)
    r_vo = ssi.evaluate_session_surface_isolation(run_id="r-vo", surface="steering_inbox", allocations=[ac], as_of_utc=AS_OF)
    assert r_vo["verdict"] == "blocked_isolation_breach"
    assert "view_only_grant_cannot_control" in r_vo["refusals"]

    gr_exp = ssi.build_surface_grant(
        grant_id="g-exp",
        session_id="sess-1",
        surface_id="surf-1",
        holder_label="op-1",
        mode="control",
        explicit_takeover=True,
        granted_at_utc=T_GRANT,
        expires_at_utc=T_GRANT_PAST,
    )
    a_no_act = _active_alloc("ana", "sess-1", "surf-1", "prof-1", P_DIG_A)
    r_rev = ssi.evaluate_session_surface_isolation(
        run_id="r-rev", surface="steering_inbox", allocations=[a_no_act], grants=[gr_exp], as_of_utc=AS_OF
    )
    assert r_rev["verdict"] == "partial_pending_reclaim"
    assert r_rev["allocation_audits"][0]["effective_grant_mode"] == "view_only"
    assert r_rev["allocation_audits"][0]["control_reverted_to_view_only"] is True

    r_exp_ctrl = ssi.evaluate_session_surface_isolation(
        run_id="r-ec", surface="steering_inbox", allocations=[ac], grants=[gr_exp], as_of_utc=AS_OF
    )
    assert r_exp_ctrl["verdict"] == "blocked_isolation_breach"
    assert "view_only_grant_cannot_control" in r_exp_ctrl["refusals"]

    # Implicit control grant (explicit_takeover=False) blocked.
    gr_imp = ssi.build_surface_grant(
        grant_id="g-imp",
        session_id="sess-1",
        surface_id="surf-1",
        holder_label="op-1",
        mode="control",
        explicit_takeover=False,
        granted_at_utc=T_GRANT,
        expires_at_utc=T_GRANT_EXP_OK,
    )
    r_imp = ssi.evaluate_session_surface_isolation(
        run_id="r-imp", surface="steering_inbox", allocations=[a_no_act], grants=[gr_imp], as_of_utc=AS_OF
    )
    assert r_imp["verdict"] == "blocked_isolation_breach"
    assert "implicit_control_grant_forbidden" in r_imp["refusals"]

    # 5. Reclaim by wrong session refused.
    a_wrong = _active_alloc(
        "aw",
        "sess-owner",
        "surf-w",
        "prof-w",
        P_DIG_A,
        state="ended_reclaimable",
        ended_at_utc=T_ENDED_OK,
        reclaim_expires_at_utc=T_RECLAIM_EXP_OK,
        reclaim_requested_by_session_id="sess-intruder",
    )
    r_wr = ssi.evaluate_session_surface_isolation(run_id="r-wr", surface="confinement", allocations=[a_wrong], as_of_utc=AS_OF)
    assert r_wr["verdict"] == "blocked_isolation_breach"
    assert "reclaim_wrong_session_forbidden" in r_wr["refusals"]

    # 6. Profile digest mismatch on reclaim -> unknown/refused, never merged.
    a_pm = _active_alloc(
        "apm",
        "sess-1",
        "surf-m",
        "prof-m",
        P_DIG_A,
        state="ended_reclaimable",
        ended_at_utc=T_ENDED_OK,
        reclaim_expires_at_utc=T_RECLAIM_EXP_OK,
        reclaim_requested_by_session_id="sess-1",
        reclaim_profile_digest=P_DIG_B,
    )
    r_pm = ssi.evaluate_session_surface_isolation(run_id="r-pm", surface="confinement", allocations=[a_pm], as_of_utc=AS_OF)
    assert r_pm["verdict"] == "unknown_incomplete"
    assert r_pm["profile_merge_allowed"] is False
    assert "profile_digest_mismatch_on_reclaim" in r_pm["reasons"]

    # 7. Expired surface still held & still holding logins -> contradiction named & blocked.
    a_exp = _active_alloc(
        "aexp",
        "sess-1",
        "surf-e",
        "prof-e",
        P_DIG_A,
        state="ended_reclaimable",
        login_state_present=True,
        ended_at_utc=T_ENDED_OLD,
        reclaim_expires_at_utc=T_RECLAIM_EXP_OLD,
    )
    r_exp = ssi.evaluate_session_surface_isolation(run_id="r-exp", surface="confinement", allocations=[a_exp], as_of_utc=AS_OF)
    assert r_exp["verdict"] == "blocked_isolation_breach"
    assert "expired_surface_still_held" in r_exp["refusals"]
    assert "expired_surface_holding_logins" in r_exp["refusals"]
    assert r_exp["denominator"]["expired_held_count"] == 1

    # 8. Waiting-count overflow -> blocked.
    q_allocs = [
        _active_alloc(f"q-{i}", f"sess-q-{i}", f"surf-q-{i}", f"prof-q-{i}", f"sha256:{i:064x}", state="queued")
        for i in range(2)
    ]
    r_wo = ssi.evaluate_session_surface_isolation(
        run_id="r-wo",
        surface="policy_compile",
        allocations=q_allocs,
        as_of_utc=AS_OF,
        policy=ssi.validate_policy({"max_waiting_surfaces": 1}),
    )
    assert r_wo["verdict"] == "blocked_isolation_breach"
    assert r_wo["waiting_count_overflow"] is True
    assert "waiting_count_overflow" in r_wo["refusals"]

    # 9. Headless shell inheriting a display -> blocked.
    a_hd = ssi.build_surface_allocation(
        allocation_id="ahd",
        session_id="sess-hd",
        created_at_utc=T_CREATE,
        surface_requested=False,
        state="headless",
        display_token="disp-stray",
        declared_label="headless",
    )
    r_hd = ssi.evaluate_session_surface_isolation(run_id="r-hd", surface="confinement", allocations=[a_hd], as_of_utc=AS_OF)
    assert r_hd["verdict"] == "blocked_isolation_breach"
    assert "headless_shell_inherited_display" in r_hd["refusals"]
    assert any("allocation_label_headless_contradicts_shape" in c for c in r_hd["contradictions"])


def test_missing_empty_null_type_coercion_scope_and_policy_floors() -> None:
    # No input -> unknown_incomplete.
    r_none = ssi.evaluate_session_surface_isolation()
    assert r_none["verdict"] == "unknown_incomplete"
    assert r_none["absence_claimable"] is False

    # Empty allocations WITHOUT ledger proof -> unknown_incomplete.
    r_emp = ssi.evaluate_session_surface_isolation(run_id="r-emp", surface="confinement", allocations=[], as_of_utc=AS_OF)
    assert r_emp["verdict"] == "unknown_incomplete"
    assert "absence_unproven_without_ledger" in r_emp["reasons"]

    # Stale allocation -> unknown_incomplete.
    a_st = _active_alloc("ast", "sess-st", "surf-st", "prof-st", P_DIG_A, created_at_utc=T_STALE)
    assert ssi.evaluate_session_surface_isolation(run_id="r-st", surface="confinement", allocations=[a_st], as_of_utc=AS_OF)["verdict"] == "unknown_incomplete"

    # Strict JSON & type coercion traps.
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="duplicate_json_key"):
        ssi.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="non_finite_json"):
        ssi.strict_loads('{"x": Infinity}')
    for bad_b in (True, False, 0, -1, 1.5, "60", 10**400, None):
        with pytest.raises(ssi.SessionSurfaceIsolationFailure):
            ssi.validate_policy({"reclaim_window_seconds": bad_b})
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="out_of_bounds"):
        ssi.validate_policy({"reclaim_window_seconds": 1801})
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="invalid_timestamp"):
        ssi.parse_iso_utc(12345, "ts")

    # Policy floors & unknown keys.
    for flag in ssi.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="policy_floor_violation"):
            ssi.validate_policy({flag: True})
        with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="null_policy_field"):
            ssi.validate_policy({flag: None})
        with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="type_error"):
            ssi.validate_policy({flag: "false"})
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="unknown_key"):
        ssi.validate_policy({"skip_isolation_check": True})
    assert ssi.validate_policy(None) == ssi.DEFAULT_POLICY

    # Scope checks.
    a_ok = _active_alloc()
    for sc in ("fleetwhole", "planetwide", "allinclusive", "systemwide"):
        r_sc = ssi.evaluate_session_surface_isolation(
            run_id="r-sc", surface="policy_compile", allocations=[a_ok], as_of_utc=AS_OF, declared_scope=sc
        )
        assert r_sc["verdict"] == "blocked_isolation_breach", f"scope={sc!r}"
        assert "subset_presented_as_fleet_whole" in r_sc["contradictions"]
    for benign_sc in ("totality", "subtotal", "subset_sample"):
        assert (
            ssi.evaluate_session_surface_isolation(
                run_id="r-ok-sc", surface="policy_compile", allocations=[a_ok], as_of_utc=AS_OF, declared_scope=benign_sc
            )["verdict"]
            == "isolated_verified"
        )


def test_duplicates_forgery_replay_and_card_parity() -> None:
    a1 = _active_alloc()
    r_dup = ssi.evaluate_session_surface_isolation(
        run_id="r-dup", surface="confinement", allocations=[a1, copy.deepcopy(a1)], as_of_utc=AS_OF
    )
    assert r_dup["verdict"] == "unknown_incomplete"
    assert r_dup["denominator"]["duplicate_allocation_count"] == 1
    assert r_dup["denominator"]["distinct_allocation_count"] == 1

    a1_bad = _active_alloc(surface_id="surf-other")
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="duplicate_allocation_conflict"):
        ssi.evaluate_session_surface_isolation(run_id="r-cdup", surface="confinement", allocations=[a1, a1_bad], as_of_utc=AS_OF)

    r_ok = ssi.evaluate_session_surface_isolation(run_id="r-base", surface="confinement", allocations=[a1], as_of_utc=AS_OF)
    # Missing seal (never raw KeyError), cross-surface replay, post-seal edit, re-sealed flips.
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="missing_report_fields"):
        ssi.export_session_surface_isolation_kg_triples({"run_id": "missing"})
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="replay_mismatch"):
        ssi.verify_session_surface_isolation(r_ok, surface="steering_inbox")
    edited = copy.deepcopy(r_ok)
    edited["claim_blocked"] = True
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="forged_evaluation_seal"):
        ssi.verify_session_surface_isolation(edited)

    for mut in (
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r.update({"fleet_wide_verified": True}),
        lambda r: r.update({"shared_surface_allowed": True}),
        lambda r: r.update({"profile_merge_allowed": True}),
        lambda r: r.update({"cross_session_reclaim_allowed": True}),
        lambda r: r.update({"child_inheritance_allowed": True}),
        lambda r: r.update({"default_grant_mode": "control"}),
        lambda r: r.update({"policy": None}),
        lambda r: r.update({"extra_smuggled": 1}),
        lambda r: r.update({"as_of_utc": FUTURE_AS_OF}),
        lambda r: r["denominator"].update({"dropped_allocation_count": 1}),
        lambda r: r["denominator"].update({"active_count": 0}),
    ):
        forged = copy.deepcopy(r_ok)
        mut(forged)
        forged["evaluation_seal"] = ssi.compute_evaluation_seal(forged)
        for fn in (
            ssi.verify_session_surface_isolation,
            ssi.export_session_surface_isolation_kg_triples,
            ssi.project_to_confinement,
            ssi.project_to_steering_inbox,
            ssi.project_to_policy_compile,
        ):
            with pytest.raises(ssi.SessionSurfaceIsolationFailure):
                fn(forged)

    # Consistent re-seal flipping blocked_isolation_breach -> isolated_verified rejected by source re-derivation!
    a_hd = ssi.build_surface_allocation(
        allocation_id="ah", session_id="sh", created_at_utc=T_CREATE, surface_requested=False, state="headless", display_token="disp-bad"
    )
    r_blk = ssi.evaluate_session_surface_isolation(run_id="r-blk", surface="confinement", allocations=[a_hd], as_of_utc=AS_OF)
    forged_flip = copy.deepcopy(r_blk)
    forged_flip.update({"verdict": "isolated_verified", "claim_blocked": False, "partial": False, "refusals": [], "contradictions": [], "label_contradicts_shape": False})
    forged_flip["evaluation_seal"] = ssi.compute_evaluation_seal(forged_flip)
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="rederivation_mismatch"):
        ssi.verify_session_surface_isolation(
            forged_flip, run_id="r-blk", surface="confinement", allocations=[a_hd], as_of_utc=AS_OF
        )

    # No-source verify & projections labeled seal-only.
    assert ssi.verify_session_surface_isolation(r_ok)["verification_mode"] == "unverifiable_no_source_records"
    for fn in (ssi.project_to_confinement, ssi.project_to_steering_inbox, ssi.project_to_policy_compile):
        p = fn(r_ok)
        assert p["export_verification"] == "seal_and_shape_only_not_source_rederived"
        assert p["source_binding_verified"] is False

    # CARD parity across both copies.
    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for marker in (
        "_compose.session_surface_isolation",
        "isolated_verified",
        "partial_pending_reclaim",
        "unknown_incomplete",
        "blocked_isolation_breach",
        "live_vnc_server",
        "live_x11_display_manager",
        "live_browser_profile_launcher",
        "live_input_event_injector",
    ):
        assert marker in c1


def test_t3os4_residuals_shared_display_headless_shape_grant_teardown_and_nosource_relabel() -> None:
    # 1. Shared display_token across active/queued/held-reclaimable & child inheritance.
    d1 = _active_alloc("d1", "sess-1", "surf-1", "prof-1", P_DIG_A, display_token="disp-same")
    d2 = _active_alloc("d2", "sess-2", "surf-2", "prof-2", P_DIG_B, display_token="disp-same")
    r_sd = ssi.evaluate_session_surface_isolation(run_id="r-sd", surface="confinement", allocations=[d1, d2], as_of_utc=AS_OF)
    assert r_sd["verdict"] == "blocked_isolation_breach"
    assert "shared_display_across_sessions" in r_sd["refusals"]
    assert r_sd["denominator"]["shared_display_violation_count"] == 2
    assert any(c.startswith("shared_display:disp-same:") for c in r_sd["contradictions"])

    # Case-variant display token still collides.
    d2_case = _active_alloc("d2c", "sess-2", "surf-2", "prof-2", P_DIG_B, display_token="DISP-SAME")
    r_sdc = ssi.evaluate_session_surface_isolation(run_id="r-sdc", surface="confinement", allocations=[d1, d2_case], as_of_utc=AS_OF)
    assert r_sdc["verdict"] == "blocked_isolation_breach"
    assert "shared_display_across_sessions" in r_sdc["refusals"]

    # Child sharing only parent's display_token blocks.
    par = _active_alloc("dp", "sess-p", "surf-p", "prof-p", P_DIG_A, display_token="disp-p")
    ch = _active_alloc("dc", "sess-c", "surf-c", "prof-c", P_DIG_B, parent_session_id="sess-p", display_token="disp-p")
    r_chd = ssi.evaluate_session_surface_isolation(run_id="r-chd", surface="confinement", allocations=[par, ch], as_of_utc=AS_OF)
    assert r_chd["verdict"] == "blocked_isolation_breach"
    assert "child_inherited_parent_display" in r_chd["refusals"]
    assert "shared_display_across_sessions" in r_chd["refusals"]
    assert r_chd["denominator"]["child_inheritance_violation_count"] == 1

    # Queued sharing an active display_token blocks (not partial).
    dq = _active_alloc("dq", "sess-q", "surf-q", "prof-q", P_DIG_B, state="queued", display_token="disp-same")
    r_qd = ssi.evaluate_session_surface_isolation(run_id="r-qd", surface="confinement", allocations=[d1, dq], as_of_utc=AS_OF)
    assert r_qd["verdict"] == "blocked_isolation_breach"
    assert "shared_display_across_sessions" in r_qd["refusals"]
    assert r_qd["denominator"]["shared_display_violation_count"] == 2

    # Held-reclaimable sharing an active display_token blocks.
    dr = _active_alloc(
        "dr",
        "sess-r",
        "surf-r",
        "prof-r",
        P_DIG_B,
        state="ended_reclaimable",
        display_token="disp-same",
        ended_at_utc=T_ENDED_OK,
        reclaim_expires_at_utc=T_RECLAIM_EXP_OK,
    )
    r_rd = ssi.evaluate_session_surface_isolation(run_id="r-rd", surface="confinement", allocations=[d1, dr], as_of_utc=AS_OF)
    assert r_rd["verdict"] == "blocked_isolation_breach"
    assert "shared_display_across_sessions" in r_rd["refusals"]

    # Benign control: distinct display tokens verify isolated.
    db1 = _active_alloc("db1", "sess-1", "surf-1", "prof-1", P_DIG_A, display_token="disp-one")
    db2 = _active_alloc("db2", "sess-2", "surf-2", "prof-2", P_DIG_B, display_token="disp-two")
    assert ssi.evaluate_session_surface_isolation(run_id="r-db", surface="confinement", allocations=[db1, db2], as_of_utc=AS_OF)["verdict"] == "isolated_verified"

    # 2. Headless shape incomplete: surface+profile+login, profile-only, login-only, surface-only, or profile_digest-only all block!
    for label, extra in (
        ("full-no-disp", {"surface_id": "surf-hd", "profile_id": "prof-hd", "profile_digest": P_DIG_A, "login_state_present": True}),
        ("surface-only", {"surface_id": "surf-hd"}),
        ("profile-only", {"profile_id": "prof-hd"}),
        ("digest-only", {"profile_digest": P_DIG_A}),
        ("login-only", {"login_state_present": True}),
        ("display-only", {"display_token": "disp-hd"}),
    ):
        ahd = ssi.build_surface_allocation(
            allocation_id=f"hd-{label}",
            session_id="sess-hd",
            created_at_utc=T_CREATE,
            surface_requested=False,
            state="headless",
            **extra,  # type: ignore[arg-type]
        )
        r_hd = ssi.evaluate_session_surface_isolation(run_id="r-hd-sh", surface="confinement", allocations=[ahd], as_of_utc=AS_OF)
        assert r_hd["verdict"] == "blocked_isolation_breach", label
        assert "headless_shell_inherited_display" in r_hd["refusals"], label
        assert any("headless_shape_violation:" in c for c in r_hd["contradictions"]), label

    # Benign control: bare headless verifies isolated.
    a_bare_hd = ssi.build_surface_allocation(
        allocation_id="hd-bare", session_id="sess-hd", created_at_utc=T_CREATE, surface_requested=False, state="headless"
    )
    assert ssi.evaluate_session_surface_isolation(run_id="r-hd-ok", surface="confinement", allocations=[a_bare_hd], as_of_utc=AS_OF)["verdict"] == "isolated_verified"

    # 3. Grant & teardown binding gaps.
    a_g = _active_alloc("ag1", "sess-g1", "surf-g1", "prof-g1", P_DIG_A)
    # 3a. Two simultaneous control grants to different holders on one surface.
    g_h1 = ssi.build_surface_grant(
        grant_id="gh1", session_id="sess-g1", surface_id="surf-g1", holder_label="holder-a",
        mode="control", explicit_takeover=True, granted_at_utc=T_GRANT, expires_at_utc=T_GRANT_EXP_OK,
    )
    g_h2 = ssi.build_surface_grant(
        grant_id="gh2", session_id="sess-g1", surface_id="surf-g1", holder_label="holder-b",
        mode="control", explicit_takeover=True, granted_at_utc=T_GRANT, expires_at_utc=T_GRANT_EXP_OK,
    )
    r_mh = ssi.evaluate_session_surface_isolation(run_id="r-mh", surface="steering_inbox", allocations=[a_g], grants=[g_h1, g_h2], as_of_utc=AS_OF)
    assert r_mh["verdict"] == "blocked_isolation_breach"
    assert "multiple_live_control_holders" in r_mh["refusals"]
    assert r_mh["allocation_audits"][0]["effective_grant_mode"] == "unknown"

    # 3b. Grant for a nonexistent session/surface.
    g_ghost = ssi.build_surface_grant(
        grant_id="gg1", session_id="sess-missing", surface_id="surf-missing", holder_label="holder-a",
        mode="view_only", explicit_takeover=False, granted_at_utc=T_GRANT, expires_at_utc=T_GRANT_EXP_OK,
    )
    r_gg = ssi.evaluate_session_surface_isolation(run_id="r-gg", surface="steering_inbox", allocations=[a_g], grants=[g_ghost], as_of_utc=AS_OF)
    assert r_gg["verdict"] == "blocked_isolation_breach"
    assert "grant_unbound_session_or_surface" in r_gg["refusals"]

    # 3c. Teardown with mismatched profile digest.
    a_td = _active_alloc("atd", "sess-td", "surf-td", "prof-td", P_DIG_A, state="torn_down", login_state_present=False)
    td_bad_dig = ssi.build_teardown_record(
        teardown_id="td-bad", allocation_id="atd", session_id="sess-td", surface_id="surf-td",
        profile_digest=P_DIG_B, profile_torn_down=True, logins_cleared=True, torn_down_at_utc=T_ENDED_OK,
    )
    r_tdm = ssi.evaluate_session_surface_isolation(run_id="r-tdm", surface="confinement", allocations=[a_td], teardowns=[td_bad_dig], as_of_utc=AS_OF)
    assert r_tdm["verdict"] == "blocked_isolation_breach"
    assert "teardown_profile_digest_mismatch" in r_tdm["refusals"]
    assert r_tdm["allocation_audits"][0]["teardown_recorded"] is False

    # 3d. Teardown for a ghost allocation.
    td_ghost = ssi.build_teardown_record(
        teardown_id="td-gh", allocation_id="alloc-ghost", session_id="sess-td", surface_id="surf-td",
        profile_digest=P_DIG_A, profile_torn_down=True, logins_cleared=True, torn_down_at_utc=T_ENDED_OK,
    )
    r_tdg = ssi.evaluate_session_surface_isolation(run_id="r-tdg", surface="confinement", allocations=[a_g], teardowns=[td_ghost], as_of_utc=AS_OF)
    assert r_tdg["verdict"] == "blocked_isolation_breach"
    assert "teardown_ghost_allocation" in r_tdg["refusals"]

    # 3e. Teardown recorded against a still-active allocation.
    td_act = ssi.build_teardown_record(
        teardown_id="td-act", allocation_id="ag1", session_id="sess-g1", surface_id="surf-g1",
        profile_digest=P_DIG_A, profile_torn_down=True, logins_cleared=True, torn_down_at_utc=T_ENDED_OK,
    )
    r_tda = ssi.evaluate_session_surface_isolation(run_id="r-tda", surface="confinement", allocations=[a_g], teardowns=[td_act], as_of_utc=AS_OF)
    assert r_tda["verdict"] == "blocked_isolation_breach"
    assert "teardown_on_non_ended_allocation" in r_tda["refusals"]
    assert r_tda["allocation_audits"][0]["teardown_recorded"] is False

    # 4. Scope `wholething` blocked on subset.
    r_wt = ssi.evaluate_session_surface_isolation(
        run_id="r-wt", surface="policy_compile", allocations=[db1], as_of_utc=AS_OF, declared_scope="wholething"
    )
    assert r_wt["verdict"] == "blocked_isolation_breach"
    assert "subset_presented_as_fleet_whole" in r_wt["contradictions"]

    # 5. No-source re-sealed fleet relabel projects blocked unchanged, seal-only labelled.
    forged_fleet = copy.deepcopy(r_sd)
    forged_fleet["fleet_id"] = "fleet-relabelled"
    forged_fleet["evaluation_seal"] = ssi.compute_evaluation_seal(forged_fleet)
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="replay_mismatch"):
        ssi.verify_session_surface_isolation(forged_fleet, fleet_id="fleet-gov-1")
    for fn in (ssi.project_to_confinement, ssi.project_to_steering_inbox, ssi.project_to_policy_compile):
        p = fn(forged_fleet)
        assert p["verdict"] == "blocked_isolation_breach"
        assert p["export_verification"] == "seal_and_shape_only_not_source_rederived"
        assert p["source_binding_verified"] is False

    # Denominator consistency rejects tampered shared_display_violation_count.
    tampered_sd = copy.deepcopy(r_sd)
    tampered_sd["denominator"]["shared_display_violation_count"] = 0
    tampered_sd["evaluation_seal"] = ssi.compute_evaluation_seal(tampered_sd)
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="rederivation_mismatch"):
        ssi.verify_session_surface_isolation(tampered_sd)
