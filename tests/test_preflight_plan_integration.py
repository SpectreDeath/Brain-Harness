"""Integration tests for Strata #7 preflight plan + per-surface connect check across wired surfaces, CLI, KG recipe, and fixture."""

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

from _compose import preflight_plan as pp  # noqa: E402
from _compose import preflight_plan_synth as pps  # noqa: E402
from gov_core.preflight_plan import (  # noqa: E402
    evaluate_preflight_plan_manifest,
    run_preflight_plan_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "preflight_plan_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "preflight_plan_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_6_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == pps.make_preflight_plan_manifest()

    report = run_preflight_plan_manifest(FIXTURE_PATH, as_of_utc=pps.AS_OF_UTC)
    assert report["case_id"] == "Case-PreflightPlan-1"
    assert report["case_count"] == 6
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["budget_ledger", "capability_contracts", "probe_certify"]
    assert report["de_scoped_surfaces"] == [
        "live_model_gateway_preflight",
        "live_mcp_connect_probe",
        "live_cloud_quota_api",
        "live_disk_statvfs_probe",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["plan_id"]: c for c in report["cases"]}
    assert by_id["plan-a-sufficient"]["verdict"] == "sufficient"
    assert by_id["plan-a-sufficient"]["proceed_allowed"] is True
    assert by_id["plan-a-sufficient"]["budget_ledger_projection"]["spend_authorized"] is True
    assert by_id["plan-a-sufficient"]["capability_contract_projection"]["cost_bounds_satisfied"] is True
    assert by_id["plan-a-sufficient"]["probe_certify_projection"]["live_certified"] is False

    assert by_id["plan-b-insufficient-refused"]["verdict"] == "refused_insufficient"
    assert by_id["plan-b-insufficient-refused"]["pre_spend_refused"] is True
    assert by_id["plan-b-insufficient-refused"]["spend_incurred"] is False
    assert by_id["plan-b-insufficient-refused"]["label_contradicts_shape"] is True
    assert by_id["plan-b-insufficient-refused"]["refusal_record"] is not None

    assert by_id["plan-c-unknown-cost-blocked"]["verdict"] == "refused_unknown_cost"
    assert by_id["plan-c-unknown-cost-blocked"]["budget_ledger_projection"]["cost_coverage"] == "unknown"
    assert by_id["plan-c-unknown-cost-blocked"]["budget_ledger_projection"]["spend_authorized"] is False
    assert by_id["plan-c-unknown-cost-blocked"]["capability_contract_projection"]["cost_status"] == "unknown"

    assert by_id["plan-d-unprobed-surface-unknown"]["verdict"] == "refused_surface_unprobed"
    assert by_id["plan-d-unprobed-surface-unknown"]["probe_certify_projection"]["surfaces"]["probe_certify"]["readiness"] == "unknown"

    assert by_id["plan-e-surface-probe-failed"]["verdict"] == "refused_surface_failed"
    assert by_id["plan-e-surface-probe-failed"]["probe_certify_projection"]["surfaces"]["probe_certify"]["readiness"] == "failed"
    assert by_id["plan-e-surface-probe-failed"]["label_contradicts_shape"] is True

    assert by_id["plan-f-variance-overrun-recorded"]["verdict"] == "sufficient"
    assert by_id["plan-f-variance-overrun-recorded"]["reconciliation"]["reconciliation_status"] == "overrun"
    assert by_id["plan-f-variance-overrun-recorded"]["reconciliation"]["overrun_dimensions"] == ["cap_pct", "context_tokens", "time_seconds"]


def test_wrapper_manifest_strictness() -> None:
    base = pps.make_preflight_plan_manifest()

    bad_top = copy.deepcopy(base)
    bad_top["skip_preflight"] = True
    with pytest.raises(pp.PreflightPlanFailure, match="unknown_key"):
        evaluate_preflight_plan_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["assume_sufficient"] = True
    with pytest.raises(pp.PreflightPlanFailure, match="unknown_key"):
        evaluate_preflight_plan_manifest(bad_case)

    dup_pid = copy.deepcopy(base)
    dup_pid["cases"][1]["plan_id"] = dup_pid["cases"][0]["plan_id"]
    with pytest.raises(pp.PreflightPlanFailure, match="duplicate_plan_id"):
        evaluate_preflight_plan_manifest(dup_pid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_cloud_quota_api"
    with pytest.raises(pp.PreflightPlanFailure, match="unsupported_surface"):
        evaluate_preflight_plan_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 123
    with pytest.raises(pp.PreflightPlanFailure, match="type_error"):
        evaluate_preflight_plan_manifest(bad_type)

    # Non-finite floats in step costs or bounds via wrapper raise PreflightPlanFailure (never raw ValueError).
    for bad_nf in (float("nan"), float("inf"), float("-inf")):
        nf_step = copy.deepcopy(base)
        nf_step["cases"][0]["steps"][0]["costs"]["context_tokens"] = bad_nf
        with pytest.raises(pp.PreflightPlanFailure):
            evaluate_preflight_plan_manifest(nf_step)
        nf_bound = copy.deepcopy(base)
        nf_bound["cases"][0]["bounds"]["cap_pct"] = bad_nf
        with pytest.raises(pp.PreflightPlanFailure):
            evaluate_preflight_plan_manifest(nf_bound)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "preflight-plan", str(FIXTURE_PATH), "--as-of", pps.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-PreflightPlan-1"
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

    run_dir = tmp_path / "preflight_plan_run"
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
    assert "conn:runtime-governor-preflight-plan-manifest-json" in receipt["connections_used"]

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
        "sufficient",
        "refused_insufficient",
        "refused_unknown_cost",
        "refused_surface_unprobed",
        "refused_surface_failed",
    ):
        assert any(t["predicate"] == "preflight_verdict" and t["object"] == v for t in triples)
    assert any(t["predicate"] == "preflight_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert any(t["predicate"] == "preflight_reconciliation_status" and t["object"] == "overrun" for t in triples)
    assert all(t["object"] == "false" for t in triples if t["predicate"].endswith("absence_claimable"))


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-preflight-plan-manifest-json" for c in conns["connections"])

    arch = (_REPO_ROOT / "_compose" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert f"`{len(recipe_files)}` multi-harness recipes" in arch
    assert f"`{len(conns['connections'])}` `connections.json` bindings" in arch

    agents = (_REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert f"`connections.json` holds `{len(conns['connections'])}` entries" in agents

    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for marker in (
        "preflight-plan",
        "budget_ledger",
        "capability_contracts",
        "probe_certify",
        "preflight_plan_kg_chain.json",
        "live_model_gateway_preflight",
        "live_mcp_connect_probe",
        "live_cloud_quota_api",
        "live_disk_statvfs_probe",
    ):
        assert marker in c1
