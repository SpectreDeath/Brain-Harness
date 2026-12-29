"""Integration tests for Skills2 #8 skill trigger/routing eval across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import skill_trigger_eval as ste  # noqa: E402
from _compose.skill_trigger_eval_synth import make_skill_trigger_eval_manifest  # noqa: E402
from portal_core.skill_trigger_eval import (  # noqa: E402
    evaluate_skill_trigger_manifest,
    run_skill_trigger_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "skill_trigger_eval_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "skill_trigger_eval_kg_chain.json"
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
    synth = make_skill_trigger_eval_manifest()
    assert on_disk == synth

    evaluated = evaluate_skill_trigger_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in ste.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-verified"]["verdict"] == "routing_verified_complete"
    assert by_id["run-a-complete-verified"]["promotion_eligible"] is True
    assert by_id["run-a-complete-verified"]["denominator"]["near_miss_abstained_count"] == 1

    assert by_id["run-b-complete-boundary-floor"]["verdict"] == "routing_verified_complete"
    assert by_id["run-b-complete-boundary-floor"]["promotion_eligible"] is True

    assert by_id["run-c-partial-near-miss-fp"]["verdict"] == "partial_routing_gaps"
    assert by_id["run-c-partial-near-miss-fp"]["denominator"]["near_miss_false_trigger_count"] == 1

    assert by_id["run-d-partial-below-interval"]["verdict"] == "partial_routing_gaps"
    assert by_id["run-d-partial-below-interval"]["promotion_eligible"] is False

    assert by_id["run-e-unknown-inventory-mismatch"]["verdict"] == "unknown_incomplete"
    assert by_id["run-e-unknown-inventory-mismatch"]["unmeasured_skill_ids"] == ["skill-alpha"]

    assert by_id["run-f-unknown-out-of-inventory-shape"]["verdict"] == "unknown_incomplete"
    assert by_id["run-f-unknown-out-of-inventory-shape"]["denominator"]["out_of_inventory_case_count"] == 1
    assert by_id["run-f-unknown-out-of-inventory-shape"]["denominator"]["undeclared_shape_case_count"] == 1

    assert by_id["run-g-blocked-leakage-and-near-tie"]["verdict"] == "blocked_routing_violation"
    assert "case_leakage_refused" in by_id["run-g-blocked-leakage-and-near-tie"]["refusals"]
    assert "near_tie_routed_refused" in by_id["run-g-blocked-leakage-and-near-tie"]["refusals"]

    assert by_id["run-h-blocked-label-and-fleet-unmeasured"]["verdict"] == "blocked_routing_violation"
    assert "fleet_unmeasured_allowance_exceeded_refused" in by_id["run-h-blocked-label-and-fleet-unmeasured"]["refusals"]
    assert "ghost_matched_cue_refused" in by_id["run-h-blocked-label-and-fleet-unmeasured"]["refusals"]
    assert "label_contradicts_shape_refused" in by_id["run-h-blocked-label-and-fleet-unmeasured"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("skill_trigger_eval:run-a-complete-verified", "ste_verdict", "routing_verified_complete") in triples
    assert ("skill_trigger_eval:run-e-unknown-inventory-mismatch", "ste_unmeasured_skill", "skill-alpha") in triples
    assert ("skill_trigger_eval:run-g-blocked-leakage-and-near-tie", "ste_refusal", "case_leakage_refused") in triples
    assert ("skill_trigger_eval:run-a-complete-verified", "ste_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_skill_trigger_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-verified"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is True
    assert by_id["run-c-partial-near-miss-fp"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is False
    assert by_id["run-g-blocked-leakage-and-near-tie"]["surfaces"]["portal_hub"]["has_routing_block"] is True
    assert by_id["run-a-complete-verified"]["surfaces"]["model_gateway"]["safe_to_claim_routing_verified"] is True
    assert by_id["run-e-unknown-inventory-mismatch"]["surfaces"]["model_gateway"]["must_disclose_unmeasured_or_abstention"] is True
    assert by_id["run-f-unknown-out-of-inventory-shape"]["surfaces"]["model_gateway"]["must_disclose_unmeasured_or_abstention"] is True
    assert by_id["run-g-blocked-leakage-and-near-tie"]["surfaces"]["policy_compile"]["leakage_case_count"] >= 1
    assert by_id["run-g-blocked-leakage-and-near-tie"]["surfaces"]["policy_compile"]["near_tie_routed_count"] == 1
    assert by_id["run-h-blocked-label-and-fleet-unmeasured"]["surfaces"]["policy_compile"]["ghost_cue_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_llm_trigger_probe"
    with pytest.raises(ste.SkillTriggerEvalFailure, match="unsupported_surface"):
        evaluate_skill_trigger_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_routing"] = True
    with pytest.raises(ste.SkillTriggerEvalFailure, match="unknown_key"):
        evaluate_skill_trigger_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "skill-trigger-eval", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-SkillTriggerEval-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_skill_trigger_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"allow_leakage": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "skill-trigger-eval", str(bad_path), "--detail", "summary"],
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
    assert val["recipe_id"] == "skill_trigger_eval_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-skill-trigger-eval-manifest-json")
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
    for name in ste.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
