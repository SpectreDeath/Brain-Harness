"""Synthetic generic-label fixture generator for t3os #8 background job and server lifecycle ledger."""

from __future__ import annotations

from typing import Any

from _compose import background_job_lifecycle as bjl
from _compose import port_exposure_audit as pea

AS_OF_UTC = "2026-12-27T12:00:00Z"
T_START = "2026-12-27T11:30:00Z"
T_RUN = "2026-12-27T11:40:00Z"
T_STOP = "2026-12-27T11:50:00Z"
T_END = "2026-12-27T11:55:00Z"
T_OLD_START = "2026-12-20T00:00:00Z"
T_OLD_STOP = "2026-12-20T00:10:00Z"


def make_background_job_lifecycle_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering jobs_healthy_verified, unknown_incomplete, and blocked_job_lifecycle_violation."""
    pol = bjl.validate_policy(None)
    cmd_srv = bjl.digest_command_text("python3 -m http.server 8080")
    cmd_api = bjl.digest_command_text("python3 app_server.py --port 8081")
    cmd_worker = bjl.digest_command_text("python3 worker_loop.py")

    def _s(
        sid: str,
        status: str,
        *,
        owner: str = "Agent-1",
        start: str = T_START,
        end: str | None = T_END,
        claimed: list[str] | None = None,
        declared_label: str | None = None,
    ) -> dict[str, Any]:
        return bjl.build_session_record(
            session_id=sid,
            owner_label=owner,
            status=status,
            started_at_utc=start,
            ended_at_utc=end,
            claimed_job_ids=claimed,
            declared_label=declared_label,
        )

    def _j(
        jid: str,
        sid: str,
        purpose: str,
        cmd_digest: str,
        *,
        wd: str = "/srv/work/case-a",
        env_keys: tuple[str, ...] = ("PATH", "APP_PORT"),
        path_declared: bool = True,
        port: int | None = 8080,
        proto: str | None = "tcp",
        ttl: int | None = 3600,
        state: str = "stopped",
        start: str = T_START,
        rec: str = T_STOP,
        declared_label: str | None = None,
    ) -> dict[str, Any]:
        return bjl.build_job_record(
            job_id=jid,
            owner_session_id=sid,
            purpose_label=purpose,
            command_digest=cmd_digest,
            working_dir_shape=wd,
            env_keys=env_keys,
            path_declared=path_declared,
            port=port,
            protocol=proto,
            ttl_seconds=ttl,
            declared_state=state,
            started_at_utc=start,
            recorded_at_utc=rec,
            declared_label=declared_label,
        )

    def _ev(eid: str, jid: str, kind: str, *, outcome: str = "ok", ts: str = T_STOP, note: str | None = None) -> dict[str, Any]:
        return bjl.build_lifecycle_event(
            event_id=eid,
            job_id=jid,
            event_kind=kind,
            outcome=outcome,
            recorded_at_utc=ts,
            detail_note=note,
        )

    def _lst(lid: str, port: int, bind_addr: str) -> dict[str, Any]:
        return pea.build_listener_record(
            listener_id=lid,
            node_id="node-a1",
            port=port,
            protocol="tcp",
            bind_address=bind_addr,
            owner_label="Agent-1",
            declared_intent="local_preview",
            published_via="host",
            is_control_plane=False,
            recorded_at_utc=T_STOP,
        )

    return {
        "schema": "gov_core.background_job_lifecycle_manifest/1",
        "case_id": "Case-BackgroundJobLifecycle-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "node-a1",
        "notes": "Synthetic generic-label fixture for background job and server lifecycle ledger across step_budget, steering_inbox, and policy_compile (t3os #8).",
        "cases": [
            {
                "run_id": "run-a-healthy-reconciled",
                "surface": "step_budget",
                "sessions": [_s("sess-a", "ended", claimed=["job-a-1", "job-a-2"])],
                "jobs": [
                    _j("job-a-1", "sess-a", "Case-A preview server", cmd_srv, port=8080, state="stopped"),
                    _j("job-a-2", "sess-a", "Case-A bounded worker", cmd_worker, port=8081, ttl=600, state="expired"),
                ],
                "events": [
                    _ev("ev-a-1", "job-a-1", "start_claimed", ts=T_RUN),
                    _ev("ev-a-2", "job-a-1", "stop_recorded", ts=T_STOP, note="Clean stop"),
                    _ev("ev-a-3", "job-a-2", "start_claimed", ts=T_RUN),
                    _ev("ev-a-4", "job-a-2", "expire_recorded", ts=T_STOP, note="TTL expired cleanly"),
                ],
                "exposure_inventory": [
                    _lst("lst-a-8080", 8080, "127.0.0.1"),
                    _lst("lst-a-8081", 8081, "127.0.0.1"),
                ],
                "policy": pol,
            },
            {
                "run_id": "run-b-healthy-active-bounded",
                "surface": "step_budget",
                "sessions": [_s("sess-b", "active", end=None, claimed=["job-b-1"])],
                "jobs": [
                    _j("job-b-1", "sess-b", "Case-B active preview", cmd_srv, port=8090, ttl=3600, state="running-claimed"),
                ],
                "events": [
                    _ev("ev-b-1", "job-b-1", "start_claimed", ts=T_RUN),
                ],
                "exposure_inventory": [
                    _lst("lst-b-8090", 8090, "127.0.0.1"),
                ],
                "policy": pol,
            },
            {
                "run_id": "run-c-unknown-stopped-no-event",
                "surface": "steering_inbox",
                "sessions": [_s("sess-c", "ended", claimed=["job-c-1"])],
                "jobs": [
                    _j("job-c-1", "sess-c", "Case-C claimed stopped", cmd_api, port=None, proto=None, state="stopped", declared_label="stopped"),
                ],
                "events": [],
                "policy": pol,
                "declared_label": "clean",
            },
            {
                "run_id": "run-d-unknown-stale-missing-owner",
                "surface": "policy_compile",
                "sessions": [_s("sess-d-other", "ended", start=T_OLD_START, end=T_OLD_STOP, claimed=[])],
                "jobs": [
                    _j("job-d-1", "sess-d-missing", "Case-D stale job", cmd_worker, port=None, proto=None, start=T_OLD_START, rec=T_OLD_STOP, state="stopped"),
                ],
                "events": [
                    _ev("ev-d-1", "job-d-1", "stop_recorded", ts=T_OLD_STOP),
                ],
                "policy": pol,
                "declared_label": "latest",
            },
            {
                "run_id": "run-e-blocked-orphan-past-ttl",
                "surface": "steering_inbox",
                "sessions": [_s("sess-e", "ended", claimed=["job-e-orph"])],
                "jobs": [
                    _j("job-e-orph", "sess-e", "Case-E orphaned server", cmd_srv, port=8085, ttl=60, state="running-claimed", declared_label="healthy"),
                ],
                "events": [
                    _ev("ev-e-1", "job-e-orph", "start_claimed", ts=T_RUN),
                ],
                "policy": pol,
                "declared_label": "safe",
            },
            {
                "run_id": "run-f-blocked-no-ttl-immortal",
                "surface": "policy_compile",
                "sessions": [_s("sess-f", "active", end=None, claimed=["job-f-nottl"])],
                "jobs": [
                    _j("job-f-nottl", "sess-f", "Case-F immortal job", cmd_worker, port=None, proto=None, ttl=None, state="running-claimed", declared_label="immortal"),
                ],
                "events": [
                    _ev("ev-f-1", "job-f-nottl", "start_claimed", ts=T_RUN),
                ],
                "policy": pol,
                "declared_label": "managed",
            },
            {
                "run_id": "run-g-blocked-port-conflict",
                "surface": "steering_inbox",
                "sessions": [_s("sess-g", "active", end=None, claimed=["job-g-1", "job-g-2"])],
                "jobs": [
                    _j("job-g-1", "sess-g", "Case-G server A", cmd_srv, port=9090, state="running-claimed"),
                    _j("job-g-2", "sess-g", "Case-G server B", cmd_api, port=9090, state="running-claimed"),
                ],
                "events": [
                    _ev("ev-g-1", "job-g-1", "start_claimed", ts=T_RUN),
                    _ev("ev-g-2", "job-g-2", "start_claimed", ts=T_RUN),
                ],
                "policy": pol,
                "declared_label": "clean",
            },
            {
                "run_id": "run-h-blocked-dropped-and-expired-running",
                "surface": "step_budget",
                "sessions": [_s("sess-h", "active", end=None, claimed=["job-h-1"])],
                "jobs": [
                    _j("job-h-1", "sess-h", "Case-H expired still running", cmd_srv, port=8095, ttl=60, state="running-claimed", declared_label="healthy"),
                    _j("job-h-2", "sess-h", "Case-H dropped from claim", cmd_worker, port=None, proto=None, state="stopped"),
                ],
                "events": [
                    _ev("ev-h-1", "job-h-1", "start_claimed", ts=T_RUN),
                    _ev("ev-h-2", "job-h-2", "stop_recorded", ts=T_STOP),
                ],
                "policy": pol,
                "declared_label": "reconciled",
            },
        ],
    }
