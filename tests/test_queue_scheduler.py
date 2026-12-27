"""Core unit tests & full negative-test matrix for Pylibs #5 constraint queue scheduling."""

from __future__ import annotations

import copy
from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import queue_scheduler as qs  # noqa: E402

AS_OF = "2026-12-27T12:00:00Z"
T1 = "2026-12-27T11:30:00Z"
STALE_T = "2026-12-20T00:00:00Z"
FUTURE_T = "2026-12-28T12:00:00Z"


def _basic_tasks_and_windows(*, ts: str = T1) -> tuple[list[dict], list[dict]]:
    t1 = qs.build_task(
        task_id="task-a",
        resource_id="cap-5h",
        duration_interval={"low": 2, "high": 4},
        cost_interval={"low": 10, "high": 20},
        release_at=0,
        deadline=20,
        captured_at_utc=ts,
    )
    t2 = qs.build_task(
        task_id="task-b",
        resource_id="cap-5h",
        duration_interval={"low": 1, "high": 3},
        cost_interval={"low": 5, "high": 15},
        depends_on=["task-a"],
        release_at=0,
        deadline=20,
        captured_at_utc=ts,
    )
    w1 = qs.build_resource_window(
        window_id="win-1",
        resource_id="cap-5h",
        start=0,
        end=20,
        capacity=50,
        captured_at_utc=ts,
    )
    return [t1, t2], [w1]


def test_feasible_conservative_schedule_and_human_checkpoint() -> None:
    tasks, wins = _basic_tasks_and_windows()
    r = qs.evaluate_queue_schedule(
        run_id="r-ok", surface="time_window", as_of_utc=AS_OF, tasks=tasks, resource_windows=wins
    )
    assert r["verdict"] == "scheduled_proposed"
    assert r["complete"] is True
    assert r["partial"] is False
    assert r["claim_blocked"] is False
    assert r["human_checkpoint_required"] is True
    assert r["auto_executed"] is False
    assert r["optimal_claimed"] is False
    assert r["absence_claimable"] is False
    assert r["bound_mode_used"] == "conservative_high_interval"
    assert r["total_duration_used"] == 7  # 4 + 3 (pessimistic high!)
    assert r["total_cost_used"] == 35  # 20 + 15 (pessimistic high!)
    assert r["total_cost_low_optimistic"] == 15  # 10 + 5 reported separately!
    assert len(r["schedule"]) == 2
    assert r["schedule"][0]["task_id"] == "task-a"
    assert r["schedule"][1]["task_id"] == "task-b"
    assert r["schedule"][1]["start"] >= r["schedule"][0]["end"]
    assert all(e["slack"] >= 0 for e in r["schedule"])

    # Shuffled input produces identical verdict & seal!
    r_sh = qs.evaluate_queue_schedule(
        run_id="r-ok", surface="time_window", as_of_utc=AS_OF, tasks=list(reversed(tasks)), resource_windows=wins
    )
    assert r_sh["evaluation_seal"] == r["evaluation_seal"]


def test_missing_empty_null_and_unknown_cost_never_zero() -> None:
    r_none = qs.evaluate_queue_schedule()
    assert r_none["verdict"] == "incomplete"
    assert r_none["complete"] is False
    assert r_none["absence_claimable"] is False

    _, wins = _basic_tasks_and_windows()
    r_emp = qs.evaluate_queue_schedule(
        run_id="r-emp", surface="budget_ledger", as_of_utc=AS_OF, tasks=[], resource_windows=wins
    )
    assert r_emp["verdict"] == "unknown_empty_queue"
    assert r_emp["complete"] is False

    t_unk_cost = qs.build_task(
        task_id="task-unk",
        resource_id="cap-5h",
        duration_interval={"low": 1, "high": 2},
        cost_interval=None,
        captured_at_utc=T1,
    )
    r_uc = qs.evaluate_queue_schedule(
        run_id="r-uc", surface="budget_ledger", as_of_utc=AS_OF, tasks=[t_unk_cost], resource_windows=wins
    )
    assert r_uc["verdict"] == "incomplete"
    assert r_uc["denominator"]["unknown_cost_task_count"] == 1
    assert r_uc["total_cost_used"] is None
    assert r_uc["total_cost_low_optimistic"] is None


