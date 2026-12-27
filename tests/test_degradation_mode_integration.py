"""Integration tests for Strata #8 declared degradation mode across wired surfaces, CLI, KG recipe, and fixture."""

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

from _compose import degradation_mode as dm  # noqa: E402
from _compose import degradation_mode_synth as dms  # noqa: E402
from gov_core.degradation_mode import (  # noqa: E402
    evaluate_degradation_mode_manifest,
    run_degradation_mode_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "degradation_mode_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "degradation_mode_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_6_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == dms.make_degradation_mode_manifest()

    report = run_degradation_mode_manifest(FIXTURE_PATH, as_of_utc=dms.AS_OF_UTC)
    assert report["case_id"] == "Case-DegradationMode-1"
    assert report["case_count"] == 6
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["gateway_decision", "capability_scorecard", "evidence_packet"]
    assert report["de_scoped_surfaces"] == [
        "live_model_gateway_faster_mode",
        "live_kv_expert_residency_probe",
        "live_draft_acceptance_telemetry",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["run_id"]: c for c in report["cases"]}

    # Full clean
    a = by_id["run-a-full-clean"]
    assert a["verdict"] == "full_clean"
    assert a["is_degraded"] is False
    assert a["full_contract_satisfied"] is True
    assert a["promotion_eligible"] is True
    assert a["reproducibility_eligible"] is True
    assert a["gateway_decision_projection"]["allow_non_degraded_route"] is True
    assert a["capability_scorecard_projection"]["promotion_eligible"] is True
    assert a["evidence_packet_projection"]["can_satisfy_full_claim"] is True

    # Declared faster mode with variance disclosed
    b = by_id["run-b-declared-faster"]
    assert b["verdict"] == "degraded_declared"
    assert b["degradation_declared"] is True
    assert b["variance_disclosed"] is True
    assert b["reproducibility_eligible"] is False
    assert b["full_contract_satisfied"] is False
    assert b["promotion_eligible"] is False
    assert b["quality_cost"]["status"] == "interval"
    assert b["selector_claim"]["is_claim_not_attestation"] is True
    assert b["gateway_decision_projection"]["allow_non_degraded_route"] is False
    assert b["capability_scorecard_projection"]["promotion_eligible"] is False
    assert b["evidence_packet_projection"]["can_satisfy_full_claim"] is False

    # Undeclared reduction blocked
    c = by_id["run-c-undeclared-reduction"]
    assert c["verdict"] == "degraded_undeclared"
    assert c["degradation_undeclared"] is True
    assert c["claim_blocked"] is True
    assert c["label_contradicts_shape"] is True
    assert c["promotion_gate_full"]["promotion_allowed"] is False

    # Degraded with contract allowance still cannot satisfy full contract
    d = by_id["run-d-degraded-blocked-full-contract"]
    assert d["verdict"] == "degraded_declared"
    assert d["degradation_allowance_used"] is True
    assert d["full_contract_satisfied"] is False
    assert d["promotion_eligible"] is False
    assert d["evidence_packet_projection"]["can_satisfy_full_claim"] is False
    assert d["promotion_gate_full"]["promotion_allowed"] is False
    assert d["label_contradicts_shape"] is True

    # Unrecorded variance blocks reproducibility
    e = by_id["run-e-unrecorded-variance-blocked"]
    assert e["verdict"] == "reproducibility_blocked"
    assert e["unrecorded_variance_kinds"] == ["draft_acceptance"]
    assert e["reproducibility_eligible"] is False
    assert e["claim_blocked"] is True
    assert e["label_contradicts_shape"] is True

    # Post-hoc declaration blocked
    f = by_id["run-f-post-hoc-declaration-blocked"]
    assert f["verdict"] == "degraded_undeclared"
    assert f["declaration_status"] == "invalid_post_hoc"
    assert f["claim_blocked"] is True
    assert f["label_contradicts_shape"] is True


def test_wrapper_manifest_strictness() -> None:
    base = dms.make_degradation_mode_manifest()

    bad_top = copy.deepcopy(base)
    bad_top["hide_degradation"] = True
    with pytest.raises(dm.DegradationModeFailure, match="unknown_key"):
        evaluate_degradation_mode_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["allow_silent_degrade"] = True
    with pytest.raises(dm.DegradationModeFailure, match="unknown_key"):
        evaluate_degradation_mode_manifest(bad_case)

    dup_rid = copy.deepcopy(base)
    dup_rid["cases"][1]["run_id"] = dup_rid["cases"][0]["run_id"]
    with pytest.raises(dm.DegradationModeFailure, match="duplicate_run_id"):
        evaluate_degradation_mode_manifest(dup_rid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_model_gateway_faster_mode"
    with pytest.raises(dm.DegradationModeFailure, match="unsupported_surface"):
        evaluate_degradation_mode_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 456
    with pytest.raises(dm.DegradationModeFailure, match="type_error"):
        evaluate_degradation_mode_manifest(bad_type)

    for bad_nf in (float("nan"), float("inf"), float("-inf")):
        nf_case = copy.deepcopy(base)
        nf_case["cases"][1]["receipt"]["degradation_declaration"]["expected_quality_cost"]["upper"] = bad_nf
        with pytest.raises(dm.DegradationModeFailure):
            evaluate_degradation_mode_manifest(nf_case)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "degradation-mode", str(FIXTURE_PATH), "--as-of", dms.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-DegradationMode-1"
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

    run_dir = tmp_path / "degradation_mode_run"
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
    assert "conn:runtime-governor-degradation-mode-manifest-json" in receipt["connections_used"]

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
        "full_clean",
        "degraded_declared",
        "degraded_undeclared",
        "reproducibility_blocked",
    ):
        assert any(t["predicate"] == "degradation_verdict" and t["object"] == v for t in triples)
    assert any(t["predicate"] == "degradation_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert any(t["predicate"] == "degradation_variance_disclosed_kind" and t["object"] == "residency" for t in triples)
    assert any(t["predicate"] == "degradation_variance_unrecorded_kind" and t["object"] == "draft_acceptance" for t in triples)
    assert all(t["object"] == "false" for t in triples if t["predicate"].endswith("absence_claimable"))


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-degradation-mode-manifest-json" for c in conns["connections"])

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
        "degradation-mode",
        "gateway_decision",
        "capability_scorecard",
        "evidence_packet",
        "degradation_mode_kg_chain.json",
        "live_model_gateway_faster_mode",
        "live_kv_expert_residency_probe",
        "live_draft_acceptance_telemetry",
    ):
        assert marker in c1
