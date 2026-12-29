"""Integration tests for Skills2 #7 guided tour coverage across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import guided_tour_coverage as gtc  # noqa: E402
from _compose.guided_tour_coverage_synth import make_guided_tour_coverage_manifest  # noqa: E402
from portal_core.guided_tour_coverage import (  # noqa: E402
    evaluate_guided_tour_manifest,
    run_guided_tour_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "guided_tour_coverage_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "guided_tour_coverage_kg_chain.json"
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
    synth = make_guided_tour_coverage_manifest()
    assert on_disk == synth

    evaluated = evaluate_guided_tour_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in gtc.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-extracted-tour"]["verdict"] == "complete_tour_verified"
    assert by_id["run-a-complete-extracted-tour"]["promotion_eligible"] is True
    assert by_id["run-a-complete-extracted-tour"]["denominator"]["excluded_out_of_scope_node_count"] == 1
    assert by_id["run-a-complete-extracted-tour"]["denominator"]["extracted_impact_count"] == 2

    assert by_id["run-b-complete-no-diff-impact"]["verdict"] == "complete_tour_verified"
    assert by_id["run-b-complete-no-diff-impact"]["denominator"]["impact_node_count"] == 0

    assert by_id["run-c-partial-omitted-node"]["verdict"] == "partial_tour_gaps"
    assert by_id["run-c-partial-omitted-node"]["omitted_node_ids"] == ["c-api"]
    assert by_id["run-c-partial-omitted-node"]["denominator"]["coverage_bps"] == 6667

    assert by_id["run-d-partial-ambiguous-impact"]["verdict"] == "partial_tour_gaps"
    assert [x["node_id"] for x in by_id["run-d-partial-ambiguous-impact"]["impact_set"]] == ["d-svc"]
    assert [x["node_id"] for x in by_id["run-d-partial-ambiguous-impact"]["ambiguous_impact_set"]] == ["d-dyn"]

    assert by_id["run-e-unknown-stale-node"]["verdict"] == "unknown_incomplete"
    assert by_id["run-e-unknown-stale-node"]["unknown_node_ids"] == ["e-core"]
    assert by_id["run-e-unknown-stale-node"]["denominator"]["stale_node_count"] == 1

    assert by_id["run-f-unknown-depth-truncated"]["verdict"] == "unknown_incomplete"
    assert by_id["run-f-unknown-depth-truncated"]["depth_truncated"] is True

    assert by_id["run-g-blocked-tier-and-order"]["verdict"] == "blocked_tour_violation"
    assert "tier_upgrade_refused" in by_id["run-g-blocked-tier-and-order"]["refusals"]
    assert "dependency_order_violation_refused" in by_id["run-g-blocked-tier-and-order"]["refusals"]

    assert by_id["run-h-blocked-digest-and-reanalysis"]["verdict"] == "blocked_tour_violation"
    assert "artifact_digest_mismatch_refused" in by_id["run-h-blocked-digest-and-reanalysis"]["refusals"]
    assert "reanalysis_bypass_refused" in by_id["run-h-blocked-digest-and-reanalysis"]["refusals"]
    assert "label_contradicts_shape_refused" in by_id["run-h-blocked-digest-and-reanalysis"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("guided_tour_coverage:run-a-complete-extracted-tour", "gtc_verdict", "complete_tour_verified") in triples
    assert ("guided_tour_coverage:run-c-partial-omitted-node", "gtc_omitted_node", "c-api") in triples
    assert ("guided_tour_coverage:run-d-partial-ambiguous-impact:ambiguous_impact:d-dyn", "gtc_ambiguous_impact_tier", "ambiguous") in triples
    assert ("guided_tour_coverage:run-e-unknown-stale-node", "gtc_unknown_node", "e-core") in triples
    assert ("guided_tour_coverage:run-g-blocked-tier-and-order", "gtc_refusal", "tier_upgrade_refused") in triples
    assert ("guided_tour_coverage:run-a-complete-extracted-tour", "gtc_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_guided_tour_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-extracted-tour"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is True
    assert by_id["run-c-partial-omitted-node"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is False
    assert by_id["run-g-blocked-tier-and-order"]["surfaces"]["portal_hub"]["has_tour_block"] is True
    assert by_id["run-a-complete-extracted-tour"]["surfaces"]["model_gateway"]["safe_to_claim_complete_tour"] is True
    assert by_id["run-d-partial-ambiguous-impact"]["surfaces"]["model_gateway"]["must_disclose_gaps_or_ambiguity"] is True
    assert by_id["run-f-unknown-depth-truncated"]["surfaces"]["model_gateway"]["must_disclose_gaps_or_ambiguity"] is True
    assert by_id["run-e-unknown-stale-node"]["surfaces"]["policy_compile"]["stale_node_count"] == 1
    assert by_id["run-g-blocked-tier-and-order"]["surfaces"]["policy_compile"]["dependency_violation_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_ide_tour_player"
    with pytest.raises(gtc.GuidedTourCoverageFailure, match="unsupported_surface"):
        evaluate_guided_tour_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_tour"] = True
    with pytest.raises(gtc.GuidedTourCoverageFailure, match="unknown_key"):
        evaluate_guided_tour_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "guided-tour-coverage", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-GuidedTourCoverage-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_guided_tour_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"allow_stale_nodes_covered": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "guided-tour-coverage", str(bad_path), "--detail", "summary"],
        capture_output=True,
        text=True,
    )
    assert proc_bad.returncode == 2
    err = json.loads(proc_bad.stderr)
    assert err["failure_kind"] == "policy_floor_violation"


def test_recipe_validation_connection_binding_counts_and_card_parity() -> None:
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(RECIPE)],
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(proc.stdout)
    assert val["valid"] is True
    assert val["recipe_id"] == "guided_tour_coverage_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-guided-tour-coverage-manifest-json")
    actual_sha = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    assert entry["expected_sha256"] == actual_sha

    rec_count = len(list((_REPO_ROOT / "recipes").glob("*.json")))
    arch_txt = (_REPO_ROOT / "_compose" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert f"`{rec_count}` multi-harness recipes" in arch_txt
    assert f"across all `{rec_count}` recipes" in arch_txt
    assert f"`{conns['connection_count']}` `connections.json` bindings" in arch_txt

    c1 = (_REPO_ROOT / "harness-portal-hub" / "CARD.md").read_bytes()
    c2 = (_REPO_ROOT / "cards" / "harness-portal-hub.md").read_bytes()
    assert c1 == c2
    for name in gtc.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
