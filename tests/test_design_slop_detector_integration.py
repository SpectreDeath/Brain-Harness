"""Integration tests for Skills2 #5 design slop detector across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import design_slop_detector as dsd  # noqa: E402
from _compose.design_slop_detector_synth import make_design_slop_manifest  # noqa: E402
from portal_core.design_slop_detector import (  # noqa: E402
    evaluate_design_slop_manifest,
    run_design_slop_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "design_slop_detector_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "design_slop_detector_kg_chain.json"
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
    synth = make_design_slop_manifest()
    assert on_disk == synth

    evaluated = evaluate_design_slop_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["rule_catalog_count"] == len(dsd.SLOP_RULES) == 62
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in dsd.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-clean"]["verdict"] == "complete_clean_verified"
    assert by_id["run-a-complete-clean"]["promotion_eligible"] is True
    assert by_id["run-a-complete-clean"]["claim_blocked"] is False

    assert by_id["run-b-partial-slop-tells"]["verdict"] == "partial_slop_gaps"
    assert by_id["run-b-partial-slop-tells"]["denominator"]["p1_count"] == 2

    assert by_id["run-c-partial-override-conflict"]["verdict"] == "partial_slop_gaps"
    assert by_id["run-c-partial-override-conflict"]["denominator"]["override_conflict_count"] == 2

    assert by_id["run-d-partial-move-regressed"]["verdict"] == "partial_slop_gaps"
    assert by_id["run-d-partial-move-regressed"]["denominator"]["move_regressed_count"] == 1

    assert by_id["run-e-unknown-unscanned-surface"]["verdict"] == "unknown_incomplete"
    assert by_id["run-e-unknown-unscanned-surface"]["denominator"]["unscanned_surface_count"] == 1
    assert by_id["run-e-unknown-unscanned-surface"]["denominator"]["anti_pattern_unscanned_surface_count"] == 1

    assert by_id["run-f-unknown-missing-master"]["verdict"] == "unknown_incomplete"
    assert by_id["run-f-unknown-missing-master"]["report"]["missing_global_context_kinds"] == ["MASTER.md"]

    assert by_id["run-g-blocked-a11y-override-widened"]["verdict"] == "blocked_design_violation"
    assert "page_override_widens_a11y_floor_refused" in by_id["run-g-blocked-a11y-override-widened"]["refusals"]
    assert by_id["run-g-blocked-a11y-override-widened"]["denominator"]["clean_verified_surface_count"] == 0

    assert by_id["run-h-blocked-taste-label-and-p0-downgrade"]["verdict"] == "blocked_design_violation"
    assert "severity_downgrade_refused" in by_id["run-h-blocked-taste-label-and-p0-downgrade"]["refusals"]
    assert "taste_label_contradicts_shape_refused" in by_id["run-h-blocked-taste-label-and-p0-downgrade"]["refusals"]
    assert by_id["run-h-blocked-taste-label-and-p0-downgrade"]["denominator"]["p0_count"] == 1

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("design_slop:run-a-complete-clean", "dsd_verdict", "complete_clean_verified") in triples
    assert ("design_slop:run-b-partial-slop-tells", "dsd_p1_count", "2") in triples
    assert ("design_slop:run-c-partial-override-conflict", "dsd_override_conflict_count", "2") in triples
    assert ("design_slop:run-e-unknown-unscanned-surface", "dsd_unscanned_surface_count", "1") in triples
    assert ("design_slop:run-g-blocked-a11y-override-widened", "dsd_refusal", "page_override_widens_a11y_floor_refused") in triples
    assert ("design_slop:run-h-blocked-taste-label-and-p0-downgrade", "dsd_p0_count", "1") in triples
    assert ("design_slop:run-a-complete-clean", "dsd_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_design_slop_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-clean"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is True
    assert by_id["run-b-partial-slop-tells"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is False
    assert by_id["run-g-blocked-a11y-override-widened"]["surfaces"]["portal_hub"]["has_design_block"] is True
    assert by_id["run-a-complete-clean"]["surfaces"]["model_gateway"]["safe_to_claim_clean"] is True
    assert by_id["run-c-partial-override-conflict"]["surfaces"]["model_gateway"]["must_disclose_slop_or_overrides"] is True
    assert by_id["run-b-partial-slop-tells"]["surfaces"]["policy_compile"]["p1_count"] == 2
    assert by_id["run-e-unknown-unscanned-surface"]["surfaces"]["policy_compile"]["unscanned_surface_count"] == 1
    assert by_id["run-g-blocked-a11y-override-widened"]["surfaces"]["policy_compile"]["a11y_override_widening_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_browser_dom_probe"
    with pytest.raises(dsd.DesignSlopFailure, match="unsupported_surface"):
        evaluate_design_slop_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_taste"] = True
    with pytest.raises(dsd.DesignSlopFailure, match="unknown_key"):
        evaluate_design_slop_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "design-slop-detector", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-DesignSlopDetector-1"
    assert out["case_count"] == 8
    assert out["rule_catalog_count"] == 62
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_design_slop_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"allow_page_override_a11y_widening": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "design-slop-detector", str(bad_path), "--detail", "summary"],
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
    assert val["recipe_id"] == "design_slop_detector_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-design-slop-detector-manifest-json")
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
    for name in dsd.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
