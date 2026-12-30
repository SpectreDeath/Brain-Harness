"""Integration tests for Dasel #6 recursive search coverage across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and CARD parity."""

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
from _compose import recursive_search_coverage as rsc  # noqa: E402
from _compose.recursive_search_coverage_synth import make_recursive_search_coverage_manifest  # noqa: E402
from portal_core.recursive_search_coverage import (  # noqa: E402
    evaluate_rsc_manifest,
    run_rsc_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "recursive_search_coverage_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "recursive_search_coverage_kg_chain.json"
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
    synth = make_recursive_search_coverage_manifest()
    assert on_disk == synth

    evaluated = evaluate_rsc_manifest(on_disk)
    assert evaluated["case_count"] == 7
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_crawl_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in rsc.DE_SCOPED_SURFACES}
    assert evaluated["de_scoped_formats"] == ["hcl", "kdl", "yaml"]

    by_id = {c["search_run_id"]: c for c in evaluated["cases"]}
    assert by_id["rsc-a-complete"]["verdict"] == "search_complete_verified"
    assert by_id["rsc-a-complete"]["complete"] is True
    assert by_id["rsc-b-no-match"]["verdict"] == "no_match_in_searched_scope"
    assert by_id["rsc-b-no-match"]["no_match_in_scope"] is True
    assert by_id["rsc-b-no-match"]["absence_claimable"] is False
    assert by_id["rsc-c-cycles-counted"]["verdict"] == "search_complete_with_cycles_counted"
    assert by_id["rsc-c-cycles-counted"]["denominator"]["cycle_skipped_count"] == 1
    assert by_id["rsc-d-partial-truncated"]["verdict"] == "partial_truncated"
    assert "depth_limit" in by_id["rsc-d-partial-truncated"]["binding_limits"]
    assert "node_budget" in by_id["rsc-d-partial-truncated"]["binding_limits"]
    assert by_id["rsc-e-hidden-and-dup"]["verdict"] == "search_complete_verified"
    assert by_id["rsc-e-hidden-and-dup"]["denominator"]["hidden_node_count"] == 1
    assert by_id["rsc-e-hidden-and-dup"]["denominator"]["duplicate_subtree_count"] == 1
    assert by_id["rsc-f-unknown-subtree"]["verdict"] == "partial_search_coverage"
    assert by_id["rsc-f-unknown-subtree"]["denominator"]["unknown_node_count"] == 2
    assert by_id["rsc-g-blocked-fresh-alias"]["verdict"] == "blocked_search_coverage_violation"

    actual_vcounts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_vcounts[c["verdict"]] = actual_vcounts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_vcounts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["verification_mode"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("urn:harnesses:rsc:rsc-a-complete", "rsc_verdict", "search_complete_verified") in triples
    assert ("urn:harnesses:rsc:rsc-b-no-match", "rsc_verdict", "no_match_in_searched_scope") in triples
    assert ("urn:harnesses:rsc:rsc-c-cycles-counted", "rsc_verdict", "search_complete_with_cycles_counted") in triples
    assert ("urn:harnesses:rsc:rsc-d-partial-truncated", "rsc_verdict", "partial_truncated") in triples
    assert ("urn:harnesses:rsc:rsc-a-complete", "rsc_absence_claimable", "false") in triples


def test_wired_surfaces_descoped_surface_and_closed_set_guard() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_rsc_manifest(on_disk)
    by_id = {c["search_run_id"]: c for c in evaluated["cases"]}

    assert by_id["rsc-a-complete"]["surfaces"]["portal_hub"]["complete"] is True
    assert by_id["rsc-a-complete"]["surfaces"]["model_gateway"]["declared_node_count"] == 2
    assert by_id["rsc-a-complete"]["surfaces"]["policy_compile"]["exhaustive_bounds_safe"] is True
    assert by_id["rsc-d-partial-truncated"]["surfaces"]["policy_compile"]["exhaustive_bounds_safe"] is False
    assert by_id["rsc-g-blocked-fresh-alias"]["surfaces"]["policy_compile"]["exhaustive_bounds_safe"] is False

    bad_surf = copy.deepcopy(on_disk)
    bad_surf["cases"][0]["surface"] = "live_filesystem_crawl"
    with pytest.raises(rsc.RecursiveSearchCoverageFailure, match="unsupported surface"):
        evaluate_rsc_manifest(bad_surf)

    bad_key = copy.deepcopy(on_disk)
    bad_key["allow_partial_as_complete"] = True
    with pytest.raises(rsc.RecursiveSearchCoverageFailure, match="Unknown key"):
        evaluate_rsc_manifest(bad_key)

    assert "recursive_search_coverage" in rbg.SURFACE_BINDING_CONTRACTS


def test_cli_summary_complete_recipe_and_card_parity() -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "recursive-search-coverage", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-RecursiveSearchCoverage-1"
    assert out["case_count"] == 7
    assert out["absence_claimable"] is False
    assert out["live_crawl_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_rsc_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    local_text = CARD_LOCAL.read_text(encoding="utf-8")
    mirror_text = CARD_MIRROR.read_text(encoding="utf-8")
    assert local_text == mirror_text
    assert "recursive-search-coverage" in local_text
    assert "live_filesystem_crawl" in local_text
    assert "yaml_hcl_kdl_parsers" in local_text

    recipe = json.loads(RECIPE.read_text(encoding="utf-8"))
    assert recipe["recipe_id"] == "recursive_search_coverage_kg_chain"
    assert recipe["meta"]["last_receipt_id"].startswith("compb:")

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-rsc-manifest-json")
    assert entry["expected_sha256"] == hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
