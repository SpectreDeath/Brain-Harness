"""Synthetic generic-label fixture generator for t3os #4 private session surface isolation."""

from __future__ import annotations

from typing import Any

from _compose import session_surface_isolation as ssi

AS_OF_UTC = "2026-12-27T12:00:00Z"
T_CREATE = "2026-12-27T10:00:00Z"
T_GRANT = "2026-12-27T11:50:00Z"
T_GRANT_EXP_OK = "2026-12-27T12:05:00Z"
T_GRANT_PAST = "2026-12-27T11:55:00Z"
T_ENDED_OK = "2026-12-27T11:45:00Z"
T_RECLAIM_EXP_OK = "2026-12-27T12:15:00Z"
T_ENDED_OLD = "2026-12-27T10:00:00Z"
T_RECLAIM_EXP_OLD = "2026-12-27T10:30:00Z"

P_DIG_A = "sha256:" + "a" * 64
P_DIG_B = "sha256:" + "b" * 64
P_DIG_C = "sha256:" + "c" * 64


def make_session_surface_isolation_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering isolated_verified, partial_pending_reclaim, unknown_incomplete, and blocked_isolation_breach."""
    pol = ssi.validate_policy(None)

    # Case A: isolated_verified (active + headless + distinct child + explicit control grant + view_only default + clean teardown)
    a1 = ssi.build_surface_allocation(
        allocation_id="alloc-a1",
        session_id="sess-a1",
        created_at_utc=T_CREATE,
        surface_requested=True,
        state="active",
        surface_id="surf-a1",
        display_token="disp-a1",
        profile_id="prof-a1",
        profile_digest=P_DIG_A,
    )
    a2_headless = ssi.build_surface_allocation(
        allocation_id="alloc-a2",
        session_id="sess-a2",
        created_at_utc=T_CREATE,
        surface_requested=False,
        state="headless",
    )
    a3_child = ssi.build_surface_allocation(
        allocation_id="alloc-a3",
        session_id="sess-a3-child",
        parent_session_id="sess-a1",
        created_at_utc=T_CREATE,
        surface_requested=True,
        state="active",
        surface_id="surf-a3",
        display_token="disp-a3",
        profile_id="prof-a3",
        profile_digest=P_DIG_C,
    )
    a4_torn = ssi.build_surface_allocation(
        allocation_id="alloc-a4",
        session_id="sess-a4",
        created_at_utc=T_CREATE,
        surface_requested=True,
        state="torn_down",
        surface_id="surf-a4",
        profile_id="prof-a4",
        profile_digest=P_DIG_B,
        login_state_present=False,
    )
    td_a4 = ssi.build_teardown_record(
        teardown_id="td-a4",
        allocation_id="alloc-a4",
        session_id="sess-a4",
        surface_id="surf-a4",
        profile_digest=P_DIG_B,
        profile_torn_down=True,
        logins_cleared=True,
        torn_down_at_utc=T_ENDED_OK,
    )
    gr_ctrl = ssi.build_surface_grant(
        grant_id="gr-a1-ctrl",
        session_id="sess-a1",
        surface_id="surf-a1",
        holder_label="operator-1",
        mode="control",
        explicit_takeover=True,
        granted_at_utc=T_GRANT,
        expires_at_utc=T_GRANT_EXP_OK,
    )

    # Case B: partial_pending_reclaim (ended surface inside 30-min reclaim window + queued waiter)
    b1_reclaim = ssi.build_surface_allocation(
        allocation_id="alloc-b1",
        session_id="sess-b1",
        created_at_utc=T_CREATE,
        surface_requested=True,
        state="ended_reclaimable",
        surface_id="surf-b1",
        display_token="disp-b1",
        profile_id="prof-b1",
        profile_digest=P_DIG_A,
        ended_at_utc=T_ENDED_OK,
        reclaim_expires_at_utc=T_RECLAIM_EXP_OK,
    )
    b2_queued = ssi.build_surface_allocation(
        allocation_id="alloc-b2",
        session_id="sess-b2",
        created_at_utc=T_CREATE,
        surface_requested=True,
        state="queued",
        surface_id="surf-b2",
        profile_id="prof-b2",
        profile_digest=P_DIG_B,
    )

    # Case C: partial_pending_reclaim (expired control grant automatically reverted to view_only)
    c1 = ssi.build_surface_allocation(
        allocation_id="alloc-c1",
        session_id="sess-c1",
        created_at_utc=T_CREATE,
        surface_requested=True,
        state="active",
        surface_id="surf-c1",
        display_token="disp-c1",
        profile_id="prof-c1",
        profile_digest=P_DIG_A,
    )
    gr_exp = ssi.build_surface_grant(
        grant_id="gr-c1-exp",
        session_id="sess-c1",
        surface_id="surf-c1",
        holder_label="operator-1",
        mode="control",
        explicit_takeover=True,
        granted_at_utc=T_GRANT,
        expires_at_utc=T_GRANT_PAST,
    )

    # Case D: isolated_verified (empty allocations proven by sealed ledger)
    ledger_empty = ssi.build_allocation_ledger_proof(
        ledger_id="ledger-d1",
        fleet_id="fleet-gov-1",
        active_surface_count=0,
        waiting_surface_count=0,
        recorded_at_utc=T_CREATE,
        expires_at_utc="2026-12-27T20:00:00Z",
    )

    # Case F: unknown_incomplete (profile digest mismatch on reclaim, never merged)
    f1_mismatch = ssi.build_surface_allocation(
        allocation_id="alloc-f1",
        session_id="sess-f1",
        created_at_utc=T_CREATE,
        surface_requested=True,
        state="ended_reclaimable",
        surface_id="surf-f1",
        display_token="disp-f1",
        profile_id="prof-f1",
        profile_digest=P_DIG_A,
        ended_at_utc=T_ENDED_OK,
        reclaim_expires_at_utc=T_RECLAIM_EXP_OK,
        reclaim_requested_by_session_id="sess-f1",
        reclaim_profile_digest=P_DIG_B,
    )

    # Case G: blocked_isolation_breach (shared surface across sessions + child inherits parent, labelled isolated)
    g1 = ssi.build_surface_allocation(
        allocation_id="alloc-g1",
        session_id="sess-g1",
        created_at_utc=T_CREATE,
        surface_requested=True,
        state="active",
        surface_id="surf-shared",
        display_token="disp-shared",
        profile_id="prof-g1",
        profile_digest=P_DIG_A,
        declared_label="isolated",
    )
    g2_child = ssi.build_surface_allocation(
        allocation_id="alloc-g2",
        session_id="sess-g2-child",
        parent_session_id="sess-g1",
        created_at_utc=T_CREATE,
        surface_requested=True,
        state="active",
        surface_id="surf-shared",
        display_token="disp-shared",
        profile_id="prof-g1",
        profile_digest=P_DIG_A,
        declared_label="isolated",
    )

    # Case H: blocked_isolation_breach (expired reclaim still holding logins + view-only control attempt + headless display)
    h1_expired = ssi.build_surface_allocation(
        allocation_id="alloc-h1",
        session_id="sess-h1",
        created_at_utc=T_CREATE,
        surface_requested=True,
        state="ended_reclaimable",
        surface_id="surf-h1",
        display_token="disp-h1",
        profile_id="prof-h1",
        profile_digest=P_DIG_A,
        login_state_present=True,
        ended_at_utc=T_ENDED_OLD,
        reclaim_expires_at_utc=T_RECLAIM_EXP_OLD,
        reclaim_requested_by_session_id="sess-intruder",
    )
    h2_vo_ctrl = ssi.build_surface_allocation(
        allocation_id="alloc-h2",
        session_id="sess-h2",
        created_at_utc=T_CREATE,
        surface_requested=True,
        state="active",
        surface_id="surf-h2",
        display_token="disp-h2",
        profile_id="prof-h2",
        profile_digest=P_DIG_B,
        control_action_attempted=True,
    )
    h3_hd_disp = ssi.build_surface_allocation(
        allocation_id="alloc-h3",
        session_id="sess-h3",
        created_at_utc=T_CREATE,
        surface_requested=False,
        state="headless",
        display_token="disp-stray",
        declared_label="headless",
    )

    return {
        "schema": "gov_core.session_surface_isolation_manifest/1",
        "case_id": "Case-SessionSurfaceIsolation-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-gov-1",
        "notes": "Synthetic generic-label fixture for private session surface isolation with reclaim window across confinement, steering_inbox, and policy_compile (t3os #4).",
        "cases": [
            {
                "run_id": "run-a-isolated-verified",
                "surface": "confinement",
                "allocations": [a1, a2_headless, a3_child, a4_torn],
                "grants": [gr_ctrl],
                "teardowns": [td_a4],
                "policy": pol,
            },
            {
                "run_id": "run-b-partial-reclaim-and-queued",
                "surface": "policy_compile",
                "allocations": [b1_reclaim, b2_queued],
                "policy": pol,
                "declared_label": "isolated",
            },
            {
                "run_id": "run-c-partial-expired-control-reverted",
                "surface": "steering_inbox",
                "allocations": [c1],
                "grants": [gr_exp],
                "policy": pol,
            },
            {
                "run_id": "run-d-isolated-proven-empty-ledger",
                "surface": "confinement",
                "allocations": [],
                "ledger_proof": ledger_empty,
                "policy": pol,
            },
            {
                "run_id": "run-e-unknown-empty-no-ledger",
                "surface": "policy_compile",
                "allocations": [],
                "policy": pol,
            },
            {
                "run_id": "run-f-unknown-profile-digest-mismatch",
                "surface": "confinement",
                "allocations": [f1_mismatch],
                "policy": pol,
            },
            {
                "run_id": "run-g-blocked-shared-surface-and-child-inherit",
                "surface": "confinement",
                "allocations": [g1, g2_child],
                "policy": pol,
                "declared_label": "isolated",
            },
            {
                "run_id": "run-h-blocked-expired-logins-wrong-reclaim-headless-display",
                "surface": "steering_inbox",
                "allocations": [h1_expired, h2_vo_ctrl, h3_hd_disp],
                "policy": pol,
                "declared_label": "verified",
            },
        ],
    }
