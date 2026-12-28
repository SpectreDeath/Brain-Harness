"""Integration tests for Skills2 #3 reuse ladder audit across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import reuse_ladder_audit as rla  # noqa: E402
from _compose.reuse_ladder_audit_synth import make_reuse_ladder_manifest  # noqa: E402
from portal_core.reuse_ladder_audit import (  # noqa: E402
    evaluate_reuse_ladder_manifest,
    run_reuse_ladder_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "reuse_ladder_audit_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "reuse_ladder_audit_kg_chain.json"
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
    synth = make_reuse_ladder_manifest()
    assert on_disk == synth

    evaluated = evaluate_reuse_ladder_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_scanner_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in rla.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-minimal"]["verdict"] == "complete_minimal_verified"
    assert by_id["run-a-complete-minimal"]["promotion_eligible"] is True
    assert by_id["run-a-complete-minimal"]["claim_blocked"] is False

    assert by_id["run-b-partial-single-impl-abstraction"]["verdict"] == "partial_deferred_or_flagged"
    assert by_id["run-b-partial-single-impl-abstraction"]["denominator"]["single_impl_abstraction_count"] == 1

    assert by_id["run-c-partial-expired-shortcut-ceiling"]["verdict"] == "partial_deferred_or_flagged"
    assert by_id["run-c-partial-expired-shortcut-ceiling"]["denominator"]["expired_shortcut_count"] == 1

    assert by_id["run-d-partial-expired-shortcut-due"]["verdict"] == "partial_deferred_or_flagged"
    assert by_id["run-d-partial-expired-shortcut-due"]["denominator"]["expired_shortcut_count"] == 1

    assert by_id["run-e-unknown-incomplete-search"]["verdict"] == "unknown_incomplete"
    assert by_id["run-e-unknown-incomplete-search"]["denominator"]["incomplete_search_change_count"] == 1

    assert by_id["run-f-unknown-shortcut-current-missing"]["verdict"] == "unknown_incomplete"
    assert by_id["run-f-unknown-shortcut-current-missing"]["denominator"]["unknown_shortcut_count"] == 1

    assert by_id["run-g-blocked-non-cuttable-skipped"]["verdict"] == "blocked_ladder_violation"
    assert "non_cuttable_rung_skipped_refused" in by_id["run-g-blocked-non-cuttable-skipped"]["refusals"]
    assert by_id["run-g-blocked-non-cuttable-skipped"]["denominator"]["minimal_verified_change_count"] == 0

    assert by_id["run-h-blocked-subset-presented-whole"]["verdict"] == "blocked_ladder_violation"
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
    assert ("reuse_ladder:run-a-complete-minimal", "rla_verdict", "complete_minimal_verified") in triples
    assert ("reuse_ladder:run-b-partial-single-impl-abstraction", "rla_single_impl_abstraction_count", "1") in triples
    assert ("reuse_ladder:run-c-partial-expired-shortcut-ceiling", "rla_expired_shortcut_count", "1") in triples
    assert ("reuse_ladder:run-g-blocked-non-cuttable-skipped", "rla_non_cuttable_skip_count", "1") in triples
    assert ("reuse_ladder:run-a-complete-minimal", "rla_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_reuse_ladder_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-minimal"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is True
    assert by_id["run-b-partial-single-impl-abstraction"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is False
    assert by_id["run-g-blocked-non-cuttable-skipped"]["surfaces"]["portal_hub"]["has_ladder_block"] is True
    assert by_id["run-a-complete-minimal"]["surfaces"]["model_gateway"]["safe_to_claim_minimal"] is True
    assert by_id["run-c-partial-expired-shortcut-ceiling"]["surfaces"]["model_gateway"]["must_disclose_shortcuts_or_flags"] is True
    assert by_id["run-b-partial-single-impl-abstraction"]["surfaces"]["policy_compile"]["single_impl_abstraction_count"] == 1
    assert by_id["run-c-partial-expired-shortcut-ceiling"]["surfaces"]["policy_compile"]["expired_shortcut_count"] == 1
    assert by_id["run-g-blocked-non-cuttable-skipped"]["surfaces"]["policy_compile"]["non_cuttable_skip_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_git_diff_scanner"
    with pytest.raises(rla.ReuseLadderFailure, match="unsupported_surface"):
        evaluate_reuse_ladder_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_all"] = True
    with pytest.raises(rla.ReuseLadderFailure, match="unknown_key"):
        evaluate_reuse_ladder_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "reuse-ladder-audit", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-ReuseLadderAudit-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_scanner_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_reuse_ladder_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"allow_cut_non_cuttable": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "reuse-ladder-audit", str(bad_path), "--detail", "summary"],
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
    assert val["recipe_id"] == "reuse_ladder_audit_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-reuse-ladder-audit-manifest-json")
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
    for name in rla.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
