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


def _exhaustive_feasible_exists(tasks: list[dict], wins: list[dict]) -> bool:
    """Independent brute-force exhaustive integer start-time feasibility oracle for small queues."""
    t_by_id = {t["task_id"]: t for t in tasks}
    wins_by_res: dict[str, list[dict]] = {}
    for w in wins:
        wins_by_res.setdefault(w["resource_id"], []).append(w)
    ids = sorted(t_by_id)
    placed: dict[str, tuple[str, int, int, int]] = {}  # tid -> (wid, s, e, cost)
    used_cap: dict[str, int] = {w["window_id"]: 0 for w in wins}

    def _bt(i: int) -> bool:
        if i == len(ids):
            # Verify all precedence constraints.
            for tid in ids:
                s_t = placed[tid][1]
                for d in t_by_id[tid]["depends_on"]:
                    if placed[d][2] > s_t:
                        return False
            return True
        tid = ids[i]
        t = t_by_id[tid]
        dur = t["duration_interval"]["high"]
        cost = t["cost_interval"]["high"]
        ddl = t["deadline"]
        for w in wins_by_res.get(t["resource_id"], []):
            if cost > w["capacity"] - used_cap[w["window_id"]]:
                continue
            lo = max(t["release_at"], w["start"])
            hi = min(w["end"], ddl) if ddl is not None else w["end"]
            for s in range(lo, hi - dur + 1):
                e = s + dur
                if any(
                    ow == w["window_id"] and s < oe and e > os
                    for ow, os, oe, _ in placed.values()
                ):
                    continue
                placed[tid] = (w["window_id"], s, e, cost)
                used_cap[w["window_id"]] += cost
                if _bt(i + 1):
                    return True
                used_cap[w["window_id"]] -= cost
                del placed[tid]
        return False

    return _bt(0)


def test_item0_delayed_placement_counterexample_not_falsely_infeasible() -> None:
    """Counterexample: feasible ONLY by delaying a task in the second window past a deadline-bound chain."""
    w1 = qs.build_resource_window(window_id="w1", resource_id="r1", start=0, end=3, capacity=10, captured_at_utc=T1)
    w2 = qs.build_resource_window(window_id="w2", resource_id="r1", start=3, end=10, capacity=10, captured_at_utc=T1)
    # Chain c -> b: c finishes at 4 on r2, b must run on r1 at [4, 6) due to deadline=6.
    w_r2 = qs.build_resource_window(window_id="w-r2", resource_id="r2", start=0, end=10, capacity=10, captured_at_utc=T1)
    t_a = qs.build_task(task_id="a", resource_id="r1", duration_interval={"low": 2, "high": 2}, cost_interval={"low": 1, "high": 1}, release_at=0, deadline=10, captured_at_utc=T1)
    t_c = qs.build_task(task_id="c", resource_id="r2", duration_interval={"low": 4, "high": 4}, cost_interval={"low": 1, "high": 1}, release_at=0, deadline=10, captured_at_utc=T1)
    t_b = qs.build_task(task_id="b", resource_id="r1", duration_interval={"low": 2, "high": 2}, cost_interval={"low": 1, "high": 1}, depends_on=["c"], release_at=0, deadline=6, captured_at_utc=T1)
    # Also add filler d filling w1=[0,3) so a is forced into w2=[3,10) where earliest slot [3,5) blocks b=[4,6).
    t_d = qs.build_task(task_id="d", resource_id="r1", duration_interval={"low": 3, "high": 3}, cost_interval={"low": 1, "high": 1}, release_at=0, deadline=3, captured_at_utc=T1)

    tasks = [t_a, t_b, t_c, t_d]
    wins = [w1, w2, w_r2]
    assert _exhaustive_feasible_exists(tasks, wins) is True
    r = qs.evaluate_queue_schedule(run_id="r-delay", surface="time_window", as_of_utc=AS_OF, tasks=tasks, resource_windows=wins)
    assert r["verdict"] != "infeasible_certified"
    assert r["verdict"] == "scheduled_proposed"
    assert qs.verify_queue_schedule(r, run_id="r-delay", surface="time_window", as_of_utc=AS_OF, tasks=tasks, resource_windows=wins)["verified"] is True


