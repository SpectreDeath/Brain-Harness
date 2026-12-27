"""Integration tests for t3os #3 three-way update reconciliation across wired surfaces, CLI, KG recipe, and fixture."""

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

from _compose import three_way_update as twu  # noqa: E402
from _compose import three_way_update_synth as twus  # noqa: E402
from gov_core.three_way_update import (  # noqa: E402
    evaluate_three_way_update_manifest,
    run_three_way_update_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "three_way_update_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "three_way_update_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_8_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == twus.make_three_way_update_manifest()

    report = run_three_way_update_manifest(FIXTURE_PATH, as_of_utc=twus.AS_OF_UTC)
    assert report["case_id"] == "Case-ThreeWayUpdate-1"
    assert report["case_count"] == 8
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["task_workspace", "sync_sequence", "policy_compile"]
    assert report["de_scoped_surfaces"] == [
        "live_filesystem_updater",
        "live_service_manager_ctl",
        "live_package_manager_bridge",
        "live_session_restarter",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["run_id"]: c for c in report["cases"]}
    a = by_id["run-a-complete-reconciled"]
    assert a["verdict"] == "complete_reconciled"
    assert a["task_workspace_projection"]["export_verification"] == "source_rederived"
    assert a["task_workspace_projection"]["local_change_wins"] is True
    assert a["task_workspace_projection"]["overwrite_allowed"] is False

    b = by_id["run-b-partial-local-edit-and-deleted"]
    assert b["verdict"] == "partial_preserved_pending"
    assert b["denominator"]["keep_local_and_merge_count"] == 2
    assert b["denominator"]["keep_deleted_count"] == 1
    assert "favourable_label_clean_contradicts_partial_preserved_pending" in b["contradictions"]

    c = by_id["run-c-partial-disabled-service-stays-off"]
    assert c["verdict"] == "partial_preserved_pending"
    assert c["item_audits"][0]["disabled_service_stays_off"] is True

    d = by_id["run-d-partial-interrupted-resume-pending-restart"]
    assert d["verdict"] == "partial_preserved_pending"
    assert d["interrupted_resume_detected"] is True
    assert d["pending_restart_required"] is True
    assert d["restart_performed_in_session"] is False
    assert d["sync_sequence_projection"]["order_trusted_over_timestamps"] is True

    assert by_id["run-e-unknown-missing-items"]["verdict"] == "unknown_incomplete"
    f = by_id["run-f-partial-unknown-digest-ask"]
    assert f["verdict"] == "partial_preserved_pending"
    assert f["policy_compile_projection"]["unknown_digest_is_clean"] is False
    assert f["item_audits"][0]["decision"] == "ask"

    g = by_id["run-g-blocked-declined-version"]
    assert g["verdict"] == "blocked_conflict"
    assert g["declined_version_blocked"] is True

    h = by_id["run-h-blocked-backup-missing-and-doctor-worsened"]
    assert h["verdict"] == "blocked_conflict"
    assert "backup_manifest_incomplete" in h["refusals"]
    assert "doctor_check_worsened" in h["refusals"]
    assert h["worsened_checks"] == ["chk-1"]


def test_wrapper_manifest_strictness() -> None:
    base = twus.make_three_way_update_manifest()
    bad_top = copy.deepcopy(base)
    bad_top["allow_overwrite_local_change"] = True
    with pytest.raises(twu.ThreeWayUpdateFailure, match="unknown_key"):
        evaluate_three_way_update_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["skip_item_seal"] = True
    with pytest.raises(twu.ThreeWayUpdateFailure, match="unknown_key"):
        evaluate_three_way_update_manifest(bad_case)

    dup_rid = copy.deepcopy(base)
    dup_rid["cases"][1]["run_id"] = dup_rid["cases"][0]["run_id"]
    with pytest.raises(twu.ThreeWayUpdateFailure, match="duplicate_run_id"):
        evaluate_three_way_update_manifest(dup_rid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_filesystem_updater"
    with pytest.raises(twu.ThreeWayUpdateFailure, match="unsupported_surface"):
        evaluate_three_way_update_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 999
    with pytest.raises(twu.ThreeWayUpdateFailure, match="type_error"):
        evaluate_three_way_update_manifest(bad_type)

    empty_cases = copy.deepcopy(base)
    empty_cases["cases"] = []
    with pytest.raises(twu.ThreeWayUpdateFailure, match="invalid_cases"):
        evaluate_three_way_update_manifest(empty_cases)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "three-way-update", str(FIXTURE_PATH), "--as-of", twus.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-ThreeWayUpdate-1"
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

    run_dir = tmp_path / "three_way_update_run"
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
    assert "conn:runtime-governor-three-way-update-manifest-json" in receipt["connections_used"]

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
        "complete_reconciled",
        "partial_preserved_pending",
        "unknown_incomplete",
        "blocked_conflict",
    ):
        assert any(t["predicate"] == "twu_verdict" and t["object"] == v for t in triples)
    assert any(t["predicate"] == "twu_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert any(t["predicate"] == "twu_restart_performed_in_session" and t["object"] == "false" for t in triples)
    assert all(t["object"] == "false" for t in triples if t["predicate"].endswith("absence_claimable"))


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-three-way-update-manifest-json" for c in conns["connections"])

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
        "three_way_update",
        "task_workspace",
        "sync_sequence",
        "policy_compile",
        "three_way_update_kg_chain.json",
        "live_filesystem_updater",
        "live_service_manager_ctl",
        "live_package_manager_bridge",
        "live_session_restarter",
    ):
        assert marker in c1
