"""Integration tests for Pylibs #5 constraint queue scheduling across wired surfaces, CLI, KG recipe, and fixture."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
_GOV_TOOLS = _REPO_ROOT / "harness-runtime-governor" / "_tools"
if str(_GOV_TOOLS) not in sys.path:
    sys.path.insert(0, str(_GOV_TOOLS))

from _compose import queue_scheduler as qs  # noqa: E402
from _compose import queue_scheduler_synth as qss  # noqa: E402
from gov_core.queue_scheduler import (  # noqa: E402
    evaluate_queue_scheduler_manifest,
    run_queue_scheduler_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "queue_scheduler_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "queue_scheduler_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_6_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == qss.make_queue_scheduler_manifest()

    report = run_queue_scheduler_manifest(FIXTURE_PATH, as_of_utc=qss.AS_OF_UTC)
    assert report["case_id"] == "Case-QueueScheduler-1"
    assert report["case_count"] == 6
    assert report["human_checkpoint_required"] is True
    assert report["auto_executed"] is False
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["step_budget", "budget_ledger", "time_window"]
    assert report["de_scoped_surfaces"] == [
        "live_pyjobshop_runtime",
        "live_ortools_cpsat_solver",
        "live_queue_auto_executor",
        "live_quota_api_probe",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["run_id"]: c for c in report["cases"]}

    a = by_id["run-a-scheduled-proposed"]
    assert a["verdict"] == "scheduled_proposed"
    assert a["complete"] is True
    assert a["total_cost_used"] == 35
    assert a["total_cost_low_optimistic"] == 15
    assert a["budget_ledger_projection"]["total_cost_used"] == 35
    assert a["step_budget_projection"]["human_checkpoint_required"] is True

    b = by_id["run-b-incomplete-unknown-cost"]
    assert b["verdict"] == "incomplete"
    assert b["total_cost_used"] is None
    assert b["budget_ledger_projection"]["unknown_cost_task_count"] == 1

    c = by_id["run-c-infeasible-cycle"]
    assert c["verdict"] == "infeasible_certified"
    assert c["infeasibility_certificate"]["conflict_kind"] == "dependency_cycle"

    d = by_id["run-d-infeasible-deadline-before-window"]
    assert d["verdict"] == "infeasible_certified"
    assert d["infeasibility_certificate"]["conflict_kind"] == "deadline_before_window"
    assert d["label_contradicts_shape"] is True

    e = by_id["run-e-unknown-solver-timeout"]
    assert e["verdict"] == "unknown_solver_timeout"
    assert e["solver_timed_out"] is True
    assert e["infeasible"] is False

    f = by_id["run-f-unknown-empty-queue"]
    assert f["verdict"] == "unknown_empty_queue"
    assert f["complete"] is False


def test_wrapper_manifest_strictness() -> None:
    base = qss.make_queue_scheduler_manifest()

    bad_top = copy.deepcopy(base)
    bad_top["allow_auto_execute"] = True
    with pytest.raises(qs.QueueSchedulerFailure, match="unknown_key"):
        evaluate_queue_scheduler_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["allow_drop_tasks"] = True
    with pytest.raises(qs.QueueSchedulerFailure, match="unknown_key"):
        evaluate_queue_scheduler_manifest(bad_case)

    dup_rid = copy.deepcopy(base)
    dup_rid["cases"][1]["run_id"] = dup_rid["cases"][0]["run_id"]
    with pytest.raises(qs.QueueSchedulerFailure, match="duplicate_run_id"):
        evaluate_queue_scheduler_manifest(dup_rid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_pyjobshop_runtime"
    with pytest.raises(qs.QueueSchedulerFailure, match="unsupported_surface"):
        evaluate_queue_scheduler_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 999
    with pytest.raises(qs.QueueSchedulerFailure, match="type_error"):
        evaluate_queue_scheduler_manifest(bad_type)

    empty_cases = copy.deepcopy(base)
    empty_cases["cases"] = []
    with pytest.raises(qs.QueueSchedulerFailure, match="invalid_cases"):
        evaluate_queue_scheduler_manifest(empty_cases)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "queue-schedule", str(FIXTURE_PATH), "--as-of", qss.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-QueueScheduler-1"
    assert cli_out["auto_executed"] is False
    assert cli_out["absence_claimable"] is False

    recipe = json.loads(RECIPE_PATH.read_text(encoding="utf-8"))
    assert recipe["effects_strict"] is True

    val_proc = subprocess.run(
        [sys.executable, str(COMPOSE_CLI), "validate-recipe", str(RECIPE_PATH)],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(val_proc.stdout)
    assert val["valid"] is True
    assert val["step_count"] == 4
    assert val["effects_audit"]["undeclared_needs_steps"] == []
    assert val["effects_audit"]["unknown_fails_steps"] == []

    run_dir = tmp_path / "queue_scheduler_run"
    receipt_path = run_dir / "receipt.json"
    run_proc = subprocess.run(
        [
            sys.executable,
            str(COMPOSE_CLI),
            "run",
            str(RECIPE_PATH),
            "--run-dir",
            str(run_dir),
            "-o",
            str(receipt_path),
            "--detail",
            "summary",
        ],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    receipt = json.loads(run_proc.stdout)
    assert receipt["verified"] is True
    assert receipt["artifacts_verified"] is True
    assert "conn:runtime-governor-queue-scheduler-manifest-json" in receipt["connections_used"]

    insp_proc = subprocess.run(
        [sys.executable, str(COMPOSE_CLI), "inspect-receipt", str(receipt_path)],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(insp_proc.stdout)["verified"] is True

    kg_out = json.loads((run_dir / "kg_export" / "stdout.json").read_text(encoding="utf-8"))
    triples = kg_out["triples"]
    assert triples
    for v in (
        "scheduled_proposed",
        "incomplete",
        "infeasible_certified",
        "unknown_solver_timeout",
        "unknown_empty_queue",
    ):
        assert any(t["predicate"] == "qsch_verdict" and t["object"] == v for t in triples)
    assert any(t["predicate"] == "qsch_conflict_kind" and t["object"] == "dependency_cycle" for t in triples)
    assert any(t["predicate"] == "qsch_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert all(t["object"] == "false" for t in triples if t["predicate"].endswith("absence_claimable"))
    assert all(t["object"] == "false" for t in triples if t["predicate"] == "qsch_auto_executed")


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-queue-scheduler-manifest-json" for c in conns["connections"])

    arch = (_REPO_ROOT / "_compose" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert f"`{len(recipe_files)}` multi-harness recipes" in arch
    assert f"across all `{len(recipe_files)}` recipes" in arch
    assert f"`{len(conns['connections'])}` `connections.json` bindings" in arch

    agents = (_REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert f"`connections.json` holds `{len(conns['connections'])}` entries" in agents

    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for marker in (
        "queue_scheduler",
        "step_budget",
        "budget_ledger",
        "time_window",
        "queue_scheduler_kg_chain.json",
        "live_pyjobshop_runtime",
        "live_ortools_cpsat_solver",
        "live_queue_auto_executor",
        "live_quota_api_probe",
    ):
        assert marker in c1
