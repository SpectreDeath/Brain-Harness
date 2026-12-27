"""Integration tests for t3os #5 unattended readiness and crash-loop recovery across wired surfaces, CLI, KG recipe, and fixture."""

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

from _compose import unattended_recovery as ur  # noqa: E402
from _compose import unattended_recovery_synth as urs  # noqa: E402
from gov_core.unattended_recovery import (  # noqa: E402
    evaluate_unattended_recovery_manifest,
    run_unattended_recovery_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "unattended_recovery_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "unattended_recovery_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_8_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == urs.make_unattended_recovery_manifest()

    report = run_unattended_recovery_manifest(FIXTURE_PATH, as_of_utc=urs.AS_OF_UTC)
    assert report["case_id"] == "Case-UnattendedRecovery-1"
    assert report["case_count"] == 8
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["step_budget", "steering_inbox", "policy_compile"]
    assert report["de_scoped_surfaces"] == [
        "live_systemd_sleep_inhibitor",
        "live_os_auto_restart_daemon",
        "live_ssh_credential_dispatcher",
        "live_background_pty_watcher",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["run_id"]: c for c in report["cases"]}
    a = by_id["run-a-ready-verified"]
    assert a["verdict"] == "ready_verified"
    assert a["ready"] is True
    assert a["status_severity"] == "working"
    assert a["status_code"] == "READY_VERIFIED"
    assert a["step_budget_projection"]["export_verification"] == "source_rederived"
    assert a["steering_inbox_projection"]["needs_human"] is False

    b = by_id["run-b-stopped-declared-breaker"]
    assert b["verdict"] == "stopped_declared_breaker"
    assert b["breaker_state"] == "stopped_declared"
    assert b["breaker_tripped"] is True
    assert b["status_severity"] == "needs_human"
    assert b["status_code"] == "NEEDS_HUMAN_CRASH_LOOP_STOPPED"
    assert b["human_action"]

    c = by_id["run-c-unknown-incomplete-tools"]
    assert c["verdict"] == "unknown_incomplete"
    assert c["incomplete_tools_state"] is True
    assert c["status_code"] == "INCOMPLETE_TOOLS_INSTALL"
    assert "incomplete_tools_presented_complete" in c["contradictions"]

    d = by_id["run-d-unknown-wait-timeout"]
    assert d["verdict"] == "unknown_incomplete"
    assert d["wait_outcome"] == "unknown"
    assert d["status_code"] == "NEEDS_HUMAN_WAIT_TIMEOUT"

    e = by_id["run-e-unknown-stale-status"]
    assert e["verdict"] == "unknown_incomplete"
    assert e["is_stale"] is True
    assert e["status_freshness"] == "stale"
    assert "stale_record_presented_current" in e["contradictions"]

    f = by_id["run-f-unknown-identity-and-network"]
    assert f["verdict"] == "unknown_incomplete"
    assert f["credentials_delivery_allowed"] is False

    g = by_id["run-g-blocked-identity-mismatch-delivered"]
    assert g["verdict"] == "blocked_recovery_violation"
    assert "credentials_delivered_before_identity_check" in g["refusals"]
    assert "credentials_delivered_on_unverified_identity" in g["refusals"]

    h = by_id["run-h-blocked-unbounded-repeat-and-ignored-failure"]
    assert h["verdict"] == "blocked_recovery_violation"
    assert "crash_loop_unbounded_restart_refused" in h["refusals"]
    assert "resume_repeated_completed_destructive_step" in h["refusals"]
    assert "waiter_ignored_failure_text" in h["refusals"]


def test_wrapper_manifest_strictness() -> None:
    base = urs.make_unattended_recovery_manifest()
    bad_top = copy.deepcopy(base)
    bad_top["allow_infinite_restart"] = True
    with pytest.raises(ur.UnattendedRecoveryFailure, match="unknown_key"):
        evaluate_unattended_recovery_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["skip_identity_seal"] = True
    with pytest.raises(ur.UnattendedRecoveryFailure, match="unknown_key"):
        evaluate_unattended_recovery_manifest(bad_case)

    dup_rid = copy.deepcopy(base)
    dup_rid["cases"][1]["run_id"] = dup_rid["cases"][0]["run_id"]
    with pytest.raises(ur.UnattendedRecoveryFailure, match="duplicate_run_id"):
        evaluate_unattended_recovery_manifest(dup_rid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_systemd_sleep_inhibitor"
    with pytest.raises(ur.UnattendedRecoveryFailure, match="unsupported_surface"):
        evaluate_unattended_recovery_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 999
    with pytest.raises(ur.UnattendedRecoveryFailure, match="type_error"):
        evaluate_unattended_recovery_manifest(bad_type)

    empty_cases = copy.deepcopy(base)
    empty_cases["cases"] = []
    with pytest.raises(ur.UnattendedRecoveryFailure, match="invalid_cases"):
        evaluate_unattended_recovery_manifest(empty_cases)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "unattended-recovery", str(FIXTURE_PATH), "--as-of", urs.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-UnattendedRecovery-1"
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

    run_dir = tmp_path / "unattended_recovery_run"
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
    assert "conn:runtime-governor-unattended-recovery-manifest-json" in receipt["connections_used"]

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
        "ready_verified",
        "stopped_declared_breaker",
        "unknown_incomplete",
        "blocked_recovery_violation",
    ):
        assert any(t["predicate"] == "ur_verdict" and t["object"] == v for t in triples)
    assert any(t["predicate"] == "ur_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert any(t["predicate"] == "ur_status_code" and t["object"] == "INCOMPLETE_TOOLS_INSTALL" for t in triples)
    assert any(t["predicate"] == "ur_breaker_state" and t["object"] == "stopped_declared" for t in triples)
    assert all(t["object"] == "false" for t in triples if t["predicate"].endswith("absence_claimable"))


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-unattended-recovery-manifest-json" for c in conns["connections"])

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
        "unattended_recovery",
        "step_budget",
        "steering_inbox",
        "policy_compile",
        "unattended_recovery_kg_chain.json",
        "live_systemd_sleep_inhibitor",
        "live_os_auto_restart_daemon",
        "live_ssh_credential_dispatcher",
        "live_background_pty_watcher",
    ):
        assert marker in c1
