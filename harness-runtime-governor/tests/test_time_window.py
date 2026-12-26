"""Tests for gov_core time_window adapter and CARD parity (Item 1)."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = HARNESS_ROOT.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from gov_core import (  # noqa: E402
    TIME_WINDOW_BOUND_SCHEMA,
    TargetFailure,
    compile_time_window_checked,
    evaluate_time_window_checked,
    verify_time_window_checked,
)


def test_gov_core_time_window_adapter_and_failure_mapping() -> None:
    raw = {
        "schema": TIME_WINDOW_BOUND_SCHEMA,
        "bound_id": "tw-gov-1",
        "label": "Subject-1",
        "timezone": "UTC",
        "authorized_windows": [
            {"kind": "absolute", "start": "2026-12-26T09:00:00Z", "end": "2026-12-26T17:00:00Z", "label": "day"}
        ],
        "blackout_windows": [],
    }
    compiled = compile_time_window_checked(raw)
    assert verify_time_window_checked(compiled)["bound_hash"] == compiled["bound_hash"]

    dec = evaluate_time_window_checked("model_gateway", compiled, as_of="2026-12-26T10:00:00Z")
    assert dec["verdict"] == "inside_authorized"
    assert dec["absence_claimable"] is False

    dec_none = evaluate_time_window_checked("model_gateway", None, as_of="2026-12-26T10:00:00Z")
    assert dec_none["verdict"] == "unknown"
    assert dec_none["absence_claimable"] is False

    with pytest.raises(TargetFailure) as exc:
        compile_time_window_checked({**raw, "ignore_blackout": True})
    assert exc.value.failure_kind == "malformed"


def test_card_copies_identical_time_window_item1() -> None:
    src = (HARNESS_ROOT / "CARD.md").read_text(encoding="utf-8")
    mirror = (REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert src == mirror
    assert "Time-window bounds scope (`time_window`, `verify-time-window`)" in src


def test_step_budget_mid_run_blackout_pause_and_resume() -> None:
    from gov_core import (
        compile_time_window_bound,
        evaluate_step_budget_run,
        verify_step_budget_ledger,
    )

    tw = compile_time_window_bound({
        "schema": TIME_WINDOW_BOUND_SCHEMA,
        "bound_id": "tw-sb-1",
        "label": "Subject-1 step schedule",
        "timezone": "UTC",
        "authorized_windows": [
            {"kind": "absolute", "start": "2026-12-26T09:00:00Z", "end": "2026-12-26T17:00:00Z", "label": "day"}
        ],
        "blackout_windows": [
            {"kind": "absolute", "start": "2026-12-26T12:00:00Z", "end": "2026-12-26T13:00:00Z", "label": "maintenance"}
        ],
    })

    # Step 1 inside proceeds (cost=1); step 2 hits blackout (paused, cost=0); step 3 before resume_at stays paused (cost=0);
    # step 4 at 13:00Z resumes (cost=1); summary finishes complete.
    ld = evaluate_step_budget_run(
        {
            "run_id": "run-sb-tw-1",
            "budget": {"max_steps": 5},
            "time_window": tw,
            "start_as_of_utc": "2026-12-26T11:30:00Z",
            "steps": [
                {"step_id": "s1", "kind": "tool", "tool_name": "read_file", "timestamp_utc": "2026-12-26T11:45:00Z"},
                {"step_id": "s2", "kind": "tool", "tool_name": "read_file", "timestamp_utc": "2026-12-26T12:05:00Z"},
                {"step_id": "s3", "kind": "tool", "tool_name": "read_file", "timestamp_utc": "2026-12-26T12:30:00Z"},
                {"step_id": "s4", "kind": "tool", "tool_name": "read_file", "timestamp_utc": "2026-12-26T13:00:00Z"},
                {"step_id": "s5", "kind": "summary", "summary": "Finished after blackout.", "timestamp_utc": "2026-12-26T13:05:00Z"},
            ],
        },
        now_utc="2026-12-26T14:00:00Z",
    )
    assert ld["verdict"] == "complete"
    assert ld["steps_used"] == 2.0  # paused steps NOT consumed as work steps!
    assert ld["paused_step_count"] == 2
    assert ld["paused"] is False
    assert ld["absence_claimable"] is False
    tr_by_id = {t["step_id"]: t for t in ld["transitions"]}
    assert tr_by_id["s2"]["outcome"] == "paused_time_window"
    assert tr_by_id["s2"]["step_cost"] == 0.0
    assert tr_by_id["s2"]["resume_at"] == "2026-12-26T13:00:00Z"
    assert tr_by_id["s3"]["outcome"] == "paused_time_window"
    assert tr_by_id["s3"]["step_cost"] == 0.0
    assert tr_by_id["s4"]["outcome"] == "executed"
    assert verify_step_budget_ledger(ld, now_utc="2026-12-26T14:00:00Z")["verdict"] == "complete"

    # Run ending while paused reads verdict='paused', complete=False, partial=True.
    ld_paused = evaluate_step_budget_run(
        {
            "run_id": "run-sb-tw-paused",
            "budget": {"max_steps": 5},
            "time_window": tw,
            "start_as_of_utc": "2026-12-26T11:30:00Z",
            "steps": [
                {"step_id": "p1", "kind": "tool", "tool_name": "read_file", "timestamp_utc": "2026-12-26T11:45:00Z"},
                {"step_id": "p2", "kind": "tool", "tool_name": "read_file", "timestamp_utc": "2026-12-26T12:15:00Z"},
            ],
        },
        now_utc="2026-12-26T14:00:00Z",
    )
    assert ld_paused["verdict"] == "paused"
    assert ld_paused["paused"] is True
    assert ld_paused["complete"] is False
    assert ld_paused["partial"] is True
    assert ld_paused["resume_at"] == "2026-12-26T13:00:00Z"
    assert ld_paused["pause_state"]["state"] == "paused"

    # Forged supplied complete=True on paused run rejected fail-closed.
    with pytest.raises(TargetFailure) as exc_fc:
        evaluate_step_budget_run(
            {
                "run_id": "run-sb-tw-forge",
                "budget": {"max_steps": 5},
                "time_window": tw,
                "start_as_of_utc": "2026-12-26T12:15:00Z",
                "steps": [{"step_id": "f1", "kind": "tool", "tool_name": "read_file", "timestamp_utc": "2026-12-26T12:20:00Z"}],
                "complete": True,
            },
            now_utc="2026-12-26T14:00:00Z",
        )
    assert exc_fc.value.failure_kind == "integrity"

    # Step claiming allowed=True while in blackout rejected fail-closed.
    with pytest.raises(TargetFailure) as exc_al:
        evaluate_step_budget_run(
            {
                "run_id": "run-sb-tw-exec",
                "budget": {"max_steps": 5},
                "time_window": tw,
                "start_as_of_utc": "2026-12-26T12:15:00Z",
                "steps": [{"step_id": "e1", "kind": "tool", "tool_name": "read_file", "timestamp_utc": "2026-12-26T12:20:00Z", "allowed": True}],
            },
            now_utc="2026-12-26T14:00:00Z",
        )
    assert exc_al.value.failure_kind == "integrity"


def test_fixture_case_timewindow_1_verdicts_kg_and_cli() -> None:
    import json
    import subprocess

    from gov_core import run_time_window_manifest

    fixture = HARNESS_ROOT / "fixtures" / "time_window_manifest.json"
    report = run_time_window_manifest(fixture, now_utc="2026-12-26T12:00:00Z", repo_root=REPO_ROOT)
    assert report["case_id"] == "Case-TimeWindow-1"
    assert report["status"] == "partial"
    assert report["absence_claimable"] is False
    assert report["fleet_view"]["all_surfaces_time_bounded"] is False
    assert report["fleet_view"]["unknown_count"] > 0

    by_id = {c["case_id"]: c for c in report["cases"]}
    assert by_id["Case-A"]["verdict"] == "inside_authorized"
    assert by_id["Case-B"]["verdict"] == "outside_authorized"
    assert by_id["Case-B"]["resume_at"] == "2026-12-26T09:00:00Z"
    assert by_id["Case-C"]["verdict"] == "blackout"
    assert by_id["Case-C"]["resume_at"] == "2026-12-26T13:00:00Z"
    assert by_id["Case-D"]["verdict"] == "inside_authorized"
    assert [s["action"] for s in by_id["Case-D"]["mid_run_trace"]] == ["proceed", "pause", "resume_proceed"]
    assert by_id["Case-E"]["verdict"] == "unknown"
    assert by_id["Case-E"]["absence_claimable"] is False
    assert by_id["Case-F"]["unrestricted_by_shape"] is True
    assert by_id["Case-F"]["label_contradicts_shape"] is True

    # KG export preserves verdicts & resume_at verbatim without upgrading.
    triples = report["kg_triples"]["triples"]
    verdicts = {t["subject"]: t["object"] for t in triples if t["predicate"] == "has_time_window_verdict"}
    assert verdicts["time_window_case:Case-TimeWindow-1:Case-A"] == "inside_authorized"
    assert verdicts["time_window_case:Case-TimeWindow-1:Case-B"] == "outside_authorized"
    assert verdicts["time_window_case:Case-TimeWindow-1:Case-C"] == "blackout"
    assert verdicts["time_window_case:Case-TimeWindow-1:Case-E"] == "unknown"
    resumes = {t["subject"]: t["object"] for t in triples if t["predicate"] == "has_resume_at"}
    assert resumes["time_window_case:Case-TimeWindow-1:Case-C"] == "2026-12-26T13:00:00Z"
    assert resumes["time_window_case:Case-TimeWindow-1:Case-E"] == "unknown"

    # CLI smoke for time-window and verify-time-window.
    cli = HARNESS_ROOT / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
    p1 = subprocess.run(
        [sys.executable, str(cli), "time-window", str(fixture), "--now-utc", "2026-12-26T12:00:00Z", "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    out = json.loads(p1.stdout)
    assert out["case_id"] == "Case-TimeWindow-1"
    assert out["counts"]["blackout_count"] == 1
    assert out["counts"]["unknown_count"] == 1

    tmp_dir = HARNESS_ROOT / ".pytest_cache" / "tw_cli_smoke"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    case_c = by_id["Case-C"]
    b_file = tmp_dir / "b.json"
    d_file = tmp_dir / "d.json"
    b_file.write_text(json.dumps(json.loads(fixture.read_text(encoding="utf-8"))["cases"][2]["bound"]), encoding="utf-8")
    d_file.write_text(json.dumps(case_c["decision"]), encoding="utf-8")
    p2 = subprocess.run(
        [
            sys.executable, str(cli), "verify-time-window", str(b_file),
            "--surface-id", "model_gateway",
            "--as-of", "2026-12-26T12:15:00Z",
            "--decision-file", str(d_file),
            "--capability-id", "cap-subject-1",
        ],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    vout = json.loads(p2.stdout)
    assert vout["bound_verified"] is True
    assert vout["decision_verified"] is True
    assert vout["decision"]["verdict"] == "blackout"

    # Negative CLI: cross-surface swap exits 2 with integrity error.
    p3 = subprocess.run(
        [
            sys.executable, str(cli), "verify-time-window", str(b_file),
            "--surface-id", "step_budget_governor",
            "--as-of", "2026-12-26T12:15:00Z",
            "--decision-file", str(d_file),
            "--capability-id", "cap-subject-1",
        ],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert p3.returncode == 2
    assert json.loads(p3.stderr)["failure_kind"] == "integrity"