def test_item0_seeded_bruteforce_solver_never_falsely_certifies_infeasible() -> None:
    """Property check: on seeded random small queues, infeasible_certified must match exhaustive integer oracle."""
    import random

    rng = random.Random(20261227)
    for trial in range(150):
        # 2 windows on r1 (+ optional r2 window), 3-4 tasks with random deps, releases, deadlines, costs.
        w1 = qs.build_resource_window(window_id="w1", resource_id="r1", start=0, end=rng.randint(2, 5), capacity=rng.randint(2, 6), captured_at_utc=T1)
        w2 = qs.build_resource_window(window_id="w2", resource_id="r1", start=w1["end"], end=w1["end"] + rng.randint(3, 6), capacity=rng.randint(2, 6), captured_at_utc=T1)
        wins = [w1, w2]
        horizon = w2["end"]
        n = rng.randint(3, 4)
        tasks: list[dict] = []
        for i in range(n):
            deps = [f"t{j}" for j in range(i) if rng.random() < 0.35]
            dur = rng.randint(1, 3)
            rel = rng.randint(0, max(0, horizon - 2))
            ddl = rng.randint(rel + 1, horizon) if rng.random() < 0.7 else horizon
            cost = rng.randint(1, 3)
            tasks.append(
                qs.build_task(
                    task_id=f"t{i}",
                    resource_id="r1",
                    duration_interval={"low": dur, "high": dur},
                    cost_interval={"low": cost, "high": cost},
                    depends_on=deps,
                    release_at=rel,
                    deadline=ddl,
                    captured_at_utc=T1,
                )
            )
        r = qs.evaluate_queue_schedule(run_id=f"r-bf-{trial}", surface="time_window", as_of_utc=AS_OF, tasks=tasks, resource_windows=wins)
        feasible_oracle = _exhaustive_feasible_exists(tasks, wins)
        if r["verdict"] == "infeasible_certified":
            assert feasible_oracle is False, f"trial={trial} falsely certified infeasible!"
        elif r["verdict"] == "scheduled_proposed":
            assert feasible_oracle is True, f"trial={trial} claimed feasible when oracle said infeasible!"


