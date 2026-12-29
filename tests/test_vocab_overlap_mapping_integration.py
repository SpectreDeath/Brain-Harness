"""Integration tests for Onto #6 vocabulary overlap mapping honesty across portal_hub, model_gateway, policy_compile, CLI, KG recipe, CARD parity, and derived counts."""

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

from _compose import vocab_overlap_mapping as vom  # noqa: E402
from _compose.vocab_overlap_mapping_synth import make_vocab_overlap_mapping_manifest  # noqa: E402
from portal_core.vocab_overlap_mapping import (  # noqa: E402
    evaluate_vom_manifest,
    run_vom_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "vocab_overlap_mapping_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "vocab_overlap_mapping_kg_chain.json"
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
    synth = make_vocab_overlap_mapping_manifest()
    assert on_disk == synth

    evaluated = evaluate_vom_manifest(on_disk)
    assert evaluated["case_count"] == 6
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in vom.DE_SCOPED_SURFACES}

    by_id = {c["mapping_set_id"]: c for c in evaluated["cases"]}
    assert by_id["vom-a-complete"]["verdict"] == "vom_complete_verified"
    assert by_id["vom-b-partial-unmapped"]["verdict"] == "vom_partial_unmapped"
    assert by_id["vom-b-partial-unmapped"]["unmapped_source_term_ids"] == ["st-agent"]
    assert by_id["vom-c-unknown-score-only"]["verdict"] == "unknown_missing_evidence"
    assert by_id["vom-c-unknown-score-only"]["candidate_mapping_ids"] == ["map-2"]
    assert by_id["vom-d-unknown-stale-version"]["verdict"] == "unknown_stale_mapping"
    assert by_id["vom-d-unknown-stale-version"]["stale_mapping_ids"] == ["map-1", "map-2"]
    assert by_id["vom-e-unknown-no-gaps"]["verdict"] == "unknown_unverified_no_gaps"
    assert by_id["vom-f-blocked-label-only-rules-only"]["verdict"] == "blocked_vom_violation"
    assert "rules_only_ontology_malformed_refused" in by_id["vom-f-blocked-label-only-rules-only"]["refusals"]
    assert "score_only_exact_refused" in by_id["vom-f-blocked-label-only-rules-only"]["refusals"]

    actual_vcounts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_vcounts[c["verdict"]] = actual_vcounts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_vcounts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("vom_set:vom-a-complete", "vom_verdict", "vom_complete_verified") in triples
    assert ("vom_set:vom-b-partial-unmapped", "vom_unmapped_term", "st-agent") in triples
    assert ("vom_set:vom-f-blocked-label-only-rules-only", "vom_refusal", "rules_only_ontology_malformed_refused") in triples
    assert ("vom_set:vom-a-complete", "vom_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_vom_manifest(on_disk)
    by_id = {c["mapping_set_id"]: c for c in evaluated["cases"]}

    assert by_id["vom-a-complete"]["surfaces"]["portal_hub"]["mapping_complete_verified"] is True
    assert by_id["vom-b-partial-unmapped"]["surfaces"]["model_gateway"]["must_surface_unmapped_notice"] is True
    assert by_id["vom-c-unknown-score-only"]["surfaces"]["model_gateway"]["must_quarantine_unverified"] is True
    assert by_id["vom-d-unknown-stale-version"]["surfaces"]["model_gateway"]["must_quarantine_unverified"] is True
    assert by_id["vom-f-blocked-label-only-rules-only"]["surfaces"]["policy_compile"]["refusal_count"] >= 2

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_onto_explorer_overlap_fetch"
    with pytest.raises(vom.VocabOverlapMappingFailure, match="unsupported_surface"):
        evaluate_vom_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["allow_label_only_exact"] = True
    with pytest.raises(vom.VocabOverlapMappingFailure, match="unknown_key"):
        evaluate_vom_manifest(bad_key)


def test_cli_summary_complete_secret_block_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "vocab-overlap-mapping", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-VocabOverlapMapping-1"
    assert out["case_count"] == 6
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_vom_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {**vom.DEFAULT_POLICY, "allow_label_only_exact": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "vocab-overlap-mapping", str(bad_path), "--detail", "summary"],
        capture_output=True,
        text=True,
    )
    assert proc_bad.returncode == 2
    assert json.loads(proc_bad.stderr)["failure_kind"] == "policy_error"

    sec = "ghp_" + "A1b2C3d4E5f6G7h8I9j0"
    sec_m = json.loads(FIXTURE.read_text(encoding="utf-8"))
    sec_m["cases"][0]["mappings"][0]["polarity_text"] = f"Note {sec} inline."
    sec_m["cases"][0]["mappings"][0]["mapping_seal"] = vom.compute_mapping_seal(sec_m["cases"][0]["mappings"][0])
    sp = tmp_path / "sec_manifest.json"
    sp.write_text(json.dumps(sec_m), encoding="utf-8")
    proc_sec = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "vocab-overlap-mapping", str(sp), "--detail", "complete"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert sec not in proc_sec.stdout
    assert sec not in proc_sec.stderr
    assert json.loads(proc_sec.stdout)["cases"][0]["verdict"] == "blocked_vom_violation"


def test_recipe_validation_connection_binding_counts_and_card_parity() -> None:
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(RECIPE)],
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(proc.stdout)
    assert val["valid"] is True
    assert val["recipe_id"] == "vocab_overlap_mapping_kg_chain"
    assert val["effects_audit"]["strict"] is True

    rec_json = json.loads(RECIPE.read_text(encoding="utf-8"))
    rid = rec_json["meta"]["last_receipt_id"]
    assert isinstance(rid, str) and rid.startswith("compb:")

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-vom-manifest-json")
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
    for name in vom.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