def test_tailored_abuse_cycle_deadline_optimistic_capacity_duplicate_and_timeout() -> None:
    _, wins = _basic_tasks_and_windows()

    # 1. Dependency cycle -> infeasible certificate naming cycle!
    ta = qs.build_task(task_id="t-a", resource_id="cap-5h", duration_interval={"low": 1, "high": 1}, cost_interval={"low": 1, "high": 1}, depends_on=["t-b"], captured_at_utc=T1)
    tb = qs.build_task(task_id="t-b", resource_id="cap-5h", duration_interval={"low": 1, "high": 1}, cost_interval={"low": 1, "high": 1}, depends_on=["t-a"], captured_at_utc=T1)
    r_cyc = qs.evaluate_queue_schedule(run_id="r-cyc", surface="step_budget", as_of_utc=AS_OF, tasks=[ta, tb], resource_windows=wins)
    assert r_cyc["verdict"] == "infeasible_certified"
    assert r_cyc["infeasible"] is True
    assert r_cyc["schedule"] == []
    assert r_cyc["infeasibility_certificate"]["conflict_kind"] == "dependency_cycle"
    assert "t-a" in r_cyc["infeasibility_certificate"]["minimal_conflict_set"]

    # 2. Deadline before window opens!
    w_late = qs.build_resource_window(window_id="w-late", resource_id="cap-5h", start=10, end=20, capacity=50, captured_at_utc=T1)
    t_early = qs.build_task(task_id="t-early", resource_id="cap-5h", duration_interval={"low": 1, "high": 2}, cost_interval={"low": 1, "high": 1}, deadline=5, captured_at_utc=T1)
    r_dl = qs.evaluate_queue_schedule(run_id="r-dl", surface="time_window", as_of_utc=AS_OF, tasks=[t_early], resource_windows=[w_late])
    assert r_dl["verdict"] == "infeasible_certified"
    assert r_dl["infeasibility_certificate"]["conflict_kind"] == "deadline_before_window"

    # 3. Optimistic low fits capacity (10), pessimistic high exceeds capacity (25 > 20) -> infeasible!
    w_tight = qs.build_resource_window(window_id="w-tight", resource_id="cap-5h", start=0, end=20, capacity=20, captured_at_utc=T1)
    t_risk = qs.build_task(task_id="t-risk", resource_id="cap-5h", duration_interval={"low": 1, "high": 2}, cost_interval={"low": 10, "high": 25}, captured_at_utc=T1)
    r_cap = qs.evaluate_queue_schedule(run_id="r-cap", surface="budget_ledger", as_of_utc=AS_OF, tasks=[t_risk], resource_windows=[w_tight], declared_label="optimal")
    assert r_cap["verdict"] == "infeasible_certified"
    assert r_cap["infeasibility_certificate"]["conflict_kind"] == "cost_exceeds_window_capacity"
    assert r_cap["label_contradicts_shape"] is True

    # 4. Duplicate task ID raises!
    with pytest.raises(qs.QueueSchedulerFailure, match="duplicate_task_id"):
        qs.evaluate_queue_schedule(run_id="r-dup", surface="step_budget", as_of_utc=AS_OF, tasks=[t_risk, t_risk], resource_windows=[w_tight])

    # 5. Solver timeout -> unknown_solver_timeout (NEVER claimed optimal or infeasible)!
    # Create multiple tasks across multiple windows so backtracking hits step cap of 10.
    many_tasks = [
        qs.build_task(task_id=f"t-{i}", resource_id="cap-5h", duration_interval={"low": 5, "high": 5}, cost_interval={"low": 5, "high": 5}, captured_at_utc=T1)
        for i in range(6)
    ]
    many_wins = [
        qs.build_resource_window(window_id=f"w-{i}", resource_id="cap-5h", start=i * 10, end=i * 10 + 6, capacity=5, captured_at_utc=T1)
        for i in range(6)
    ]
    pol_tiny = qs.validate_policy({"max_solver_steps": 10})
    r_to = qs.evaluate_queue_schedule(run_id="r-to", surface="step_budget", as_of_utc=AS_OF, tasks=many_tasks, resource_windows=many_wins, policy=pol_tiny)
    assert r_to["verdict"] == "unknown_solver_timeout"
    assert r_to["solver_timed_out"] is True
    assert r_to["infeasible"] is False
    assert r_to["optimal_claimed"] is False
    assert r_to["infeasibility_certificate"] is None


