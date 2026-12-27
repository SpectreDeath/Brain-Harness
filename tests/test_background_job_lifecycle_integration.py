"""Integration tests for t3os #8 background job and server lifecycle ledger across wired surfaces, CLI, KG recipe, and fixture."""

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

from _compose import background_job_lifecycle as bjl  # noqa: E402
from _compose import background_job_lifecycle_synth as bjls  # noqa: E402
from gov_core.background_job_lifecycle import (  # noqa: E402
    evaluate_background_job_lifecycle_manifest,
    run_background_job_lifecycle_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "background_job_lifecycle_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "background_job_lifecycle_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_8_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == bjls.make_background_job_lifecycle_manifest()

    report = run_background_job_lifecycle_manifest(FIXTURE_PATH, as_of_utc=bjls.AS_OF_UTC)
    assert report["case_id"] == "Case-BackgroundJobLifecycle-1"
    assert report["case_count"] == 8
    assert report["live_process_control"] is False
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["step_budget", "steering_inbox", "policy_compile"]
    assert report["de_scoped_surfaces"] == [
        "live_process_manager",
        "live_systemd_user_unit_control",
        "live_port_binder",
        "live_process_killer",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["run_id"]: c for c in report["cases"]}
    a = by_id["run-a-healthy-reconciled"]
    assert a["verdict"] == "jobs_healthy_verified"
    assert a["claim_blocked"] is False
    assert a["exposure_cross_check_status"] == "checked"
    assert a["step_budget_projection"]["export_verification"] == "source_rederived"
    assert a["denominator"]["stopped_job_count"] == 1
    assert a["denominator"]["expired_job_count"] == 1
    assert a["session_reconciliations"][0]["reconciled_complete"] is True

    b = by_id["run-b-healthy-active-bounded"]
    assert b["verdict"] == "jobs_healthy_verified"
    assert b["denominator"]["running_claimed_job_count"] == 1

    c = by_id["run-c-unknown-stopped-no-event"]
    assert c["verdict"] == "unknown_incomplete"
    assert c["job_audits"][0]["derived_state"] == "unknown"
    assert "stopped_claim_without_event:job-c-1" in c["contradictions"]

    d = by_id["run-d-unknown-stale-missing-owner"]
    assert d["verdict"] == "unknown_incomplete"
    assert d["is_stale"] is True
    assert d["status_freshness"] == "stale"
    assert "stale_record_presented_latest" in d["contradictions"]

    e = by_id["run-e-blocked-orphan-past-ttl"]
    assert e["verdict"] == "blocked_job_lifecycle_violation"
    assert e["job_audits"][0]["derived_state"] == "orphaned"
    assert e["job_audits"][0]["orphan_past_ttl"] is True
    assert "orphan_job_detected" in e["refusals"]
    assert "orphan_past_ttl:job-e-orph" in e["contradictions"]

    f = by_id["run-f-blocked-no-ttl-immortal"]
    assert f["verdict"] == "blocked_job_lifecycle_violation"
    assert "no_ttl_job_refused" in f["refusals"]
    assert f["denominator"]["no_ttl_job_count"] == 1

    g = by_id["run-g-blocked-port-conflict"]
    assert g["verdict"] == "blocked_job_lifecycle_violation"
    assert "port_conflict_detected" in g["refusals"]
    assert g["denominator"]["port_conflict_count"] == 1

    h = by_id["run-h-blocked-dropped-and-expired-running"]
    assert h["verdict"] == "blocked_job_lifecycle_violation"
    assert "owner_session_dropped_job" in h["refusals"]
    assert "expired_job_still_claimed_running" in h["refusals"]
    assert h["denominator"]["dropped_session_job_count"] == 1
    assert h["denominator"]["expired_still_running_count"] == 1


def test_wrapper_manifest_strictness() -> None:
    base = bjls.make_background_job_lifecycle_manifest()
    bad_top = copy.deepcopy(base)
    bad_top["allow_no_ttl_job"] = True
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="unknown_key"):
        evaluate_background_job_lifecycle_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["skip_job_seal"] = True
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="unknown_key"):
        evaluate_background_job_lifecycle_manifest(bad_case)

    dup_rid = copy.deepcopy(base)
    dup_rid["cases"][1]["run_id"] = dup_rid["cases"][0]["run_id"]
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="duplicate_run_id"):
        evaluate_background_job_lifecycle_manifest(dup_rid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_process_manager"
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="unsupported_surface"):
        evaluate_background_job_lifecycle_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 999
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="type_error"):
        evaluate_background_job_lifecycle_manifest(bad_type)

    empty_cases = copy.deepcopy(base)
    empty_cases["cases"] = []
    with pytest.raises(bjl.BackgroundJobLifecycleFailure, match="invalid_cases"):
        evaluate_background_job_lifecycle_manifest(empty_cases)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "background-job-lifecycle", str(FIXTURE_PATH), "--as-of", bjls.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-BackgroundJobLifecycle-1"
    assert cli_out["live_process_control"] is False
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

    run_dir = tmp_path / "background_job_lifecycle_run"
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
    assert "conn:runtime-governor-background-job-lifecycle-manifest-json" in receipt["connections_used"]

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
        "jobs_healthy_verified",
        "unknown_incomplete",
        "blocked_job_lifecycle_violation",
    ):
        assert any(t["predicate"] == "bjl_verdict" and t["object"] == v for t in triples)
    assert any(t["predicate"] == "bjl_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert any(t["predicate"] == "bjl_refusal" and t["object"] == "orphan_job_detected" for t in triples)
    assert any(t["predicate"] == "bjl_refusal" and t["object"] == "no_ttl_job_refused" for t in triples)
    assert any(t["predicate"] == "bjl_refusal" and t["object"] == "port_conflict_detected" for t in triples)
    assert any(t["predicate"] == "bjl_refusal" and t["object"] == "owner_session_dropped_job" for t in triples)
    assert any(t["predicate"] == "bjl_refusal" and t["object"] == "expired_job_still_claimed_running" for t in triples)
    assert all(t["object"] == "false" for t in triples if t["predicate"].endswith("absence_claimable"))
    assert all(t["object"] == "false" for t in triples if t["predicate"] == "bjl_live_process_control")


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-background-job-lifecycle-manifest-json" for c in conns["connections"])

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
        "background_job_lifecycle",
        "step_budget",
        "steering_inbox",
        "policy_compile",
        "background_job_lifecycle_kg_chain.json",
        "live_process_manager",
        "live_systemd_user_unit_control",
        "live_port_binder",
        "live_process_killer",
    ):
        assert marker in c1
