"""Integration tests for Pylibs #1 capability-metered execution across wired surfaces, CLI, KG recipe, and fixture."""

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

from _compose import capability_meter as cm  # noqa: E402
from _compose import capability_meter_synth as cms  # noqa: E402
from gov_core.capability_meter import (  # noqa: E402
    evaluate_capability_meter_manifest,
    run_capability_meter_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "capability_meter_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "capability_meter_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_6_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == cms.make_capability_meter_manifest()

    report = run_capability_meter_manifest(FIXTURE_PATH, as_of_utc=cms.AS_OF_UTC)
    assert report["case_id"] == "Case-CapabilityMeter-1"
    assert report["case_count"] == 6
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["steering_inbox", "step_budget", "confinement"]
    assert report["de_scoped_surfaces"] == [
        "live_monty_interpreter_runtime",
        "live_os_syscall_sandbox",
        "live_mcp_tool_interceptor",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["session_id"]: c for c in report["cases"]}

    a = by_id["sess-a-completed-metered"]
    assert a["verdict"] == "completed_metered"
    assert a["complete"] is True
    assert a["partial"] is False
    assert a["steering_inbox_projection"]["all_calls_mediated"] is True
    assert a["step_budget_projection"]["partial"] is False
    assert a["confinement_projection"]["os_sandbox_enforced"] is False
    assert a["confinement_projection"]["enforcement_level"] == "profile_only"

    b = by_id["sess-b-fuel-exhausted-partial"]
    assert b["verdict"] == "halted_fuel_exhausted"
    assert b["partial"] is True
    assert b["fuel_exhausted_dimensions"] == ["allocations"]

    c = by_id["sess-c-undeclared-call-blocked"]
    assert c["verdict"] == "blocked_undeclared_call"
    assert c["elevated_by_shape"] is True
    assert c["label_contradicts_shape"] is True
    assert c["claim_blocked"] is True

    d = by_id["sess-d-ambient-access-blocked"]
    assert d["verdict"] == "blocked_ambient_access"
    assert d["claim_blocked"] is True

    e = by_id["sess-e-checkpoint-mismatch-blocked"]
    assert e["verdict"] == "blocked_checkpoint_mismatch"
    assert "checkpoint_policy_hash_mismatch" in e["reasons"]

    f = by_id["sess-f-unknown-empty-trace"]
    assert f["verdict"] == "unknown"
    assert f["partial"] is True
    assert f["claim_blocked"] is True
    assert "empty_events_trace" in f["reasons"]


def test_wrapper_manifest_strictness() -> None:
    base = cms.make_capability_meter_manifest()

    bad_top = copy.deepcopy(base)
    bad_top["allow_ambient"] = True
    with pytest.raises(cm.CapabilityMeterFailure, match="unknown_key"):
        evaluate_capability_meter_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["skip_suspend"] = True
    with pytest.raises(cm.CapabilityMeterFailure, match="unknown_key"):
        evaluate_capability_meter_manifest(bad_case)

    dup_sid = copy.deepcopy(base)
    dup_sid["cases"][1]["session_id"] = dup_sid["cases"][0]["session_id"]
    with pytest.raises(cm.CapabilityMeterFailure, match="duplicate_session_id"):
        evaluate_capability_meter_manifest(dup_sid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_monty_interpreter_runtime"
    with pytest.raises(cm.CapabilityMeterFailure, match="unsupported_surface"):
        evaluate_capability_meter_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 789
    with pytest.raises(cm.CapabilityMeterFailure, match="type_error"):
        evaluate_capability_meter_manifest(bad_type)

    for bad_nf in (float("nan"), float("inf"), float("-inf")):
        nf_case = copy.deepcopy(base)
        nf_case["cases"][0]["events"][0]["resume_payload"] = {"v": bad_nf}
        with pytest.raises(cm.CapabilityMeterFailure):
            evaluate_capability_meter_manifest(nf_case)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "capability-meter", str(FIXTURE_PATH), "--as-of", cms.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-CapabilityMeter-1"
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

    run_dir = tmp_path / "capability_meter_run"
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
    assert "conn:runtime-governor-capability-meter-manifest-json" in receipt["connections_used"]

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
        "completed_metered",
        "halted_fuel_exhausted",
        "blocked_undeclared_call",
        "blocked_ambient_access",
        "blocked_checkpoint_mismatch",
        "unknown",
    ):
        assert any(t["predicate"] == "capmeter_verdict" and t["object"] == v for t in triples)
    assert any(t["predicate"] == "capmeter_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert all(t["object"] == "false" for t in triples if t["predicate"].endswith("absence_claimable"))


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-capability-meter-manifest-json" for c in conns["connections"])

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
        "capability-meter",
        "steering_inbox",
        "step_budget",
        "confinement",
        "capability_meter_kg_chain.json",
        "live_monty_interpreter_runtime",
        "live_os_syscall_sandbox",
        "live_mcp_tool_interceptor",
    ):
        assert marker in c1