def test_type_coercion_policy_flips_forgery_stale_future_and_no_source_rejection() -> None:
    for bad_k in (
        "allow_drop_tasks",
        "allow_unknown_cost_as_zero",
        "allow_optimistic_bounds",
        "allow_auto_execute",
        "skip_human_checkpoint",
        "skip_deadline_check",
        "skip_dependency_check",
        "skip_stale_check",
        "trust_label",
    ):
        with pytest.raises(qs.QueueSchedulerFailure, match="policy_floor_violation"):
            qs.validate_policy({bad_k: True})
        with pytest.raises(qs.QueueSchedulerFailure, match="type_error"):
            qs.validate_policy({bad_k: "false"})
    with pytest.raises(qs.QueueSchedulerFailure, match="unknown_policy_key"):
        qs.validate_policy({"bypass_cap": True})
    with pytest.raises(qs.QueueSchedulerFailure, match="null_policy_field"):
        qs.validate_policy({"max_solver_steps": None})
    with pytest.raises(qs.QueueSchedulerFailure, match="type_error"):
        qs.validate_policy({"max_tasks": True})
    for bad_b in (0, -3, 10**400, 2.5):
        with pytest.raises(qs.QueueSchedulerFailure):
            qs.validate_policy({"max_tasks": bad_b})
    with pytest.raises(qs.QueueSchedulerFailure, match="non_finite_json"):
        qs.strict_loads('{"x": NaN}')
    with pytest.raises(qs.QueueSchedulerFailure, match="duplicate_json_key"):
        qs.strict_loads('{"a": 1, "a": 2}')

    # Stale & future!
    st_tasks, st_wins = _basic_tasks_and_windows(ts=STALE_T)
    assert qs.evaluate_queue_schedule(run_id="r-st", surface="time_window", as_of_utc=AS_OF, tasks=st_tasks, resource_windows=st_wins)["verdict"] == "stale_record"
    ft_tasks, ft_wins = _basic_tasks_and_windows(ts=FUTURE_T)
    with pytest.raises(qs.QueueSchedulerFailure, match="future_timestamp"):
        qs.evaluate_queue_schedule(run_id="r-fut", surface="time_window", as_of_utc=AS_OF, tasks=ft_tasks, resource_windows=ft_wins)

    # Subset presented as fleet never completes!
    tasks, wins = _basic_tasks_and_windows()
    r_sub = qs.evaluate_queue_schedule(run_id="r-sub", surface="step_budget", as_of_utc=AS_OF, tasks=tasks, resource_windows=wins, declared_scope="fleet")
    assert r_sub["verdict"] == "incomplete"
    assert "subset_presented_as_fleet_whole" in r_sub["contradictions"]

    # Missing seal raises QueueSchedulerFailure (never raw KeyError).
    with pytest.raises(qs.QueueSchedulerFailure, match="missing_report_fields"):
        qs.export_queue_schedule_kg_triples({"run_id": "x"})

    # Re-sealed forgery & null-field rejection across ALL no-source surfaces!
    r_ok = qs.evaluate_queue_schedule(run_id="r-ok", surface="time_window", as_of_utc=AS_OF, tasks=tasks, resource_windows=wins)
    assert qs.verify_queue_schedule(r_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert qs.verify_queue_schedule(r_ok, run_id="r-ok", surface="time_window", as_of_utc=AS_OF, tasks=tasks, resource_windows=wins)["verified"] is True

    for mut in (
        lambda r: r.update({"auto_executed": True}),
        lambda r: r.update({"human_checkpoint_required": False}),
        lambda r: r.update({"optimal_claimed": True}),
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r.update({"policy": None}),
        lambda r: r.update({"limitations": None}),
        lambda r: r.update({"wired_surfaces": None}),
        lambda r: r.update({"recorded_at_utc": FUTURE_T}),
        lambda r: r.update({"bound_mode_used": "optimistic_low"}),
        lambda r: r["schedule"][0].update({"cost_used": 10}),  # optimistic low substituted!
        lambda r: r["denominator"].update({"dropped_task_count": 1}),
        lambda r: r.update({"total_cost_used": 999}),
    ):
        forged = copy.deepcopy(r_ok)
        mut(forged)
        forged["evaluation_seal"] = qs.compute_evaluation_seal(forged)
        for fn in (
            qs.verify_queue_schedule,
            qs.export_queue_schedule_kg_triples,
            qs.project_to_step_budget,
            qs.project_to_budget_ledger,
            qs.project_to_time_window,
        ):
            with pytest.raises(qs.QueueSchedulerFailure):
                fn(forged)


def test_boundary_floors_accepted() -> None:
    pol = qs.validate_policy({"max_solver_steps": qs.MAX_SOLVER_STEPS_FLOOR, "max_record_age_seconds": qs.MAX_RECORD_AGE_FLOOR})
    boundary_ts = "2026-12-27T11:59:00Z"  # exactly 60s == MAX_RECORD_AGE_FLOOR
    tasks, wins = _basic_tasks_and_windows(ts=boundary_ts)
    r = qs.evaluate_queue_schedule(run_id="r-bnd", surface="time_window", as_of_utc=AS_OF, tasks=tasks, resource_windows=wins, policy=pol)
    assert r["verdict"] == "scheduled_proposed"
    assert r["complete"] is True

    # CARD parity across both copies!
    c_a = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c_b = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c_a == c_b
    for marker in (
        "_compose.queue_scheduler",
        "infeasible_certified",
        "unknown_solver_timeout",
        "live_pyjobshop_runtime",
        "live_ortools_cpsat_solver",
        "live_queue_auto_executor",
        "live_quota_api_probe",
    ):
        assert marker in c_a
