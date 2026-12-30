"""Integration tests for Dasel #7 merge / spread conflict provenance across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and CARD parity."""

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

from _compose import merge_spread_conflict as msc  # noqa: E402
from _compose import record_binding_guard as rbg  # noqa: E402
from _compose.merge_spread_conflict_synth import make_merge_spread_conflict_manifest  # noqa: E402
from portal_core.merge_spread_conflict import (  # noqa: E402
    evaluate_msc_manifest,
    run_msc_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "merge_spread_conflict_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "merge_spread_conflict_kg_chain.json"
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
    synth = make_merge_spread_conflict_manifest()
    assert on_disk == synth

    evaluated = evaluate_msc_manifest(on_disk)
    assert evaluated["case_count"] == 7
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_merge_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in msc.DE_SCOPED_SURFACES}
    assert evaluated["de_scoped_formats"] == ["hcl", "kdl", "yaml"]

    by_id = {c["merge_run_id"]: c for c in evaluated["cases"]}
    assert by_id["msc-a-complete"]["verdict"] == "merge_complete_verified"
    assert by_id["msc-a-complete"]["complete"] is True
    assert by_id["msc-a-complete"]["no_conflict_in_merged_scope"] is True
    assert by_id["msc-b-identical-dup"]["verdict"] == "merge_complete_verified"
    assert by_id["msc-b-identical-dup"]["denominator"]["identical_duplicate_key_count"] == 1
    assert by_id["msc-b-identical-dup"]["denominator"]["conflict_key_count"] == 0
    assert by_id["msc-c-contested-resolved"]["verdict"] == "merge_complete_with_conflicts_resolved"
    assert by_id["msc-c-contested-resolved"]["denominator"]["conflict_key_count"] == 1
    assert by_id["msc-d-partial-tie"]["verdict"] == "partial_merge_coverage"
    assert by_id["msc-d-partial-tie"]["denominator"]["unresolved_tie_count"] == 1
    assert by_id["msc-e-partial-stale-var"]["verdict"] == "partial_merge_coverage"
    assert by_id["msc-e-partial-stale-var"]["denominator"]["stale_or_missing_var_count"] == 1
    assert by_id["msc-f-partial-unsupported-fmt"]["verdict"] == "partial_merge_coverage"
    assert by_id["msc-f-partial-unsupported-fmt"]["denominator"]["unknown_source_count"] == 1
    assert by_id["msc-g-blocked-weakening"]["verdict"] == "blocked_merge_violation"
    assert by_id["msc-g-blocked-weakening"]["denominator"]["weakening_count"] == 3

    actual_vcounts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_vcounts[c["verdict"]] = actual_vcounts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_vcounts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["verification_mode"] == "source_rederived"
    assert kg["source_binding_verified"] is True
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("urn:harnesses:msc:msc-a-complete", "msc_verdict", "merge_complete_verified") in triples
    assert ("urn:harnesses:msc:msc-b-identical-dup", "msc_identical_duplicate_key_count", "1") in triples
    assert ("urn:harnesses:msc:msc-c-contested-resolved", "msc_verdict", "merge_complete_with_conflicts_resolved") in triples
    assert ("urn:harnesses:msc:msc-g-blocked-weakening", "msc_verdict", "blocked_merge_violation") in triples
    assert ("urn:harnesses:msc:msc-a-complete", "msc_absence_claimable", "false") in triples


def test_wired_surfaces_descoped_surface_and_closed_set_guard() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_msc_manifest(on_disk)
    by_id = {c["merge_run_id"]: c for c in evaluated["cases"]}

    assert by_id["msc-a-complete"]["surfaces"]["portal_hub"]["complete"] is True
    assert by_id["msc-a-complete"]["surfaces"]["model_gateway"]["declared_source_count"] == 2
    assert by_id["msc-a-complete"]["surfaces"]["policy_compile"]["merge_policy_safe"] is True
    assert by_id["msc-d-partial-tie"]["surfaces"]["policy_compile"]["merge_policy_safe"] is False
    assert by_id["msc-g-blocked-weakening"]["surfaces"]["policy_compile"]["merge_policy_safe"] is False

    bad_surf = copy.deepcopy(on_disk)
    bad_surf["cases"][0]["surface"] = "live_config_merge_runtime"
    with pytest.raises(msc.MergeSpreadConflictFailure, match="unsupported surface"):
        evaluate_msc_manifest(bad_surf)

    bad_key = copy.deepcopy(on_disk)
    bad_key["allow_silent_overwrite"] = True
    with pytest.raises(msc.MergeSpreadConflictFailure, match="Unknown key"):
        evaluate_msc_manifest(bad_key)

    assert "merge_spread_conflict" in rbg.SURFACE_BINDING_CONTRACTS


def test_cli_summary_complete_recipe_and_card_parity() -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "merge-spread-conflict", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-MergeSpreadConflict-1"
    assert out["case_count"] == 7
    assert out["absence_claimable"] is False
    assert out["live_merge_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_msc_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    local_text = CARD_LOCAL.read_text(encoding="utf-8")
    mirror_text = CARD_MIRROR.read_text(encoding="utf-8")
    assert local_text == mirror_text
    assert "merge-spread-conflict" in local_text
    assert "live_config_merge_runtime" in local_text
    assert "yaml_hcl_kdl_parsers" in local_text
    assert "dasel_go_binary" in local_text

    recipe = json.loads(RECIPE.read_text(encoding="utf-8"))
    assert recipe["recipe_id"] == "merge_spread_conflict_kg_chain"
    assert recipe["meta"]["last_receipt_id"].startswith("compb:")

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-msc-manifest-json")
    assert entry["expected_sha256"] == hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