def test_item0_minimal_conflict_sets_all_three_shapes() -> None:
    # 1. Two 10-unit tasks in one 10-unit window -> minimal set MUST be ['a', 'b'] with resource & window named!
    w_ten = qs.build_resource_window(window_id="w-ten", resource_id="r-one", start=0, end=10, capacity=20, captured_at_utc=T1)
    t_a = qs.build_task(task_id="a", resource_id="r-one", duration_interval={"low": 10, "high": 10}, cost_interval={"low": 1, "high": 1}, captured_at_utc=T1)
    t_b = qs.build_task(task_id="b", resource_id="r-one", duration_interval={"low": 10, "high": 10}, cost_interval={"low": 1, "high": 1}, captured_at_utc=T1)
    r_two = qs.evaluate_queue_schedule(run_id="r-two", surface="time_window", as_of_utc=AS_OF, tasks=[t_a, t_b], resource_windows=[w_ten])
    assert r_two["verdict"] == "infeasible_certified"
    cert_two = r_two["infeasibility_certificate"]
    assert sorted(cert_two["minimal_conflict_set"]) == ["a", "b"]
    assert len(cert_two["minimal_conflict_set"]) == len(set(cert_two["minimal_conflict_set"]))
    assert cert_two["resource_id"] == "r-one"
    assert cert_two["window_ids"] == ["w-ten"]

    # 2. Capacity exhaustion: 60 + 60 + 1 vs capacity 100 -> minimal set MUST be the two 60s (NOT the 1)!
    w_cap = qs.build_resource_window(window_id="w-cap", resource_id="r-cap", start=0, end=30, capacity=100, captured_at_utc=T1)
    t_60a = qs.build_task(task_id="big-a", resource_id="r-cap", duration_interval={"low": 1, "high": 1}, cost_interval={"low": 60, "high": 60}, captured_at_utc=T1)
    t_60b = qs.build_task(task_id="big-b", resource_id="r-cap", duration_interval={"low": 1, "high": 1}, cost_interval={"low": 60, "high": 60}, captured_at_utc=T1)
    t_1 = qs.build_task(task_id="tiny-1", resource_id="r-cap", duration_interval={"low": 1, "high": 1}, cost_interval={"low": 1, "high": 1}, captured_at_utc=T1)
    r_ex = qs.evaluate_queue_schedule(run_id="r-ex", surface="budget_ledger", as_of_utc=AS_OF, tasks=[t_60a, t_60b, t_1], resource_windows=[w_cap])
    assert r_ex["verdict"] == "infeasible_certified"
    cert_ex = r_ex["infeasibility_certificate"]
    assert cert_ex["conflict_kind"] == "resource_capacity_exhausted"
    assert cert_ex["minimal_conflict_set"] == ["big-a", "big-b"]
    assert cert_ex["resource_id"] == "r-cap"
    assert cert_ex["window_ids"] == ["w-cap"]

    # 3. Cycle set must NOT repeat the start node (and self-loop must be [u], not [u, u]).
    ta = qs.build_task(task_id="c-a", resource_id="r-cap", duration_interval={"low": 1, "high": 1}, cost_interval={"low": 1, "high": 1}, depends_on=["c-b"], captured_at_utc=T1)
    tb = qs.build_task(task_id="c-b", resource_id="r-cap", duration_interval={"low": 1, "high": 1}, cost_interval={"low": 1, "high": 1}, depends_on=["c-a"], captured_at_utc=T1)
    r_cyc = qs.evaluate_queue_schedule(run_id="r-cyc-min", surface="step_budget", as_of_utc=AS_OF, tasks=[ta, tb], resource_windows=[w_cap])
    mcs_cyc = r_cyc["infeasibility_certificate"]["minimal_conflict_set"]
    assert len(mcs_cyc) == len(set(mcs_cyc)) == 2
    assert set(mcs_cyc) == {"c-a", "c-b"}
    assert r_cyc["infeasibility_certificate"]["resource_id"] == "r-cap"
    assert r_cyc["infeasibility_certificate"]["window_ids"] == ["w-cap"]

    t_self = qs.build_task(task_id="self-x", resource_id="r-cap", duration_interval={"low": 1, "high": 1}, cost_interval={"low": 1, "high": 1}, depends_on=["self-x"], captured_at_utc=T1)
    r_self = qs.evaluate_queue_schedule(run_id="r-self", surface="step_budget", as_of_utc=AS_OF, tasks=[t_self], resource_windows=[w_cap])
    assert r_self["infeasibility_certificate"]["minimal_conflict_set"] == ["self-x"]


