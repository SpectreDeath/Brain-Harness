"""Integration tests for Synthadoc #5 adversarial warning demotion gate across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import adversarial_demotion_gate as adg  # noqa: E402
from _compose.adversarial_demotion_gate_synth import (  # noqa: E402
    make_adversarial_demotion_gate_manifest,
)
from portal_core.adversarial_demotion_gate import (  # noqa: E402
    evaluate_demotion_manifest,
    run_demotion_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "adversarial_demotion_gate_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "adversarial_demotion_gate_kg_chain.json"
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
    synth = make_adversarial_demotion_gate_manifest()
    assert on_disk == synth

    evaluated = evaluate_demotion_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in adg.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-clean-warning-free"]["verdict"] == "demotion_gate_clean_verified"
    assert by_id["run-a-clean-warning-free"]["warning_free"] is True
    assert by_id["run-a-clean-warning-free"]["denominator"]["draft_page_count"] == 1
    assert by_id["run-a-clean-warning-free"]["denominator"]["archived_page_count"] == 1
    assert by_id["run-a-clean-warning-free"]["denominator"]["pre_contradicted_page_count"] == 1

    assert by_id["run-b-demoted-preserved"]["verdict"] == "demotion_applied_verified"
    assert by_id["run-b-demoted-preserved"]["demoted_page_ids"] == ["page-2"]
    assert by_id["run-b-demoted-preserved"]["warning_free"] is False

    assert by_id["run-c-repromoted-evidence"]["verdict"] == "demotion_gate_clean_verified"
    assert by_id["run-c-repromoted-evidence"]["repromoted_page_ids"] == ["page-3"]

    assert by_id["run-d-partial-unaudited"]["verdict"] == "demotion_gate_partial"
    assert by_id["run-d-partial-unaudited"]["denominator"]["unaudited_eligible_page_count"] == 1

    assert by_id["run-e-gate-disabled-zero"]["verdict"] == "gate_disabled_declared"
    assert by_id["run-e-gate-disabled-zero"]["gate_disabled"] is True
    assert by_id["run-e-gate-disabled-zero"]["gate_status"] == "gate_disabled"

    assert by_id["run-f-unknown-claim-shape"]["verdict"] == "unknown_incomplete"
    assert by_id["run-f-unknown-claim-shape"]["denominator"]["undeclared_claim_shape_count"] >= 1

    assert by_id["run-g-blocked-self-review-dup"]["verdict"] == "blocked_demotion_violation"
    assert "author_self_review_refused" in by_id["run-g-blocked-self-review-dup"]["refusals"]
    assert "duplicate_semantic_warning_refused" in by_id["run-g-blocked-self-review-dup"]["refusals"]
    assert "label_contradicts_shape_refused" in by_id["run-g-blocked-self-review-dup"]["refusals"]

    assert by_id["run-h-blocked-threshold-repromote"]["verdict"] == "blocked_demotion_violation"
    assert "threshold_only_repromotion_refused" in by_id["run-h-blocked-threshold-repromote"]["refusals"]
    assert "demotion_deleted_or_lost_history_refused" in by_id["run-h-blocked-threshold-repromote"]["refusals"]
    assert "demotion_reason_missing_count_or_threshold_refused" in by_id["run-h-blocked-threshold-repromote"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("demotion_gate:run-a-clean-warning-free", "adg_verdict", "demotion_gate_clean_verified") in triples
    assert ("demotion_gate:run-e-gate-disabled-zero", "adg_gate_disabled", "true") in triples
    assert ("demotion_gate:run-e-gate-disabled-zero", "adg_gate_status", "gate_disabled") in triples
    assert ("demotion_gate:run-g-blocked-self-review-dup", "adg_refusal", "author_self_review_refused") in triples
    assert ("demotion_gate:run-a-clean-warning-free", "adg_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_demotion_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-clean-warning-free"]["surfaces"]["portal_hub"]["clean_corpus_gate_passed"] is True
    assert by_id["run-b-demoted-preserved"]["surfaces"]["portal_hub"]["demoted_page_count"] == 1
    assert by_id["run-e-gate-disabled-zero"]["surfaces"]["portal_hub"]["gate_disabled"] is True
    assert by_id["run-e-gate-disabled-zero"]["surfaces"]["model_gateway"]["must_quarantine_unverified"] is True
    assert by_id["run-g-blocked-self-review-dup"]["surfaces"]["policy_compile"]["self_review_warning_count"] == 1
    assert by_id["run-h-blocked-threshold-repromote"]["surfaces"]["policy_compile"]["history_loss_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_demotion_notifier"
    with pytest.raises(adg.DemotionGateFailure, match="unsupported_surface"):
        evaluate_demotion_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["skip_demotion_gate"] = True
    with pytest.raises(adg.DemotionGateFailure, match="unknown_key"):
        evaluate_demotion_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "adversarial-demotion-gate", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-AdversarialDemotionGate-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_demotion_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"warning_threshold": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "adversarial-demotion-gate", str(bad_path), "--detail", "summary"],
        capture_output=True,
        text=True,
    )
    assert proc_bad.returncode == 2
    err = json.loads(proc_bad.stderr)
    assert err["failure_kind"] == "type_error"


def test_recipe_validation_connection_binding_counts_and_card_parity() -> None:
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(RECIPE)],
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(proc.stdout)
    assert val["valid"] is True
    assert val["recipe_id"] == "adversarial_demotion_gate_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-adversarial-demotion-gate-manifest-json")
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
    for name in adg.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
