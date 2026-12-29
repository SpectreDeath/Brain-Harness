"""Integration tests for Synthadoc #3 contradiction resolver across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import contradiction_resolver as cr  # noqa: E402
from _compose.contradiction_resolver_synth import make_contradiction_resolver_manifest  # noqa: E402
from portal_core.contradiction_resolver import (  # noqa: E402
    evaluate_contradiction_resolver_manifest,
    run_contradiction_resolver_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "contradiction_resolver_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "contradiction_resolver_kg_chain.json"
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
    synth = make_contradiction_resolver_manifest()
    assert on_disk == synth

    evaluated = evaluate_contradiction_resolver_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in cr.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-resolved"]["verdict"] == "resolution_complete_verified"
    assert by_id["run-a-complete-resolved"]["promotion_eligible"] is True

    assert by_id["run-b-complete-section-merge"]["verdict"] == "resolution_complete_verified"
    assert by_id["run-b-complete-section-merge"]["conflict_audits"][0]["duplicate_section_merged"] is True

    assert by_id["run-c-partial-skipped-block"]["verdict"] == "resolution_partial"
    assert by_id["run-c-partial-skipped-block"]["unresolved_block_ids"] == ["page-3:blk-2"]

    assert by_id["run-d-partial-relint-exhausted"]["verdict"] == "resolution_partial"
    assert by_id["run-d-partial-relint-exhausted"]["conflict_audits"][0]["status"] == "escalated"

    assert by_id["run-e-partial-human-active-flagged"]["verdict"] == "resolution_partial"
    assert by_id["run-e-partial-human-active-flagged"]["conflict_audits"][0]["status"] == "flagged_human_review"

    assert by_id["run-f-unknown-missing-approval"]["verdict"] == "unknown_incomplete"

    assert by_id["run-g-blocked-loss-heading-overwrite"]["verdict"] == "blocked_resolution_violation"
    assert "auto_overwrite_human_active_refused" in by_id["run-g-blocked-loss-heading-overwrite"]["refusals"]
    assert "sentence_loss_refused" in by_id["run-g-blocked-loss-heading-overwrite"]["refusals"]
    assert "heading_mutation_refused" in by_id["run-g-blocked-loss-heading-overwrite"]["refusals"]

    assert by_id["run-h-blocked-flip-force-promote"]["verdict"] == "blocked_resolution_violation"
    assert "approval_scope_mismatch_refused" in by_id["run-h-blocked-flip-force-promote"]["refusals"]
    assert "force_promote_on_failed_relint_refused" in by_id["run-h-blocked-flip-force-promote"]["refusals"]
    assert "negated_reason_or_evidence_refused" in by_id["run-h-blocked-flip-force-promote"]["refusals"]
    assert "label_contradicts_shape_refused" in by_id["run-h-blocked-flip-force-promote"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("contradiction_resolver:run-a-complete-resolved", "cr_verdict", "resolution_complete_verified") in triples
    assert ("contradiction_resolver:run-c-partial-skipped-block", "cr_skipped_block_count", "1") in triples
    assert ("contradiction_resolver:run-g-blocked-loss-heading-overwrite", "cr_refusal", "sentence_loss_refused") in triples
    assert ("contradiction_resolver:run-a-complete-resolved", "cr_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_contradiction_resolver_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-resolved"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is True
    assert by_id["run-c-partial-skipped-block"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is False
    assert by_id["run-g-blocked-loss-heading-overwrite"]["surfaces"]["portal_hub"]["has_resolution_block"] is True
    assert by_id["run-a-complete-resolved"]["surfaces"]["model_gateway"]["safe_to_retrieve_resolved"] is True
    assert by_id["run-c-partial-skipped-block"]["surfaces"]["model_gateway"]["must_exclude_unresolved"] is True
    assert by_id["run-h-blocked-flip-force-promote"]["surfaces"]["policy_compile"]["approval_mismatch_count"] == 1
    assert by_id["run-h-blocked-flip-force-promote"]["surfaces"]["policy_compile"]["force_promote_blocked_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_llm_contradiction_editor"
    with pytest.raises(cr.ContradictionResolverFailure, match="unsupported_surface"):
        evaluate_contradiction_resolver_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_resolution"] = True
    with pytest.raises(cr.ContradictionResolverFailure, match="unknown_key"):
        evaluate_contradiction_resolver_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "contradiction-resolver", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-ContradictionResolver-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_contradiction_resolver_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"allow_sentence_loss": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "contradiction-resolver", str(bad_path), "--detail", "summary"],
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
    assert val["recipe_id"] == "contradiction_resolver_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-contradiction-resolver-manifest-json")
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
    for name in cr.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
