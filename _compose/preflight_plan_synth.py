"""Synthetic generic-label fixture generator for Strata #7 preflight plan + per-surface connect check."""

from __future__ import annotations

from typing import Any

from _compose import preflight_plan as pp

AS_OF_UTC = "2026-12-26T12:00:00Z"
CHECKED_UTC = "2026-12-26T11:30:00Z"


def make_preflight_plan_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering all required Strata #7 Item 2 scenarios."""
    base_bounds = {
        "cap_pct": 25,
        "context_tokens": 50_000,
        "disk_bytes": 10_000_000,
        "time_seconds": 300,
        "steps": 10,
    }
    ok_checks = [
        pp.build_connect_check(
            surface_id="budget_ledger",
            executor_version="1.0.0",
            probe_mode="offline_fixture",
            task_probe_status="pass",
            tool_probe_status="pass",
            checked_at_utc=CHECKED_UTC,
            fleet_id="fleet-gov-1",
        ),
        pp.build_connect_check(
            surface_id="capability_contracts",
            executor_version="1.0.0",
            probe_mode="offline_fixture",
            task_probe_status="pass",
            tool_probe_status="pass",
            checked_at_utc=CHECKED_UTC,
            fleet_id="fleet-gov-1",
        ),
        pp.build_connect_check(
            surface_id="probe_certify",
            executor_version="1.0.0",
            probe_mode="offline_fixture",
            task_probe_status="pass",
            tool_probe_status="pass",
            checked_at_utc=CHECKED_UTC,
            fleet_id="fleet-gov-1",
        ),
    ]

    return {
        "schema": "gov_core.preflight_plan_manifest/1",
        "case_id": "Case-PreflightPlan-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-gov-1",
        "notes": "Synthetic generic-label fixture for preflight plan + per-surface connect check (Strata #7).",
        "cases": [
            {
                "plan_id": "plan-a-sufficient",
                "recipe_id": "recipe-case-a",
                "surface": "budget_ledger",
                "steps": [
                    {
                        "step_id": "step-1",
                        "surface": "budget_ledger",
                        "costs": {"cap_pct": 5, "context_tokens": 10_000, "disk_bytes": 1_000_000, "time_seconds": 60, "steps": 2},
                    },
                    {
                        "step_id": "step-2",
                        "surface": "capability_contracts",
                        "costs": {"cap_pct": 5, "context_tokens": 12_000, "disk_bytes": 1_500_000, "time_seconds": 45, "steps": 2},
                    },
                ],
                "bounds": base_bounds,
                "connect_checks": ok_checks[:2],
            },
            {
                "plan_id": "plan-b-insufficient-refused",
                "recipe_id": "recipe-case-b",
                "surface": "budget_ledger",
                "declared_label": "sufficient",
                "steps": [
                    {
                        "step_id": "step-1",
                        "surface": "budget_ledger",
                        "costs": {"cap_pct": 18, "context_tokens": 40_000, "disk_bytes": 2_000_000, "time_seconds": 120, "steps": 4},
                    },
                    {
                        "step_id": "step-2",
                        "surface": "capability_contracts",
                        "costs": {"cap_pct": 15, "context_tokens": 20_000, "disk_bytes": 2_000_000, "time_seconds": 90, "steps": 3},
                    },
                ],
                "bounds": base_bounds,
                "connect_checks": ok_checks[:2],
            },
            {
                "plan_id": "plan-c-unknown-cost-blocked",
                "recipe_id": "recipe-case-c",
                "surface": "capability_contracts",
                "declared_label": "clean",
                "steps": [
                    {
                        "step_id": "step-1",
                        "surface": "capability_contracts",
                        "costs": {"cap_pct": 5, "context_tokens": None, "disk_bytes": 1_000_000, "time_seconds": 60, "steps": 2},
                    }
                ],
                "bounds": base_bounds,
                "connect_checks": [ok_checks[1]],
            },
            {
                "plan_id": "plan-d-unprobed-surface-unknown",
                "recipe_id": "recipe-case-d",
                "surface": "probe_certify",
                "steps": [
                    {
                        "step_id": "step-1",
                        "surface": "probe_certify",
                        "costs": {"cap_pct": 3, "context_tokens": 5_000, "disk_bytes": 500_000, "time_seconds": 30, "steps": 1},
                    }
                ],
                "bounds": base_bounds,
                "connect_checks": [],
            },
            {
                "plan_id": "plan-e-surface-probe-failed",
                "recipe_id": "recipe-case-e",
                "surface": "probe_certify",
                "declared_label": "ready",
                "steps": [
                    {
                        "step_id": "step-1",
                        "surface": "probe_certify",
                        "costs": {"cap_pct": 3, "context_tokens": 5_000, "disk_bytes": 500_000, "time_seconds": 30, "steps": 1},
                    }
                ],
                "bounds": base_bounds,
                "connect_checks": [
                    pp.build_connect_check(
                        surface_id="probe_certify",
                        executor_version="1.0.0",
                        probe_mode="offline_fixture",
                        task_probe_status="pass",
                        tool_probe_status="fail",
                        checked_at_utc=CHECKED_UTC,
                        declared_label="working",
                        fleet_id="fleet-gov-1",
                    )
                ],
            },
            {
                "plan_id": "plan-f-variance-overrun-recorded",
                "recipe_id": "recipe-case-f",
                "surface": "budget_ledger",
                "steps": [
                    {
                        "step_id": "step-1",
                        "surface": "budget_ledger",
                        "costs": {"cap_pct": 5, "context_tokens": 10_000, "disk_bytes": 1_000_000, "time_seconds": 60, "steps": 2},
                    },
                    {
                        "step_id": "step-2",
                        "surface": "probe_certify",
                        "costs": {"cap_pct": 5, "context_tokens": 10_000, "disk_bytes": 1_000_000, "time_seconds": 60, "steps": 2},
                    },
                ],
                "bounds": base_bounds,
                "connect_checks": [ok_checks[0], ok_checks[2]],
                "actuals": [
                    {
                        "step_id": "step-1",
                        "costs": {"cap_pct": 9, "context_tokens": 14_000, "disk_bytes": 1_000_000, "time_seconds": 75, "steps": 2},
                    },
                    {
                        "step_id": "step-2",
                        "costs": {"cap_pct": 5, "context_tokens": 10_000, "disk_bytes": 1_000_000, "time_seconds": 55, "steps": 2},
                    },
                ],
            },
        ],
    }
