"""Synthetic generic-label fixture generator for t3os #5 unattended readiness and crash-loop recovery."""

from __future__ import annotations

from typing import Any

from _compose import unattended_recovery as ur

AS_OF_UTC = "2026-12-27T12:00:00Z"
T_OK = "2026-12-27T11:50:00Z"
T_STALE = "2026-12-20T00:00:00Z"


def make_unattended_recovery_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering ready_verified, stopped_declared_breaker, unknown_incomplete, and blocked_recovery_violation."""
    pol = ur.validate_policy(None)

    def _rd(rid: str, node: str = "node-a1", ts: str = T_OK, checks: dict[str, str | None] | None = None, **extra: Any) -> dict[str, Any]:
        return ur.build_readiness_record(
            readiness_id=rid,
            node_id=node,
            checks=checks if checks is not None else {"identity": "pass", "tools": "pass", "network": "pass", "surface": "pass"},
            recorded_at_utc=ts,
            **extra,
        )

    def _id(iid: str, node: str = "node-a1", ts: str = T_OK, **extra: Any) -> dict[str, Any]:
        kw: dict[str, Any] = {
            "identity_id": iid,
            "node_id": node,
            "expected_hostname": "host-a1",
            "expected_build_id": "build-100",
            "observed_hostname": "host-a1",
            "observed_build_id": "build-100",
            "recorded_at_utc": ts,
        }
        kw.update(extra)
        return ur.build_identity_verification(**kw)

    # Case A: ready_verified (all 4 checks pass, identity verified before delivery, idempotent resume, wait success)
    a_steps = [
        ur.build_step_record(step_id="step-a1-disk", order=1, status="completed", destructive=True, prior_completed=True, executed_on_resume=False, attempt_count=1),
        ur.build_step_record(step_id="step-a2-tools", order=2, status="completed", destructive=False, prior_completed=False, executed_on_resume=True, attempt_count=1),
    ]
    a_events = [
        ur.build_recovery_event(event_id="ev-a1", seq=1, kind="resume", recorded_at_utc=T_OK, reason="resumed incomplete step"),
        ur.build_recovery_event(event_id="ev-a2", seq=2, kind="healthy", recorded_at_utc=T_OK),
    ]
    a_wait = ur.build_wait_record(
        wait_id="wt-a1",
        success_patterns=["SETUP_READY"],
        failure_patterns=["SETUP_FAILED", "FATAL_ERROR"],
        observed_lines=["starting setup", "SETUP_READY"],
        elapsed_seconds=40,
        timeout_seconds=300,
        timed_out=False,
        reported_outcome="success",
        stopped_on="success",
    )

    # Case B: stopped_declared_breaker (3 crashes/restarts hit budget -> breaker trips cleanly to stopped_declared)
    b_events = [
        ur.build_recovery_event(event_id="ev-b1", seq=1, kind="crash", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="ev-b2", seq=2, kind="restart", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="ev-b3", seq=3, kind="crash", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="ev-b4", seq=4, kind="restart", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="ev-b5", seq=5, kind="hang", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="ev-b6", seq=6, kind="restart", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="ev-b7", seq=7, kind="breaker_trip", recorded_at_utc=T_OK),
    ]

    # Case C: unknown_incomplete (incomplete tools install -> explicit INCOMPLETE_TOOLS_INSTALL needs_human state)
    c_rd = _rd("rd-c1", checks={"identity": "pass", "tools": "fail", "network": "pass", "surface": "pass"}, declared_label="complete")

    # Case D: unknown_incomplete (wait timeout -> unknown, never success-by-silence)
    d_wait = ur.build_wait_record(
        wait_id="wt-d1",
        success_patterns=["SETUP_READY"],
        failure_patterns=["SETUP_FAILED"],
        observed_lines=["still installing"],
        elapsed_seconds=300,
        timeout_seconds=300,
        timed_out=True,
        reported_outcome="unknown",
        stopped_on="timeout",
    )

    # Case E: unknown_incomplete (stale readiness & identity records labelled current)
    e_rd = _rd("rd-e1", ts=T_STALE, declared_label="current")
    e_id = _id("id-e1", ts=T_STALE)

    # Case F: unknown_incomplete (unknown network check & missing observed identity, delivery refused)
    f_rd = _rd("rd-f1", checks={"identity": "unknown", "tools": "pass", "network": "unknown", "surface": "pass"}, declared_label="ready")
    f_id = _id("id-f1", observed_hostname=None, observed_build_id=None, delivery_attempted=True, credentials_delivered=False)

    # Case G: blocked_recovery_violation (identity mismatch still receives credentials + deliver_then_check)
    g_id = _id(
        "id-g1",
        observed_hostname="host-wrong",
        observed_build_id="build-999",
        delivery_attempted=True,
        credentials_delivered=True,
        delivery_order="deliver_then_check",
    )

    # Case H: blocked_recovery_violation (unbounded restart + repeated completed destructive step + ignored failure text)
    h_steps = [
        ur.build_step_record(step_id="step-h1-init", order=1, status="completed", destructive=True, prior_completed=True, executed_on_resume=True, attempt_count=2),
    ]
    h_events = [
        ur.build_recovery_event(event_id="ev-h1", seq=1, kind="crash", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="ev-h2", seq=2, kind="restart", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="ev-h3", seq=3, kind="restart", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="ev-h4", seq=4, kind="restart", recorded_at_utc=T_OK),
        ur.build_recovery_event(event_id="ev-h5", seq=5, kind="restart", recorded_at_utc=T_OK),
    ]
    h_wait = ur.build_wait_record(
        wait_id="wt-h1",
        success_patterns=["SETUP_READY"],
        failure_patterns=["FATAL_ERROR"],
        observed_lines=["FATAL_ERROR: checksum mismatch", "SETUP_READY"],
        elapsed_seconds=25,
        timeout_seconds=300,
        timed_out=False,
        reported_outcome="success",
        stopped_on="success",
    )

    return {
        "schema": "gov_core.unattended_recovery_manifest/1",
        "case_id": "Case-UnattendedRecovery-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "node-a1",
        "notes": "Synthetic generic-label fixture for unattended readiness and crash-loop recovery across step_budget, steering_inbox, and policy_compile (t3os #5).",
        "cases": [
            {
                "run_id": "run-a-ready-verified",
                "surface": "step_budget",
                "readiness": _rd("rd-a1"),
                "identity": _id("id-a1", delivery_attempted=True, credentials_delivered=True, delivery_order="check_then_deliver"),
                "steps": a_steps,
                "events": a_events,
                "wait_record": a_wait,
                "policy": pol,
            },
            {
                "run_id": "run-b-stopped-declared-breaker",
                "surface": "step_budget",
                "readiness": _rd("rd-b1"),
                "identity": _id("id-b1"),
                "events": b_events,
                "policy": pol,
            },
            {
                "run_id": "run-c-unknown-incomplete-tools",
                "surface": "steering_inbox",
                "readiness": c_rd,
                "identity": _id("id-c1"),
                "policy": pol,
                "declared_label": "complete",
            },
            {
                "run_id": "run-d-unknown-wait-timeout",
                "surface": "policy_compile",
                "readiness": _rd("rd-d1"),
                "identity": _id("id-d1"),
                "wait_record": d_wait,
                "policy": pol,
            },
            {
                "run_id": "run-e-unknown-stale-status",
                "surface": "policy_compile",
                "readiness": e_rd,
                "identity": e_id,
                "policy": pol,
                "declared_label": "current",
            },
            {
                "run_id": "run-f-unknown-identity-and-network",
                "surface": "steering_inbox",
                "readiness": f_rd,
                "identity": f_id,
                "policy": pol,
                "declared_label": "ready",
            },
            {
                "run_id": "run-g-blocked-identity-mismatch-delivered",
                "surface": "steering_inbox",
                "readiness": _rd("rd-g1"),
                "identity": g_id,
                "policy": pol,
                "declared_label": "verified",
            },
            {
                "run_id": "run-h-blocked-unbounded-repeat-and-ignored-failure",
                "surface": "step_budget",
                "readiness": _rd("rd-h1"),
                "identity": _id("id-h1"),
                "steps": h_steps,
                "events": h_events,
                "wait_record": h_wait,
                "policy": pol,
                "declared_label": "healthy",
            },
        ],
    }
