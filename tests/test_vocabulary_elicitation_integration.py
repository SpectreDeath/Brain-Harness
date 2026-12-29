"""Integration tests for Onto #1 vocabulary-first elicitation across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import vocabulary_elicitation as vel  # noqa: E402
from _compose.vocabulary_elicitation_synth import (  # noqa: E402
    make_vocabulary_elicitation_manifest,
)
from portal_core.vocabulary_elicitation import (  # noqa: E402
    evaluate_vocabulary_elicitation_manifest,
    run_vocabulary_elicitation_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "vocabulary_elicitation_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "vocabulary_elicitation_kg_chain.json"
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
    synth = make_vocabulary_elicitation_manifest()
    assert on_disk == synth

    evaluated = evaluate_vocabulary_elicitation_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in vel.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-verified"]["verdict"] == "elicitation_complete_verified"
    assert by_id["run-a-complete-verified"]["complete_elicited"] is True
    assert by_id["run-a-complete-verified"]["denominator"]["adopted_concept_count"] == 2

    assert by_id["run-b-complete-ambiguity-resolved"]["verdict"] == "elicitation_complete_verified"
    assert by_id["run-b-complete-ambiguity-resolved"]["denominator"]["total_ambiguous_items"] == 1
    assert by_id["run-b-complete-ambiguity-resolved"]["denominator"]["unresolved_ambiguous_count"] == 0

    assert by_id["run-c-partial-unpicked-candidates"]["verdict"] == "elicitation_partial"
    assert by_id["run-c-partial-unpicked-candidates"]["denominator"]["candidate_concept_count"] == 2

    assert by_id["run-d-partial-ambiguous-queued"]["verdict"] == "elicitation_partial"
    assert by_id["run-d-partial-ambiguous-queued"]["denominator"]["unresolved_ambiguous_count"] == 1

    assert by_id["run-e-unknown-empty-candidates"]["verdict"] == "unknown_empty_candidates"
    assert by_id["run-e-unknown-empty-candidates"]["empty_candidates"] is True

    assert by_id["run-f-unknown-stale-description"]["verdict"] == "unknown_stale_elicitation"
    assert by_id["run-f-unknown-stale-description"]["stale_elicitation"] is True

    assert by_id["run-g-blocked-rules-only-and-autoadopt"]["verdict"] == "blocked_vocabulary_elicitation_violation"
    assert "rules_only_ontology_malformed_refused" in by_id["run-g-blocked-rules-only-and-autoadopt"]["refusals"]
    assert "auto_adopt_without_pick_refused" in by_id["run-g-blocked-rules-only-and-autoadopt"]["refusals"]

    assert by_id["run-h-blocked-roleswap-and-negated-pick"]["verdict"] == "blocked_vocabulary_elicitation_violation"
    assert "proposer_cannot_pick_refused" in by_id["run-h-blocked-roleswap-and-negated-pick"]["refusals"]
    assert "negated_pick_adoption_refused" in by_id["run-h-blocked-roleswap-and-negated-pick"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("vocabulary_elicitation:run-a-complete-verified", "vel_verdict", "elicitation_complete_verified") in triples
    assert ("vocabulary_elicitation:run-g-blocked-rules-only-and-autoadopt", "vel_refusal", "rules_only_ontology_malformed_refused") in triples
    assert ("vocabulary_elicitation:run-a-complete-verified", "vel_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_vocabulary_elicitation_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-verified"]["surfaces"]["portal_hub"]["elicitation_complete_gate_passed"] is True
    assert by_id["run-c-partial-unpicked-candidates"]["surfaces"]["model_gateway"]["must_require_human_pick"] is True
    assert by_id["run-d-partial-ambiguous-queued"]["surfaces"]["model_gateway"]["must_surface_ambiguity_queue"] is True
    assert by_id["run-g-blocked-rules-only-and-autoadopt"]["surfaces"]["model_gateway"]["must_quarantine_unverified"] is True
    assert by_id["run-h-blocked-roleswap-and-negated-pick"]["surfaces"]["policy_compile"]["refusal_count"] >= 2

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_llm_term_proposer"
    with pytest.raises(vel.VocabularyElicitationFailure, match="unsupported_surface"):
        evaluate_vocabulary_elicitation_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["allow_auto_adopt"] = True
    with pytest.raises(vel.VocabularyElicitationFailure, match="unknown_key"):
        evaluate_vocabulary_elicitation_manifest(bad_key)


def test_cli_summary_complete_secret_block_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "vocabulary-elicitation", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-VocabularyElicitation-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_vocabulary_elicitation_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {**vel.DEFAULT_POLICY, "allow_auto_adopt": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "vocabulary-elicitation", str(bad_path), "--detail", "summary"],
        capture_output=True,
        text=True,
    )
    assert proc_bad.returncode == 2
    err = json.loads(proc_bad.stderr)
    assert err["failure_kind"] == "policy_error"

    for tok in (
        "ghp_" + "A1b2C3d4E5f6G7h8I9j0",
        "AKIA" + "IOSFODNN7TESTKEY",
        "glpat-" + "AbCdEf1234567890",
        "pypi-" + "AgEIcHlwaS5vcmc123456",
        "SG." + "AbCdEf123456" + "." + "ZyXwVu987654",
        "akia" + "iosfodnn7testkey",
    ):
        sec_m = json.loads(FIXTURE.read_text(encoding="utf-8"))
        c0 = sec_m["cases"][0]
        c0["pick_records"][0]["rationale_text"] = f"Human picker note {tok} inline."
        c0["pick_records"][0]["pick_seal"] = vel.compute_pick_seal(c0["pick_records"][0])
        sp = tmp_path / "sec_manifest.json"
        sp.write_text(json.dumps(sec_m), encoding="utf-8")
        proc_sec = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), "vocabulary-elicitation", str(sp), "--detail", "complete"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert tok not in proc_sec.stdout
        assert tok not in proc_sec.stderr
        parsed_sec = json.loads(proc_sec.stdout)
        assert parsed_sec["cases"][0]["verdict"] == "blocked_vocabulary_elicitation_violation"
        assert "secret_shaped_content_refused" in parsed_sec["cases"][0]["refusals"]


def test_recipe_validation_connection_binding_counts_and_card_parity() -> None:
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(RECIPE)],
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(proc.stdout)
    assert val["valid"] is True
    assert val["recipe_id"] == "vocabulary_elicitation_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-vocabulary-elicitation-manifest-json")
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
    for name in vel.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
