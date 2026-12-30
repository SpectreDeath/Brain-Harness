"""Integration tests for Onto #8 relation-as-entity provenance across portal_hub, model_gateway, policy_compile, CLI, KG recipe, CARD parity, and derived counts."""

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

from _compose import relation_provenance_entity as rpe  # noqa: E402
from _compose.relation_provenance_entity_synth import make_relation_provenance_entity_manifest  # noqa: E402
from portal_core.relation_provenance_entity import (  # noqa: E402
    evaluate_rpe_manifest,
    run_rpe_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "relation_provenance_entity_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "relation_provenance_entity_kg_chain.json"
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
    synth = make_relation_provenance_entity_manifest()
    assert on_disk == synth

    evaluated = evaluate_rpe_manifest(on_disk)
    assert evaluated["case_count"] == 6
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in rpe.DE_SCOPED_SURFACES}

    by_id = {c["audit_id"]: c for c in evaluated["cases"]}
    assert by_id["rpe-a-complete"]["verdict"] == "rpe_complete_provenanced"
    assert by_id["rpe-b-partial-missing-provenance"]["verdict"] == "rpe_partial_missing_provenance"
    assert by_id["rpe-c-unknown-temporal-validity"]["verdict"] == "unknown_temporal_validity"
    assert by_id["rpe-d-unknown-no-conflicts"]["verdict"] == "unknown_unverified_empty_set"
    assert by_id["rpe-e-blocked-retraction-newest"]["verdict"] == "blocked_rpe_violation"
    e_refs = by_id["rpe-e-blocked-retraction-newest"]["refusals"]
    assert "retraction_cascade_missing_refused" in e_refs
    assert "newest_auto_wins_refused" in e_refs
    assert by_id["rpe-f-blocked-derived-observed-rules-only"]["verdict"] == "blocked_rpe_violation"
    f_refs = by_id["rpe-f-blocked-derived-observed-rules-only"]["refusals"]
    assert "rules_only_ontology_malformed_refused" in f_refs
    assert "derived_presented_observed_refused" in f_refs
    assert "candidate_claimed_provenanced_refused" in f_refs

    actual_vcounts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_vcounts[c["verdict"]] = actual_vcounts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_vcounts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["verification_mode"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("rpe:rpe-a-complete", "rpe_verdict", "rpe_complete_provenanced") in triples
    assert ("rpe:rpe-a-complete", "rpe_absence_claimable", "false") in triples
    assert ("rpe:rpe-b-partial-missing-provenance", "rpe_partial_edges", "1") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_rpe_manifest(on_disk)
    by_id = {c["audit_id"]: c for c in evaluated["cases"]}

    assert by_id["rpe-a-complete"]["surfaces"]["portal_hub"]["rpe_complete_provenanced"] is True
    assert by_id["rpe-a-complete"]["surfaces"]["model_gateway"]["allow_provenanced_use"] is True
    assert by_id["rpe-c-unknown-temporal-validity"]["surfaces"]["model_gateway"]["allow_provenanced_use"] is False
    assert by_id["rpe-f-blocked-derived-observed-rules-only"]["surfaces"]["policy_compile"]["compile_provenance_clean"] is False

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_prov_o_sparql_store"
    with pytest.raises(rpe.RelationProvenanceEntityFailure, match="unsupported surface"):
        evaluate_rpe_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["allow_newest_auto_wins"] = True
    with pytest.raises(rpe.RelationProvenanceEntityFailure, match="Unknown key"):
        evaluate_rpe_manifest(bad_key)


def test_cli_summary_complete_secret_block_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "relation-provenance-entity", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-RelationProvenanceEntity-1"
    assert out["case_count"] == 6
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_rpe_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {**rpe.DEFAULT_POLICY, "allow_newest_auto_wins": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "relation-provenance-entity", str(bad_path), "--detail", "summary"],
        capture_output=True,
        text=True,
    )
    assert proc_bad.returncode == 2
    assert json.loads(proc_bad.stderr)["failure_kind"] == "policy_error"

    sec = "ghp_" + "A1b2C3d4E5f6G7h8I9j0"
    sec_m = json.loads(FIXTURE.read_text(encoding="utf-8"))
    sec_m["cases"][0]["edges"][0]["polarity_text"] = f"Note {sec} inline."
    sec_m["cases"][0]["edges"][0]["edge_seal"] = rpe.compute_edge_seal(sec_m["cases"][0]["edges"][0])
    sp = tmp_path / "sec_manifest.json"
    sp.write_text(json.dumps(sec_m), encoding="utf-8")
    proc_sec = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "relation-provenance-entity", str(sp), "--detail", "complete"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert sec not in proc_sec.stdout
    assert sec not in proc_sec.stderr
    assert json.loads(proc_sec.stdout)["cases"][0]["verdict"] == "blocked_rpe_violation"


def test_recipe_validation_connection_binding_counts_and_card_parity() -> None:
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(RECIPE)],
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(proc.stdout)
    assert val["valid"] is True
    assert val["recipe_id"] == "relation_provenance_entity_kg_chain"
    assert val["effects_audit"]["strict"] is True

    rec_json = json.loads(RECIPE.read_text(encoding="utf-8"))
    rid = rec_json["meta"]["last_receipt_id"]
    assert isinstance(rid, str) and rid.startswith("compb:")

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-rpe-manifest-json")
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
    for name in rpe.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
