"""Integration tests for Decepticon #7 Item 2: time-window bounds wired into model_gateway."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = HARNESS_ROOT.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
for p in (str(TOOLS_DIR), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from _compose.policy_compile import POLICY_SOURCE_SCHEMA, compile_policy_for_surface  # noqa: E402
from _compose.time_window import TIME_WINDOW_BOUND_SCHEMA, compile_time_window_bound  # noqa: E402
from portal_core.io_guard import TargetFailure  # noqa: E402
from portal_core.model_gateway import (  # noqa: E402
    compute_decision_seal,
    evaluate_model_gateway,
    record_completion_debit,
    verify_routing_decision,
)


def _sample_bound() -> dict[str, Any]:
    return compile_time_window_bound({
        "schema": TIME_WINDOW_BOUND_SCHEMA,
        "bound_id": "tw-mg-1",
        "label": "Subject-1 gateway schedule",
        "timezone": "UTC",
        "authorized_windows": [
            {"kind": "absolute", "start": "2026-12-26T09:00:00Z", "end": "2026-12-26T17:00:00Z", "label": "day"}
        ],
        "blackout_windows": [
            {"kind": "absolute", "start": "2026-12-26T12:00:00Z", "end": "2026-12-26T13:00:00Z", "label": "maintenance"}
        ],
    })


def _base_manifest(as_of: str = "2026-12-26T10:00:00Z", **overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "gateway_id": "gw-subject-tw",
        "as_of_utc": as_of,
        "endpoints": [
            {
                "label": "ep-local",
                "kind": "local",
                "transport": "loopback_http",
                "endpoint_url": "http://127.0.0.1:11434/v1",
                "runtime": "llama.cpp",
                "loop_control": "startup_bound",
                "cost_class": "local_free",
                "bounds": {"max_tokens": 4096, "context_limit": 8192, "loop_count": 2},
                "fallbacks": [],
            }
        ],
        "health_probes": {
            "ep-local": {"status": "healthy", "probed_at_utc": as_of}
        },
        "budget_state": {
            "scope_type": "fleet",
            "scope_id": "fleet-1",
            "spend_coverage": "complete",
            "cap_pct_limit": 100.0,
            "cap_pct_spent": 10.0,
            "max_tokens": 100000,
            "tokens_spent": 1000,
            "max_loops": 50,
            "loops_spent": 2,
        },
        "step_budget": {"max_steps": 10, "soft_warn_fraction": 0.8, "steps_used": 1},
        "requests": [],
    }
    doc.update(overrides)
    return doc


def test_model_gateway_time_window_inside_outside_blackout_and_mid_batch_crossing() -> None:
    tw = _sample_bound()
    manifest = _base_manifest(
        as_of="2026-12-26T11:30:00Z",
        time_window_bound=tw,
        require_time_window=True,
        requests=[
            {"decision_id": "d-in", "task_class": "triage", "target": "t1", "as_of_utc": "2026-12-26T11:45:00Z", "requested_tokens": 256},
            {"decision_id": "d-blk", "task_class": "triage", "target": "t2", "as_of_utc": "2026-12-26T12:10:00Z", "requested_tokens": 256},
            {"decision_id": "d-out", "task_class": "triage", "target": "t3", "as_of_utc": "2026-12-26T18:00:00Z", "requested_tokens": 256},
            {"decision_id": "d-res", "task_class": "triage", "target": "t4", "as_of_utc": "2026-12-26T13:00:00Z", "requested_tokens": 256},
        ],
    )
    data = evaluate_model_gateway(manifest)["facets"]["model_gateway"]["data"]
    assert data["counts"]["routed_count"] == 2
    assert data["counts"]["paused_count"] == 2
    by_id = {d["decision_id"]: d for d in data["decisions"]}

    assert by_id["d-in"]["decision"] == "routed"
    assert by_id["d-in"]["time_window_verdict"] == "inside_authorized"
    assert verify_routing_decision(by_id["d-in"])["decision"] == "routed"

    # Crossed into blackout mid-batch => paused with derived resume_at, zero debit.
    assert by_id["d-blk"]["decision"] == "paused"
    assert by_id["d-blk"]["chosen_endpoint"] is None
    assert by_id["d-blk"]["ledger_debit"]["debit_allowed"] is False
    assert by_id["d-blk"]["time_window_verdict"] == "blackout"
    assert by_id["d-blk"]["resume_at"] == "2026-12-26T13:00:00Z"
    assert by_id["d-blk"]["pause_state"]["state"] == "paused"
    assert by_id["d-blk"]["absence_claimable"] is False
    assert verify_routing_decision(by_id["d-blk"])["decision"] == "paused"

    # Completion debit on paused decision refused.
    with pytest.raises(TargetFailure) as exc_deb:
        record_completion_debit(by_id["d-blk"], receipt_digest="a" * 64, actual_tokens=10, actual_loops=1, actual_cap_pct=0.0)
    assert exc_deb.value.failure_kind == "integrity"

    # Outside authorized => paused with resume_at=None (no further window).
    assert by_id["d-out"]["decision"] == "paused"
    assert by_id["d-out"]["time_window_verdict"] == "outside_authorized"
    assert by_id["d-out"]["resume_at"] is None
    assert by_id["d-out"]["resume_at_status"] == "unknown"

    # At exact blackout end (13:00Z) => proceeds again.
    assert by_id["d-res"]["decision"] == "routed"
    assert by_id["d-res"]["time_window_verdict"] == "inside_authorized"

    # Forged paused decision claiming debit_allowed=True rejected.
    bad_paused = dict(by_id["d-blk"])
    bad_paused["chosen_endpoint"] = "ep-local"
    bad_paused["decision_seal"] = compute_decision_seal(bad_paused)
    with pytest.raises(TargetFailure) as exc_vp:
        verify_routing_decision(bad_paused)
    assert exc_vp.value.failure_kind == "integrity"


def test_model_gateway_no_bound_required_and_compiled_policy_override_refused() -> None:
    # No bound declared + require_time_window=True => paused unknown, absence false.
    m_req = _base_manifest(
        require_time_window=True,
        requests=[{"decision_id": "d-unk", "task_class": "triage", "target": "t1", "requested_tokens": 128}],
    )
    d_req = evaluate_model_gateway(m_req)["facets"]["model_gateway"]["data"]
    assert d_req["time_window_status"] == "unknown"
    assert d_req["decisions"][0]["decision"] == "paused"
    assert d_req["decisions"][0]["time_window_verdict"] == "unknown"
    assert d_req["decisions"][0]["absence_claimable"] is False
    assert "time_window_unknown_required" in d_req["decisions"][0]["reason_codes"]

    # Compiled policy binds time_window; manifest/request override with wider window refused.
    tw = _sample_bound()
    wider = compile_time_window_bound({
        **{k: v for k, v in tw.items() if k not in ("derived_shape", "bound_hash", "bound_seal", "absence_claimable")},
        "blackout_windows": [],
    })
    src = {
        "schema": POLICY_SOURCE_SCHEMA,
        "policy_id": "pol-mg-tw",
        "policy_version": "1.0.0",
        "label": "Subject-1",
        "issued_at_utc": "2026-12-26T08:00:00Z",
        "bounds": {
            "allowed_endpoints": ["ep-local"],
            "step_limits": {"max_steps": 10},
            "time_window": tw,
        },
        "surfaces": ["model_gateway"],
    }
    cp = compile_policy_for_surface(src, "model_gateway")
    m_ok = _base_manifest(
        as_of="2026-12-26T12:15:00Z",
        compiled_policy=cp,
        policy_source=src,
        requests=[{"decision_id": "d-cp-blk", "task_class": "triage", "target": "t1", "requested_tokens": 128}],
    )
    res_ok = evaluate_model_gateway(m_ok)["facets"]["model_gateway"]["data"]
    assert res_ok["decisions"][0]["decision"] == "paused"
    assert res_ok["decisions"][0]["time_window_verdict"] == "blackout"

    with pytest.raises(TargetFailure) as exc_ov:
        evaluate_model_gateway({**m_ok, "time_window_bound": wider})
    assert exc_ov.value.failure_kind == "policy"

    with pytest.raises(TargetFailure) as exc_rq:
        evaluate_model_gateway({
            **m_ok,
            "requests": [{"decision_id": "d-rq-ov", "task_class": "triage", "target": "t1", "requested_tokens": 128, "time_window_bound": wider}],
        })
    assert exc_rq.value.failure_kind == "policy"

    # Empty allowlist still denies all (regression guard).
    m_deny = _base_manifest(
        allowlist=[],
        time_window_bound=tw,
        as_of="2026-12-26T10:00:00Z",
        requests=[{"decision_id": "d-deny", "task_class": "triage", "target": "t1", "requested_tokens": 128}],
    )
    res_deny = evaluate_model_gateway(m_deny)["facets"]["model_gateway"]["data"]
    assert res_deny["decisions"][0]["decision"] == "refused"
    assert "empty_allowlist_deny_all" in res_deny["decisions"][0]["reason_codes"]


def test_portal_hub_card_copies_identical_time_window() -> None:
    src = (HARNESS_ROOT / "CARD.md").read_text(encoding="utf-8")
    mirror = (REPO_ROOT / "cards" / "harness-portal-hub.md").read_text(encoding="utf-8")
    assert src == mirror
    assert "Time-window bounds (`time_window` wiring on `model_gateway`)" in src
