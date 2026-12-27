"""Integration tests for t3os #4 private session surface isolation across wired surfaces, CLI, KG recipe, and fixture."""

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

from _compose import session_surface_isolation as ssi  # noqa: E402
from _compose import session_surface_isolation_synth as ssis  # noqa: E402
from gov_core.session_surface_isolation import (  # noqa: E402
    evaluate_session_surface_isolation_manifest,
    run_session_surface_isolation_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "session_surface_isolation_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "session_surface_isolation_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_8_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == ssis.make_session_surface_isolation_manifest()

    report = run_session_surface_isolation_manifest(FIXTURE_PATH, as_of_utc=ssis.AS_OF_UTC)
    assert report["case_id"] == "Case-SessionSurfaceIsolation-1"
    assert report["case_count"] == 8
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["confinement", "steering_inbox", "policy_compile"]
    assert report["de_scoped_surfaces"] == [
        "live_vnc_server",
        "live_x11_display_manager",
        "live_browser_profile_launcher",
        "live_input_event_injector",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["run_id"]: c for c in report["cases"]}
    a = by_id["run-a-isolated-verified"]
    assert a["verdict"] == "isolated_verified"
    assert a["confinement_projection"]["export_verification"] == "source_rederived"
    assert a["confinement_projection"]["shared_surface_allowed"] is False

    b = by_id["run-b-partial-reclaim-and-queued"]
    assert b["verdict"] == "partial_pending_reclaim"
    assert b["denominator"]["ended_reclaimable_count"] == 1
    assert b["denominator"]["queued_count"] == 1
    assert "favourable_label_isolated_contradicts_partial_pending_reclaim" in b["contradictions"]

    c = by_id["run-c-partial-expired-control-reverted"]
    assert c["verdict"] == "partial_pending_reclaim"
    assert c["steering_inbox_projection"]["expired_control_reverted_count"] == 1
    assert c["allocation_audits"][0]["effective_grant_mode"] == "view_only"

    d = by_id["run-d-isolated-proven-empty-ledger"]
    assert d["verdict"] == "isolated_verified"
    assert d["ledger_proof_valid"] is True
    assert d["absence_claimable"] is False

    assert by_id["run-e-unknown-empty-no-ledger"]["verdict"] == "unknown_incomplete"
    assert by_id["run-f-unknown-profile-digest-mismatch"]["verdict"] == "unknown_incomplete"

    g = by_id["run-g-blocked-shared-surface-and-child-inherit"]
    assert g["verdict"] == "blocked_isolation_breach"
    assert "shared_surface_across_sessions" in g["refusals"]
    assert "child_inherited_parent_surface" in g["refusals"]
    assert "child_inherited_parent_profile" in g["refusals"]

    h = by_id["run-h-blocked-expired-logins-wrong-reclaim-headless-display"]
    assert h["verdict"] == "blocked_isolation_breach"
    assert "expired_surface_still_held" in h["refusals"]
    assert "expired_surface_holding_logins" in h["refusals"]
    assert "reclaim_wrong_session_forbidden" in h["refusals"]
    assert "view_only_grant_cannot_control" in h["refusals"]
    assert "headless_shell_inherited_display" in h["refusals"]


def test_wrapper_manifest_strictness() -> None:
    base = ssis.make_session_surface_isolation_manifest()
    bad_top = copy.deepcopy(base)
    bad_top["allow_shared_surface"] = True
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="unknown_key"):
        evaluate_session_surface_isolation_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["skip_allocation_seal"] = True
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="unknown_key"):
        evaluate_session_surface_isolation_manifest(bad_case)

    dup_rid = copy.deepcopy(base)
    dup_rid["cases"][1]["run_id"] = dup_rid["cases"][0]["run_id"]
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="duplicate_run_id"):
        evaluate_session_surface_isolation_manifest(dup_rid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_vnc_server"
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="unsupported_surface"):
        evaluate_session_surface_isolation_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 999
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="type_error"):
        evaluate_session_surface_isolation_manifest(bad_type)

    empty_cases = copy.deepcopy(base)
    empty_cases["cases"] = []
    with pytest.raises(ssi.SessionSurfaceIsolationFailure, match="invalid_cases"):
        evaluate_session_surface_isolation_manifest(empty_cases)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "session-surface-isolation", str(FIXTURE_PATH), "--as-of", ssis.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-SessionSurfaceIsolation-1"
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

    run_dir = tmp_path / "session_surface_isolation_run"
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
    assert "conn:runtime-governor-session-surface-isolation-manifest-json" in receipt["connections_used"]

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
        "isolated_verified",
        "partial_pending_reclaim",
        "unknown_incomplete",
        "blocked_isolation_breach",
    ):
        assert any(t["predicate"] == "ssi_verdict" and t["object"] == v for t in triples)
    assert any(t["predicate"] == "ssi_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert any(t["predicate"] == "ssi_headless_by_default" and t["object"] == "true" for t in triples)
    assert any(t["predicate"] == "ssi_default_grant_mode" and t["object"] == "view_only" for t in triples)
    assert all(t["object"] == "false" for t in triples if t["predicate"].endswith("absence_claimable"))


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-session-surface-isolation-manifest-json" for c in conns["connections"])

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
        "session_surface_isolation",
        "confinement",
        "steering_inbox",
        "policy_compile",
        "session_surface_isolation_kg_chain.json",
        "live_vnc_server",
        "live_x11_display_manager",
        "live_browser_profile_launcher",
        "live_input_event_injector",
    ):
        assert marker in c1
