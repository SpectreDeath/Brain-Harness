"""Integration tests for Skills2 #2 edge provenance tiers across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import edge_provenance_tiers as ept  # noqa: E402
from _compose.edge_provenance_tiers_synth import make_edge_provenance_manifest  # noqa: E402
from portal_core.edge_provenance_tiers import (  # noqa: E402
    evaluate_edge_provenance_manifest,
    run_edge_provenance_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "edge_provenance_tiers_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "edge_provenance_tiers_kg_chain.json"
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
    synth = make_edge_provenance_manifest()
    assert on_disk == synth

    evaluated = evaluate_edge_provenance_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_parser_or_llm_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in ept.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-extracted"]["verdict"] == "complete_extracted_verified"
    assert by_id["run-a-complete-extracted"]["promotion_eligible"] is True
    assert by_id["run-a-complete-extracted"]["claim_blocked"] is False
    assert by_id["run-a-complete-extracted"]["god_node_report"]["god_node_count"] == 1
    assert by_id["run-a-complete-extracted"]["surprising_connection_report"]["surprising_connection_count"] == 1

    assert by_id["run-b-partial-inferred-and-ambiguous"]["verdict"] == "partial_inferred_or_ambiguous"
    assert by_id["run-b-partial-inferred-and-ambiguous"]["promotion_eligible"] is False
    assert by_id["run-b-partial-inferred-and-ambiguous"]["denominator"]["inferred_edge_count"] == 1
    assert by_id["run-b-partial-inferred-and-ambiguous"]["denominator"]["ambiguous_edge_count"] == 1
    assert by_id["run-b-partial-inferred-and-ambiguous"]["denominator"]["review_queue_count"] == 1
    assert by_id["run-b-partial-inferred-and-ambiguous"]["denominator"]["support_edge_count"] == 4

    assert by_id["run-c-partial-candidate-conflict"]["verdict"] == "partial_inferred_or_ambiguous"
    assert by_id["run-c-partial-candidate-conflict"]["denominator"]["review_queue_count"] == 1

    assert by_id["run-d-unknown-missing-span-digest"]["verdict"] == "unknown_incomplete"
    assert by_id["run-d-unknown-missing-span-digest"]["denominator"]["unknown_edge_count"] == 1

    assert by_id["run-e-unknown-unlinked-rationale"]["verdict"] == "unknown_incomplete"
    assert by_id["run-e-unknown-unlinked-rationale"]["denominator"]["unlinked_rationale_count"] == 1

    assert by_id["run-f-blocked-label-upgrade-inferred"]["verdict"] == "blocked_provenance_violation"
    assert "label_contradicts_shape_refused" in by_id["run-f-blocked-label-upgrade-inferred"]["refusals"]
    assert by_id["run-f-blocked-label-upgrade-inferred"]["denominator"]["support_edge_count"] == 0

    assert by_id["run-g-blocked-merged-rationale-node"]["verdict"] == "blocked_provenance_violation"
    assert "rationale_merged_into_node_refused" in by_id["run-g-blocked-merged-rationale-node"]["refusals"]

    assert by_id["run-h-blocked-subset-presented-whole"]["verdict"] == "blocked_provenance_violation"
    assert "subset_presented_whole_refused" in by_id["run-h-blocked-subset-presented-whole"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("edge_provenance:run-a-complete-extracted", "ept_verdict", "complete_extracted_verified") in triples
    assert ("edge_provenance:run-b-partial-inferred-and-ambiguous", "ept_review_queue_count", "1") in triples
    assert ("edge_provenance:run-b-partial-inferred-and-ambiguous", "ept_inferred_edge_count", "1") in triples
    assert ("edge_provenance:run-f-blocked-label-upgrade-inferred", "ept_support_edge_count", "0") in triples
    assert ("edge_provenance:run-a-complete-extracted", "ept_god_node_absence_claimable", "false") in triples
    assert ("edge_provenance:run-a-complete-extracted", "ept_surprising_absence_claimable", "false") in triples
    assert ("edge_provenance:run-a-complete-extracted", "ept_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_edge_provenance_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-extracted"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is True
    assert by_id["run-b-partial-inferred-and-ambiguous"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is False
    assert by_id["run-f-blocked-label-upgrade-inferred"]["surfaces"]["portal_hub"]["has_provenance_block"] is True
    assert by_id["run-a-complete-extracted"]["surfaces"]["model_gateway"]["safe_to_claim_extracted_only"] is True
    assert by_id["run-b-partial-inferred-and-ambiguous"]["surfaces"]["model_gateway"]["safe_to_claim_extracted_only"] is False
    assert by_id["run-b-partial-inferred-and-ambiguous"]["surfaces"]["model_gateway"]["must_disclose_inferred_or_ambiguous"] is True
    assert by_id["run-b-partial-inferred-and-ambiguous"]["surfaces"]["policy_compile"]["inferred_edge_count"] == 1
    assert by_id["run-b-partial-inferred-and-ambiguous"]["surfaces"]["policy_compile"]["ambiguous_edge_count"] == 1
    assert by_id["run-b-partial-inferred-and-ambiguous"]["surfaces"]["policy_compile"]["review_queue_count"] == 1
    assert by_id["run-a-complete-extracted"]["surfaces"]["policy_compile"]["god_node_count"] == 1
    assert by_id["run-a-complete-extracted"]["surfaces"]["policy_compile"]["surprising_connection_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_tree_sitter_ast_parser"
    with pytest.raises(ept.EdgeProvenanceFailure, match="unsupported_surface"):
        evaluate_edge_provenance_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_all"] = True
    with pytest.raises(ept.EdgeProvenanceFailure, match="unknown_key"):
        evaluate_edge_provenance_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "edge-provenance-tiers", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-EdgeProvenanceTiers-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_parser_or_llm_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_edge_provenance_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"allow_label_tier_upgrade": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "edge-provenance-tiers", str(bad_path), "--detail", "summary"],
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
    assert val["recipe_id"] == "edge_provenance_tiers_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-edge-provenance-tiers-manifest-json")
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
    for name in ept.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
