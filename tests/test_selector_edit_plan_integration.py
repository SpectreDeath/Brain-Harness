"""Integration tests for Dasel #3 selector-bound edit plan across portal_hub, model_gateway, policy_compile, CLI, KG recipe, CARD parity, and derived counts."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_PORTAL_TOOLS = _REPO_ROOT / "harness-portal-hub" / "_tools"
for _p in (_REPO_ROOT, _PORTAL_TOOLS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from _compose import record_binding_guard as rbg  # noqa: E402
from _compose import selector_edit_plan as sep  # noqa: E402
from _compose.selector_edit_plan_synth import make_selector_edit_plan_manifest  # noqa: E402
from portal_core.selector_edit_plan import (  # noqa: E402
    evaluate_sep_manifest,
    run_sep_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "selector_edit_plan_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "selector_edit_plan_kg_chain.json"
CARD_LOCAL = _REPO_ROOT / "harness-portal-hub" / "CARD.md"
CARD_MIRROR = _REPO_ROOT / "cards" / "harness-portal-hub.md"
CLI_SCRIPT = (
    _REPO_ROOT
    / "harness-portal-hub"
    / ".agents"
    / "skills"
    / "agora-mcp-workbench-architect"
    / "scripts"
    / "portal_cli.py"
)


def test_fixture_matches_synth_and_all_verdicts_honest() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    synth = make_selector_edit_plan_manifest()
    assert on_disk == synth

    evaluated = evaluate_sep_manifest(on_disk)
    assert evaluated["case_count"] == 6
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["source_mutated"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in sep.DE_SCOPED_SURFACES}
    assert evaluated["de_scoped_formats"] == ["hcl", "kdl", "yaml"]

    by_id = {c["plan_id"]: c for c in evaluated["cases"]}
    assert by_id["sep-a-complete"]["verdict"] == "edit_plan_complete_verified"
    assert by_id["sep-a-complete"]["complete"] is True
    assert by_id["sep-a-complete"]["consent_bound"] is True
    assert by_id["sep-b-partial-multiedit"]["verdict"] == "partial_edit_plan"
    assert by_id["sep-b-partial-multiedit"]["denominator"]["applied_count"] == 1
    assert by_id["sep-b-partial-multiedit"]["denominator"]["unapplied_count"] == 1
    assert by_id["sep-c-noop-delete-missing"]["verdict"] == "no_op_edit_plan"
    assert by_id["sep-d-unknown-yaml"]["verdict"] == "unknown_unsupported_format"
    assert by_id["sep-e-unknown-stale-plan"]["verdict"] == "unknown_stale_plan"
    assert by_id["sep-f-blocked-conflict"]["verdict"] == "blocked_edit_plan_violation"

    actual_vcounts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_vcounts[c["verdict"]] = actual_vcounts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_vcounts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["verification_mode"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("sep:sep-a-complete", "sep_verdict", "edit_plan_complete_verified") in triples
    assert ("sep:sep-a-complete", "sep_consent_bound", "true") in triples
    assert ("sep:sep-a-complete", "sep_absence_claimable", "false") in triples
    assert ("sep:sep-f-blocked-conflict", "sep_conflicting_edit_count", "2") in triples


def test_wired_surfaces_descoped_surface_and_universal_guard() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_sep_manifest(on_disk)
    by_id = {c["plan_id"]: c for c in evaluated["cases"]}

    assert by_id["sep-a-complete"]["surfaces"]["portal_hub"]["edit_plan_complete_verified"] is True
    assert by_id["sep-a-complete"]["surfaces"]["model_gateway"]["allow_edit_plan_apply"] is True
    assert by_id["sep-a-complete"]["surfaces"]["policy_compile"]["compile_edit_plan_clean"] is True
    assert by_id["sep-d-unknown-yaml"]["surfaces"]["model_gateway"]["allow_edit_plan_apply"] is False
    assert by_id["sep-f-blocked-conflict"]["surfaces"]["policy_compile"]["compile_edit_plan_clean"] is False

    bad_surf = copy.deepcopy(on_disk)
    bad_surf["cases"][0]["surface"] = "dasel_go_binary"
    with pytest.raises(sep.SelectorEditPlanFailure, match="unsupported surface"):
        evaluate_sep_manifest(bad_surf)

    bad_key = copy.deepcopy(on_disk)
    bad_key["allow_write_without_consent"] = True
    with pytest.raises(sep.SelectorEditPlanFailure, match="Unknown key"):
        evaluate_sep_manifest(bad_key)

    assert "selector_edit_plan" in rbg.SURFACE_BINDING_CONTRACTS


def test_cli_summary_complete_recipe_and_card_parity() -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "selector-edit-plan", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-SelectorEditPlan-1"
    assert out["case_count"] == 6
    assert out["absence_claimable"] is False
    assert out["source_mutated"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_sep_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    # CARD both copies identical and mention Dasel #3 + de-scoped surfaces/formats.
    local_text = CARD_LOCAL.read_text(encoding="utf-8")
    mirror_text = CARD_MIRROR.read_text(encoding="utf-8")
    assert local_text == mirror_text
    assert "selector-edit-plan" in local_text
    assert "live_file_edit_runtime" in local_text
    assert "yaml_hcl_kdl_parsers" in local_text

    # Recipe metadata matches verified receipt format.
    recipe = json.loads(RECIPE.read_text(encoding="utf-8"))
    assert recipe["recipe_id"] == "selector_edit_plan_kg_chain"
    assert recipe["meta"]["last_receipt_id"].startswith("compb:")

    # Fixture SHA-256 matches connections.json binding (LF).
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-sep-manifest-json")
    assert entry["expected_sha256"] == hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
