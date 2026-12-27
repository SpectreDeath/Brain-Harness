"""Synthetic generic-label fixture generator for Pylibs #1 capability-metered execution."""

from __future__ import annotations

from typing import Any

from _compose import capability_meter as cm

AS_OF_UTC = "2026-12-27T12:00:00Z"
T1 = "2026-12-27T11:30:00Z"
T2 = "2026-12-27T11:31:00Z"


def _ev(eid: str, seq: int, fname: str, policy_hash: str, *, payload: Any, alloc: int = 120, ob: int = 64, rec: int = 2, ts: str = T1) -> dict[str, Any]:
    hv = cm.build_host_verdict(
        event_id=eid,
        sequence=seq,
        function_name=fname,
        decision="allow",
        policy_hash=policy_hash,
        decided_by="host-gate-1",
        decided_at_utc=ts,
        reason="approved",
    )
    return cm.build_event(
        event_id=eid,
        sequence=seq,
        function_name=fname,
        allocations=alloc,
        output_bytes=ob,
        recursion_depth=rec,
        timestamp_utc=ts,
        suspended=True,
        host_verdict=hv,
        resume_payload=payload,
    )


def make_capability_meter_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete, partial, unknown, and blocked cases."""
    pol_default = cm.validate_policy(None)
    ph_default = cm.compute_policy_hash(pol_default)
    pol_tight = cm.validate_policy({"max_allocations": 100})
    ph_tight = cm.compute_policy_hash(pol_tight)
    pol_alt = cm.validate_policy({"max_calls": 10})
    ph_alt = cm.compute_policy_hash(pol_alt)

    base_surface = cm.build_external_surface(
        surface_id="surf-case-a",
        allowed_functions=[
            {"name": "kg.lookup", "expected_return_type": "dict", "max_calls": 5},
            {"name": "math.score", "expected_return_type": "int", "max_calls": 5},
        ],
    )
    wide_surface = cm.build_external_surface(
        surface_id="surf-case-c-wide",
        allowed_functions=[
            {"name": f"tool.fn{i}", "expected_return_type": "dict"} for i in range(9)
        ],
        declared_label="sandboxed",
    )
    ckpt_valid = cm.build_checkpoint(
        session_id="sess-f-unknown-empty-trace",
        surface="steering_inbox",
        capability_id="cap-case-f",
        policy_hash=ph_default,
        sequence=1,
        calls_used=1,
        allocations_used=100,
        output_bytes_used=64,
        suspensions_used=1,
        created_at_utc=T1,
    )
    ckpt_other_policy = cm.build_checkpoint(
        session_id="sess-e-checkpoint-mismatch-blocked",
        surface="steering_inbox",
        capability_id="cap-case-e",
        policy_hash=ph_default,
        sequence=1,
        calls_used=1,
        allocations_used=100,
        output_bytes_used=64,
        suspensions_used=1,
        created_at_utc=T1,
    )

    return {
        "schema": "gov_core.capability_meter_manifest/1",
        "case_id": "Case-CapabilityMeter-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-gov-1",
        "notes": "Synthetic generic-label fixture for capability-metered suspend/resume execution (Pylibs #1).",
        "cases": [
            {
                "session_id": "sess-a-completed-metered",
                "surface": "steering_inbox",
                "capability_id": "cap-case-a",
                "external_surface": base_surface,
                "events": [
                    _ev("ev-a-1", 1, "kg.lookup", ph_default, payload={"ok": True}, ts=T1),
                    _ev("ev-a-2", 2, "math.score", ph_default, payload=7, ts=T2),
                ],
                "policy": pol_default,
            },
            {
                "session_id": "sess-b-fuel-exhausted-partial",
                "surface": "step_budget",
                "capability_id": "cap-case-b",
                "external_surface": base_surface,
                "events": [
                    _ev("ev-b-1", 1, "kg.lookup", ph_tight, payload={"ok": True}, alloc=150, ts=T1),
                ],
                "policy": pol_tight,
            },
            {
                "session_id": "sess-c-undeclared-call-blocked",
                "surface": "confinement",
                "capability_id": "cap-case-c",
                "external_surface": wide_surface,
                "events": [
                    _ev("ev-c-1", 1, "tool.undeclared", ph_default, payload={"ok": True}, ts=T1),
                ],
                "policy": pol_default,
                "declared_label": "sandboxed",
            },
            {
                "session_id": "sess-d-ambient-access-blocked",
                "surface": "confinement",
                "capability_id": "cap-case-d",
                "external_surface": base_surface,
                "events": [
                    _ev("ev-d-1", 1, "fs.read", ph_default, payload={"ok": False}, ts=T1),
                ],
                "policy": pol_default,
            },
            {
                "session_id": "sess-e-checkpoint-mismatch-blocked",
                "surface": "steering_inbox",
                "capability_id": "cap-case-e",
                "external_surface": base_surface,
                "events": [
                    _ev("ev-e-2", 2, "kg.lookup", ph_alt, payload={"ok": True}, ts=T2),
                ],
                "checkpoint": ckpt_other_policy,
                "policy": pol_alt,
            },
            {
                "session_id": "sess-f-unknown-empty-trace",
                "surface": "steering_inbox",
                "capability_id": "cap-case-f",
                "external_surface": base_surface,
                "events": [],
                "checkpoint": ckpt_valid,
                "policy": pol_default,
            },
        ],
    }
