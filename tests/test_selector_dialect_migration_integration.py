"""Integration tests for Dasel #8 selector dialect / version migration honesty."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_PORTAL_TOOLS = _REPO_ROOT / "harness-portal-hub" / "_tools"
_PORTAL_CLI = (
    _REPO_ROOT
    / "harness-portal-hub"
    / ".agents"
    / "skills"
    / "agora-mcp-workbench-architect"
    / "scripts"
    / "portal_cli.py"
)
_FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "selector_dialect_migration_manifest.json"
_RECIPE = _REPO_ROOT / "recipes" / "selector_dialect_migration_kg_chain.json"

if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
if str(_PORTAL_TOOLS) not in sys.path:
    sys.path.insert(0, str(_PORTAL_TOOLS))

from _compose import counts_parity as cp  # noqa: E402
from _compose import selector_dialect_migration as sdm  # noqa: E402
from portal_core.selector_dialect_migration import (  # noqa: E402
    evaluate_sdm_manifest,
    run_sdm_manifest,
)


def test_fixture_verdicts_surfaces_and_kg_export() -> None:
    rep = run_sdm_manifest(_FIXTURE, detail="complete")
    assert rep["schema"] == "portal_core.sdm_pipeline_report/1"
    assert rep["case_count"] == 7
    assert rep["absence_claimable"] is False
    assert rep["offline_records_only"] is True
    assert rep["live_migration_executed"] is False
    assert rep["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert rep["de_scoped_surfaces"] == [
        "dasel_go_binary",
        "yaml_hcl_kdl_parsers",
        "live_selector_migration_runtime",
    ]
    for s in rep["de_scoped_surfaces"]:
        assert rep["unwired_surfaces_status"][s] == "unknown"

    by_id = {c["migration_run_id"]: c for c in rep["cases"]}
    assert by_id["sdm-a-complete"]["verdict"] == "complete_migration_verified"
    assert by_id["sdm-b-complete-single-dialect"]["verdict"] == "complete_migration_verified"
    assert by_id["sdm-c-partial-slice-trap"]["verdict"] == "partial_selector_migration"
    assert by_id["sdm-d-partial-missing-null"]["verdict"] == "partial_selector_migration"
    assert by_id["sdm-e-unknown-unversioned"]["verdict"] == "unknown_incomplete"
    assert by_id["sdm-f-unknown-inferred"]["verdict"] == "unknown_incomplete"
    assert by_id["sdm-g-blocked-untranslatable"]["verdict"] == "blocked_selector_migration_violation"

    # Wired surface checks
    assert by_id["sdm-a-complete"]["surfaces"]["policy_compile"]["policy_gate_pass"] is True
    assert by_id["sdm-c-partial-slice-trap"]["surfaces"]["policy_compile"]["policy_gate_pass"] is False
    assert by_id["sdm-g-blocked-untranslatable"]["surfaces"]["policy_compile"]["policy_gate_pass"] is False
    for c in rep["cases"]:
        for s_out in c["surfaces"].values():
            assert s_out["source_binding_verified"] is True
            assert s_out["absence_claimable"] is False

    # KG triples verbatim and absence_claimable=false
    kg = rep["kg_triples"]
    assert kg["port"] == "kg_triples/1"
    assert kg["source_binding_verified"] is True
    assert kg["absence_claimable"] is False
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["triple_count"] > 0


def test_cli_summary_and_manifest_unknown_key_refusal() -> None:
    proc = subprocess.run(
        [sys.executable, str(_PORTAL_CLI), "selector-dialect-migration", str(_FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert out["case_count"] == 7
    assert out["absence_claimable"] is False
    assert "kg_triples" not in out

    manifest = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    bad = copy.deepcopy(manifest)
    bad["trust_supplied"] = True
    with pytest.raises(sdm.SelectorDialectMigrationFailure):
        evaluate_sdm_manifest(bad)


def test_cards_sync_descoped_limitations_recipe_and_counts_parity() -> None:
    c1 = (_REPO_ROOT / "harness-portal-hub" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-portal-hub.md").read_text(encoding="utf-8")
    assert c1 == c2, "CARD.md copies must be identical"
    for tok in (
        "selector_dialect_migration",
        "dasel_go_binary",
        "yaml_hcl_kdl_parsers",
        "live_selector_migration_runtime",
        "absence_claimable: false",
    ):
        assert tok in c1, tok

    recipe = json.loads(_RECIPE.read_text(encoding="utf-8"))
    assert recipe["effects_strict"] is True
    assert recipe["meta"]["last_receipt_id"].startswith("compb:")

    issues = cp.check_all_count_surfaces(_REPO_ROOT)
    assert not issues, issues
