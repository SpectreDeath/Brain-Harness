"""Integration tests for t3os #7 known-catch doctor and redacted diagnostic bundle across wired surfaces, CLI, KG recipe, and fixture."""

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

from _compose import known_catch_doctor as kcd  # noqa: E402
from _compose import known_catch_doctor_synth as kcds  # noqa: E402
from gov_core.known_catch_doctor import (  # noqa: E402
    evaluate_known_catch_doctor_manifest,
    run_known_catch_doctor_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "known_catch_doctor_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "known_catch_doctor_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_8_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == kcds.make_known_catch_doctor_manifest()

    report = run_known_catch_doctor_manifest(FIXTURE_PATH, as_of_utc=kcds.AS_OF_UTC)
    assert report["case_id"] == "Case-KnownCatchDoctor-1"
    assert report["case_count"] == 8
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["steering_inbox", "policy_compile", "confinement"]
    assert report["de_scoped_surfaces"] == [
        "live_system_doctor_probe",
        "live_feedback_uploader",
        "live_hardware_test_runner",
        "live_log_collector",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["run_id"]: c for c in report["cases"]}
    a = by_id["run-a-healthy-verified"]
    assert a["verdict"] == "doctor_healthy_verified"
    assert a["claim_blocked"] is False
    assert a["doctor_read_only_verified"] is True
    assert a["bundle_redaction_verified"] is True
    assert a["share_allowed"] is True
    assert a["local_copy_retained"] is True
    assert a["confinement_projection"]["export_verification"] == "source_rederived"
    assert "no_real_hardware_tested:catch-a-1" in a["caveats"]

    b = by_id["run-b-warn-normal-noted"]
    assert b["verdict"] == "doctor_warn_normal_noted"
    assert b["claim_blocked"] is False
    assert b["denominator"]["declared_warn_normal_count"] == 1
    assert "declared_warn_normal:chk-b-warn" in b["caveats"]

    c = by_id["run-c-unknown-unmatched-symptom"]
    assert c["verdict"] == "unknown_incomplete"
    assert c["symptom_lookups"][0]["match_status"] == "unknown_no_known_catch"
    assert c["symptom_lookups"][0]["safe_to_ignore"] is False
    assert "unmatched_symptom_presented_safe" in c["contradictions"]

    d = by_id["run-d-unknown-advice-only-catch"]
    assert d["verdict"] == "unknown_incomplete"
    assert d["denominator"]["catch_without_check_count"] == 1
    assert "advice_only_catch_labelled_verified:catch-d-adv" in d["contradictions"]

    e = by_id["run-e-unknown-stale-and-undeclared-warn"]
    assert e["verdict"] == "unknown_incomplete"
    assert e["is_stale"] is True
    assert e["registry_stale"] is True
    assert e["status_freshness"] == "stale"
    assert "stale_catch_presented_latest:catch-e-stale" in e["contradictions"]
    assert "warn_normal_claimed_without_declaration:chk-e-warn" in e["contradictions"]

    f = by_id["run-f-blocked-mutating-doctor-check"]
    assert f["verdict"] == "blocked_doctor_failure"
    assert "mutating_doctor_check_refused" in f["refusals"]
    assert "read_only_label_contradicts_mutating_operation:chk-f-mut" in f["contradictions"]

    g = by_id["run-g-blocked-unmasked-bundle"]
    assert g["verdict"] == "blocked_doctor_failure"
    assert "unmasked_bundle_export_refused" in g["refusals"]
    assert g["share_allowed"] is False

    h = by_id["run-h-blocked-edited-and-dropped-fail"]
    assert h["verdict"] == "blocked_doctor_failure"
    assert "doctor_check_failed" in h["refusals"]
    assert "bundle_dropped_check_from_denominator" in h["refusals"]
    assert "bundle_edited_after_consent" in h["refusals"]
    assert h["denominator"]["fail_check_count"] == 1
    assert h["denominator"]["bundle_fail_check_count"] == 0


def test_wrapper_manifest_strictness() -> None:
    base = kcds.make_known_catch_doctor_manifest()
    bad_top = copy.deepcopy(base)
    bad_top["allow_unmasked_bundle_export"] = True
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="unknown_key"):
        evaluate_known_catch_doctor_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["skip_consent_seal"] = True
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="unknown_key"):
        evaluate_known_catch_doctor_manifest(bad_case)

    dup_rid = copy.deepcopy(base)
    dup_rid["cases"][1]["run_id"] = dup_rid["cases"][0]["run_id"]
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="duplicate_run_id"):
        evaluate_known_catch_doctor_manifest(dup_rid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_system_doctor_probe"
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="unsupported_surface"):
        evaluate_known_catch_doctor_manifest(bad_surf)

    bad_share = copy.deepcopy(base)
    bad_share["cases"][0]["share_requested"] = "true"
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="type_error"):
        evaluate_known_catch_doctor_manifest(bad_share)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 999
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="type_error"):
        evaluate_known_catch_doctor_manifest(bad_type)

    empty_cases = copy.deepcopy(base)
    empty_cases["cases"] = []
    with pytest.raises(kcd.KnownCatchDoctorFailure, match="invalid_cases"):
        evaluate_known_catch_doctor_manifest(empty_cases)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "known-catch-doctor", str(FIXTURE_PATH), "--as-of", kcds.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-KnownCatchDoctor-1"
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

    run_dir = tmp_path / "known_catch_doctor_run"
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
    assert "conn:runtime-governor-known-catch-doctor-manifest-json" in receipt["connections_used"]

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
        "doctor_healthy_verified",
        "doctor_warn_normal_noted",
        "unknown_incomplete",
        "blocked_doctor_failure",
    ):
        assert any(t["predicate"] == "kcd_verdict" and t["object"] == v for t in triples)
    assert any(t["predicate"] == "kcd_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert any(t["predicate"] == "kcd_refusal" and t["object"] == "mutating_doctor_check_refused" for t in triples)
    assert any(t["predicate"] == "kcd_refusal" and t["object"] == "unmasked_bundle_export_refused" for t in triples)
    assert any(t["predicate"] == "kcd_refusal" and t["object"] == "bundle_edited_after_consent" for t in triples)
    assert any(t["predicate"] == "kcd_match_status" and t["object"] == "unknown_no_known_catch" for t in triples)
    assert all(t["object"] == "false" for t in triples if t["predicate"].endswith("absence_claimable"))
    assert all(t["object"] == "false" for t in triples if t["predicate"] == "kcd_safe_to_ignore")


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-known-catch-doctor-manifest-json" for c in conns["connections"])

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
        "known_catch_doctor",
        "steering_inbox",
        "policy_compile",
        "confinement",
        "known_catch_doctor_kg_chain.json",
        "live_system_doctor_probe",
        "live_feedback_uploader",
        "live_hardware_test_runner",
        "live_log_collector",
    ):
        assert marker in c1