def test_item0_no_source_reseal_projections_and_minors() -> None:
    tasks, wins = _basic_tasks_and_windows()
    r_ok = qs.evaluate_queue_schedule(run_id="r-ok", surface="time_window", as_of_utc=AS_OF, tasks=tasks, resource_windows=wins)

    # Unverified projections carry explicit seal-only label!
    assert qs.project_to_step_budget(r_ok)["export_verification"] == "seal_and_shape_only_not_source_rederived"
    assert qs.project_to_budget_ledger(r_ok)["export_verification"] == "seal_and_shape_only_not_source_rederived"
    assert qs.project_to_time_window(r_ok)["export_verification"] == "seal_and_shape_only_not_source_rederived"

    # Re-sealed mutations on feasible report MUST fail across ALL no-source surfaces.
    for _mut_name, mut in (
        # Overlapping / dependency-violating schedule entry!
        ("overlap_dep", lambda r: r["schedule"][1].update({"start": 2, "end": 5})),
        # Forged slack!
        ("forged_slack", lambda r: r["schedule"][0].update({"slack": 99})),
        # Forged total_cost_low_optimistic = 0!
        ("low_zero", lambda r: r.update({"total_cost_low_optimistic": 0})),
        # Inflated denominator window/edge/solver counts!
        ("inflated_window", lambda r: r["denominator"].update({"window_count": 99})),
        ("inflated_edge", lambda r: r["denominator"].update({"dependency_edge_count": 99})),
        ("inflated_solver", lambda r: r["denominator"].update({"solver_steps_used": 99999})),
        # De-scoped surface name!
        ("descoped_surface", lambda r: r.update({"surface": "live_pyjobshop_runtime"})),
        # Null resource/window ids!
        ("null_resource", lambda r: r["schedule"][0].update({"resource_id": None})),
        ("null_window", lambda r: r["schedule"][0].update({"window_id": None})),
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

    # Infeasible report re-sealed mutations!
    w_late = qs.build_resource_window(window_id="w-late", resource_id="cap-5h", start=10, end=20, capacity=50, captured_at_utc=T1)
    t_early = qs.build_task(task_id="t-early", resource_id="cap-5h", duration_interval={"low": 1, "high": 2}, cost_interval={"low": 1, "high": 1}, deadline=5, captured_at_utc=T1)
    r_inf = qs.evaluate_queue_schedule(
        run_id="r-inf", surface="time_window", as_of_utc=AS_OF, tasks=[t_early], resource_windows=[w_late], declared_label="optimal!"
    )
    assert r_inf["verdict"] == "infeasible_certified"
    assert r_inf["label_contradicts_shape"] is True
    assert "favourable_label_optimal_contradicts_infeasible_certified" in r_inf["contradictions"]

    for mut in (
        lambda r: r.update({"total_cost_used": 999}),
        lambda r: r.update({"total_duration_used": 999}),
        lambda r: r.update({"partial": False}),
        lambda r: r.update({"contradictions": [], "label_contradicts_shape": False}),
        lambda r: r["infeasibility_certificate"].update({"minimal_conflict_set": ["t-early", "t-early"]}),
        lambda r: r["infeasibility_certificate"].update({"minimal_conflict_set": [None]}),
        lambda r: r["infeasibility_certificate"].update({"explanation": None}),
        lambda r: r["infeasibility_certificate"].update({"window_ids": None}),
    ):
        forged = copy.deepcopy(r_inf)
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

    # Scope synonyms contradicted!
    for scope in ("global", "site-wide", "complete", "full", "universe"):
        r_sc = qs.evaluate_queue_schedule(run_id="r-sc", surface="time_window", as_of_utc=AS_OF, tasks=tasks, resource_windows=wins, declared_scope=scope)
        assert r_sc["verdict"] == "incomplete"
        assert "subset_presented_as_fleet_whole" in r_sc["contradictions"]

    # max_record_age_seconds > 7 days rejected (tightened from 1 year)!
    with pytest.raises(qs.QueueSchedulerFailure, match="out_of_bounds"):
        qs.validate_policy({"max_record_age_seconds": 31_536_000})


def test_item0_scope_token_normalization_optimality_labels_and_future_as_of() -> None:
    """Permanent negative test (Pylibs #6 residual 1 & minors): token-normalized scope, optimal/best contradiction, future as_of_utc."""
    tasks, wins = _basic_tasks_and_windows()

    for sc in (
        "entire_dataset",
        "total",
        "full_dataset",
        "entire-dataset",
        "Full Dataset",
        "whole_queue",
        "all-tasks",
        "universe_view",
        "global_scope",
        "complete_view",
        "fleet_view",
        "site-wide",
    ):
        r = qs.evaluate_queue_schedule(
            run_id="r-item0-sc",
            surface="time_window",
            as_of_utc=AS_OF,
            tasks=tasks,
            resource_windows=wins,
            declared_scope=sc,
        )
        assert r["verdict"] == "incomplete", f"scope={sc!r} got {r['verdict']!r}"
        assert r["partial"] is True
        assert r["complete"] is False
        assert r["claim_blocked"] is True
        assert r["fleet_wide_verified"] is False
        assert "subset_presented_as_fleet_whole" in r["contradictions"]
        kg = qs.export_queue_schedule_kg_triples(r)
        assert any(t["predicate"] == "qsch_complete" and t["object"] == "false" for t in kg["triples"])
        for proj_fn in (qs.project_to_step_budget, qs.project_to_budget_ledger, qs.project_to_time_window):
            proj = proj_fn(r)
            assert proj["complete"] is False
            assert proj["claim_blocked"] is True

        forged = copy.deepcopy(r)
        forged.update({"verdict": "scheduled_proposed", "partial": False, "complete": True, "claim_blocked": False, "contradictions": [], "label_contradicts_shape": False})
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

    # Exact-component matching must not false-positive on unrelated derivatives or honest subset scopes.
    for benign_sc in ("totality", "fulfillment", "subset_sample", "local_subset"):
        r_ok = qs.evaluate_queue_schedule(
            run_id="r-item0-ok",
            surface="time_window",
            as_of_utc=AS_OF,
            tasks=tasks,
            resource_windows=wins,
            declared_scope=benign_sc,
        )
        assert r_ok["verdict"] == "scheduled_proposed", f"benign scope={benign_sc!r} falsely blocked"
        assert r_ok["claim_blocked"] is False

    # Optimality labels ("optimal", "optimal!", "best") contradicted even on scheduled_proposed.
    for opt_lbl, norm_lbl in (("optimal", "optimal"), ("optimal!", "optimal"), ("best", "best")):
        r_opt = qs.evaluate_queue_schedule(
            run_id="r-item0-opt",
            surface="time_window",
            as_of_utc=AS_OF,
            tasks=tasks,
            resource_windows=wins,
            declared_label=opt_lbl,
        )
        assert r_opt["optimal_claimed"] is False
        assert r_opt["label_contradicts_shape"] is True
        expected_c = f"optimality_label_{norm_lbl}_contradicts_non_optimal_proposal"
        assert expected_c in r_opt["contradictions"]
        forged_opt = copy.deepcopy(r_opt)
        forged_opt.update({"contradictions": [], "label_contradicts_shape": False})
        forged_opt["evaluation_seal"] = qs.compute_evaluation_seal(forged_opt)
        for fn in (
            qs.verify_queue_schedule,
            qs.export_queue_schedule_kg_triples,
            qs.project_to_step_budget,
            qs.project_to_budget_ledger,
            qs.project_to_time_window,
        ):
            with pytest.raises(qs.QueueSchedulerFailure, match="dropped optimality contradiction"):
                fn(forged_opt)

    # Future as_of_utc rejected at evaluation AND on re-sealed no-source verify/KG/projections.
    future_as_of = "2099-01-01T00:00:00Z"
    with pytest.raises(qs.QueueSchedulerFailure, match="future_timestamp"):
        qs.evaluate_queue_schedule(
            run_id="r-item0-fut",
            surface="time_window",
            as_of_utc=future_as_of,
            tasks=tasks,
            resource_windows=wins,
        )
    r_base = qs.evaluate_queue_schedule(
        run_id="r-item0-base",
        surface="time_window",
        as_of_utc=AS_OF,
        tasks=tasks,
        resource_windows=wins,
    )
    forged_fut = copy.deepcopy(r_base)
    forged_fut["as_of_utc"] = future_as_of
    forged_fut["evaluation_seal"] = qs.compute_evaluation_seal(forged_fut)
    for fn in (
        qs.verify_queue_schedule,
        qs.export_queue_schedule_kg_triples,
        qs.project_to_step_budget,
        qs.project_to_budget_ledger,
        qs.project_to_time_window,
    ):
        with pytest.raises(qs.QueueSchedulerFailure, match="future_timestamp"):
            fn(forged_fut)
