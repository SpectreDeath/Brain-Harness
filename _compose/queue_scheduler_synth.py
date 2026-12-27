"""Synthetic generic-label fixture generator for Pylibs #5 constraint queue scheduling."""

from __future__ import annotations

from typing import Any

from _compose import queue_scheduler as qs

AS_OF_UTC = "2026-12-27T12:00:00Z"
T1 = "2026-12-27T11:30:00Z"


def make_queue_scheduler_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering feasible, unknown-cost, infeasible-cycle, infeasible-deadline, timeout, and empty cases."""
    pol = qs.validate_policy(None)
    pol_tiny = qs.validate_policy({"max_solver_steps": 10})

    t_a = qs.build_task(
        task_id="task-alpha",
        resource_id="cap-5h",
        duration_interval={"low": 2, "high": 4},
        cost_interval={"low": 10, "high": 20},
        release_at=0,
        deadline=20,
        captured_at_utc=T1,
    )
    t_b = qs.build_task(
        task_id="task-beta",
        resource_id="cap-5h",
        duration_interval={"low": 1, "high": 3},
        cost_interval={"low": 5, "high": 15},
        depends_on=["task-alpha"],
        release_at=0,
        deadline=20,
        captured_at_utc=T1,
    )
    w_main = qs.build_resource_window(
        window_id="win-cap-5h-1",
        resource_id="cap-5h",
        start=0,
        end=20,
        capacity=50,
        captured_at_utc=T1,
    )

    t_unk_cost = qs.build_task(
        task_id="task-unknown-cost",
        resource_id="cap-5h",
        duration_interval={"low": 1, "high": 2},
        cost_interval=None,
        captured_at_utc=T1,
    )

    t_cyc_a = qs.build_task(
        task_id="task-cyc-a",
        resource_id="cap-5h",
        duration_interval={"low": 1, "high": 2},
        cost_interval={"low": 1, "high": 2},
        depends_on=["task-cyc-b"],
        captured_at_utc=T1,
    )
    t_cyc_b = qs.build_task(
        task_id="task-cyc-b",
        resource_id="cap-5h",
        duration_interval={"low": 1, "high": 2},
        cost_interval={"low": 1, "high": 2},
        depends_on=["task-cyc-a"],
        captured_at_utc=T1,
    )

    w_late = qs.build_resource_window(
        window_id="win-late-1",
        resource_id="cap-weekly",
        start=10,
        end=30,
        capacity=50,
        captured_at_utc=T1,
    )
    t_early_ddl = qs.build_task(
        task_id="task-early-deadline",
        resource_id="cap-weekly",
        duration_interval={"low": 1, "high": 2},
        cost_interval={"low": 1, "high": 2},
        deadline=5,
        captured_at_utc=T1,
        declared_label="optimal",
    )

    many_tasks = [
        qs.build_task(
            task_id=f"task-bt-{i}",
            resource_id="cap-5h",
            duration_interval={"low": 5, "high": 5},
            cost_interval={"low": 5, "high": 5},
            captured_at_utc=T1,
        )
        for i in range(6)
    ]
    many_wins = [
        qs.build_resource_window(
            window_id=f"win-bt-{i}",
            resource_id="cap-5h",
            start=i * 10,
            end=i * 10 + 6,
            capacity=5,
            captured_at_utc=T1,
        )
        for i in range(6)
    ]

    return {
        "schema": "gov_core.queue_scheduler_manifest/1",
        "case_id": "Case-QueueScheduler-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-gov-1",
        "notes": "Synthetic generic-label fixture for constraint queue scheduling with infeasibility certificates (Pylibs #5).",
        "cases": [
            {
                "run_id": "run-a-scheduled-proposed",
                "surface": "time_window",
                "tasks": [t_a, t_b],
                "resource_windows": [w_main],
                "policy": pol,
            },
            {
                "run_id": "run-b-incomplete-unknown-cost",
                "surface": "budget_ledger",
                "tasks": [t_unk_cost],
                "resource_windows": [w_main],
                "policy": pol,
            },
            {
                "run_id": "run-c-infeasible-cycle",
                "surface": "step_budget",
                "tasks": [t_cyc_a, t_cyc_b],
                "resource_windows": [w_main],
                "policy": pol,
            },
            {
                "run_id": "run-d-infeasible-deadline-before-window",
                "surface": "time_window",
                "tasks": [t_early_ddl],
                "resource_windows": [w_late],
                "policy": pol,
            },
            {
                "run_id": "run-e-unknown-solver-timeout",
                "surface": "step_budget",
                "tasks": many_tasks,
                "resource_windows": many_wins,
                "policy": pol_tiny,
            },
            {
                "run_id": "run-f-unknown-empty-queue",
                "surface": "budget_ledger",
                "tasks": [],
                "resource_windows": [w_main],
                "policy": pol,
            },
        ],
    }
