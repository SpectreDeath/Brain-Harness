"""Integration tests for t3os #1 plan-bound consent across wired surfaces, CLI, KG recipe, and fixture."""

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

from _compose import plan_bound_consent as pbc  # noqa: E402
from _compose import plan_bound_consent_synth as pbcs  # noqa: E402
from gov_core.plan_bound_consent import (  # noqa: E402
    evaluate_plan_bound_consent_manifest,
    run_plan_bound_consent_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "plan_bound_consent_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "plan_bound_consent_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_8_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == pbcs.make_plan_bound_consent_manifest()

    report = run_plan_bound_consent_manifest(FIXTURE_PATH, as_of_utc=pbcs.AS_OF_UTC)
    assert report["case_id"] == "Case-PlanBoundConsent-1"
    assert report["case_count"] == 8
    assert report["plan_parsed_never_executed"] is True
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["approval_store", "preflight_plan", "policy_compile"]
    assert report["de_scoped_surfaces"] == [
        "live_disk_partitioner",
        "live_credential_keychain",
        "live_cloud_iam_mutator",
        "live_os_installer",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["run_id"]: c for c in report["cases"]}

    assert by_id["run-a-approved-bound"]["verdict"] == "approved_bound"
    assert by_id["run-a-approved-bound"]["proceed_allowed"] is True
    assert by_id["run-a-approved-bound"]["approval_store_projection"]["export_verification"] == "source_rederived"
    assert by_id["run-a-approved-bound"]["approval_store_projection"]["blanket_irreversible_allowed"] is False

    assert by_id["run-b-no-consent-needed-reversible"]["verdict"] == "no_consent_needed"
    assert by_id["run-b-no-consent-needed-reversible"]["consent_required"] is False
    assert by_id["run-b-no-consent-needed-reversible"]["policy_compile_projection"]["unknown_action_is_reversible"] is False

    c_swap = by_id["run-c-blocked-target-swapped"]
    assert c_swap["verdict"] == "blocked_refused"
    assert "target_identity_mismatch" in c_swap["refusals"]
    assert "plan_digest_mismatch" in c_swap["refusals"]
    assert c_swap["label_contradicts_shape"] is True
    assert c_swap["preflight_plan_projection"]["pre_execution_refused"] is True

    d_unk = by_id["run-d-unknown-missing-plan"]
    assert d_unk["verdict"] == "unknown_incomplete"
    assert d_unk["proceed_allowed"] is False

    assert "usb_target_refused" in by_id["run-e-blocked-usb-target"]["refusals"]
    assert "blanket_standing_consent_refused" in by_id["run-f-blocked-blanket-consent"]["refusals"]
    assert "consent_expired" in by_id["run-g-blocked-expired-consent"]["refusals"]
    assert "subset_presented_as_fleet_whole" in by_id["run-h-blocked-subset-as-whole"]["contradictions"]


def test_wrapper_manifest_strictness() -> None:
    base = pbcs.make_plan_bound_consent_manifest()

    bad_top = copy.deepcopy(base)
    bad_top["allow_blanket_irreversible"] = True
    with pytest.raises(pbc.PlanBoundConsentFailure, match="unknown_key"):
        evaluate_plan_bound_consent_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["skip_consent_seal"] = True
    with pytest.raises(pbc.PlanBoundConsentFailure, match="unknown_key"):
        evaluate_plan_bound_consent_manifest(bad_case)

    dup_rid = copy.deepcopy(base)
    dup_rid["cases"][1]["run_id"] = dup_rid["cases"][0]["run_id"]
    with pytest.raises(pbc.PlanBoundConsentFailure, match="duplicate_run_id"):
        evaluate_plan_bound_consent_manifest(dup_rid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_disk_partitioner"
    with pytest.raises(pbc.PlanBoundConsentFailure, match="unsupported_surface"):
        evaluate_plan_bound_consent_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 999
    with pytest.raises(pbc.PlanBoundConsentFailure, match="type_error"):
        evaluate_plan_bound_consent_manifest(bad_type)

    empty_cases = copy.deepcopy(base)
    empty_cases["cases"] = []
    with pytest.raises(pbc.PlanBoundConsentFailure, match="invalid_cases"):
        evaluate_plan_bound_consent_manifest(empty_cases)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "plan-bound-consent", str(FIXTURE_PATH), "--as-of", pbcs.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-PlanBoundConsent-1"
    assert cli_out["plan_parsed_never_executed"] is True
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

    run_dir = tmp_path / "plan_bound_consent_run"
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
    assert "conn:runtime-governor-plan-bound-consent-manifest-json" in receipt["connections_used"]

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
    for v in ("approved_bound", "no_consent_needed", "blocked_refused", "unknown_incomplete"):
        assert any(t["predicate"] == "pbc_verdict" and t["object"] == v for t in triples)
    assert any(t["predicate"] == "pbc_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert any(t["predicate"] == "pbc_refusal" and t["object"] == "target_identity_mismatch" for t in triples)
    assert any(t["predicate"] == "pbc_refusal" and t["object"] == "usb_target_refused" for t in triples)
    assert any(t["predicate"] == "pbc_refusal" and t["object"] == "blanket_standing_consent_refused" for t in triples)
    assert all(t["object"] == "false" for t in triples if t["predicate"].endswith("absence_claimable"))


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-plan-bound-consent-manifest-json" for c in conns["connections"])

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
        "plan_bound_consent",
        "approval_store",
        "preflight_plan",
        "policy_compile",
        "plan_bound_consent_kg_chain.json",
        "live_disk_partitioner",
        "live_credential_keychain",
        "live_cloud_iam_mutator",
        "live_os_installer",
    ):
        assert marker in c1
