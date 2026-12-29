"""Integration tests for Synthadoc #1 claim-citation faithfulness audit across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import claim_citation_audit as cca  # noqa: E402
from _compose.claim_citation_audit_synth import make_claim_citation_audit_manifest  # noqa: E402
from portal_core.claim_citation_audit import (  # noqa: E402
    evaluate_claim_citation_manifest,
    run_claim_citation_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "claim_citation_audit_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "claim_citation_audit_kg_chain.json"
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
    synth = make_claim_citation_audit_manifest()
    assert on_disk == synth

    evaluated = evaluate_claim_citation_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in cca.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-faithful"]["verdict"] == "faithful_complete"
    assert by_id["run-a-complete-faithful"]["promotion_eligible"] is True
    assert by_id["run-a-complete-faithful"]["denominator"]["supported_count"] == 2

    assert by_id["run-b-complete-force-reaudit"]["verdict"] == "faithful_complete"
    assert by_id["run-b-complete-force-reaudit"]["denominator"]["force_reaudit_count"] == 1

    assert by_id["run-c-partial-drift-qualifier"]["verdict"] == "partial_drift"
    assert by_id["run-c-partial-drift-qualifier"]["denominator"]["drift_count"] == 1

    assert by_id["run-d-partial-drift-payload-version"]["verdict"] == "partial_drift"
    assert by_id["run-d-partial-drift-payload-version"]["denominator"]["payload_mismatch_claim_count"] == 1

    assert by_id["run-e-unknown-inventory-mismatch"]["verdict"] == "unknown_incomplete"
    assert by_id["run-e-unknown-inventory-mismatch"]["page_audits"][0]["inventory_mismatch"] is True

    assert by_id["run-f-unknown-stale-cache"]["verdict"] == "unknown_incomplete"
    assert by_id["run-f-unknown-stale-cache"]["denominator"]["stale_cache_count"] == 1

    assert by_id["run-g-blocked-unsupported-and-broken"]["verdict"] == "blocked_citation_violation"
    assert by_id["run-g-blocked-unsupported-and-broken"]["denominator"]["unsupported_count"] == 1
    assert by_id["run-g-blocked-unsupported-and-broken"]["denominator"]["broken_citation_count"] == 1

    assert by_id["run-h-blocked-uncited-and-nonblind"]["verdict"] == "blocked_citation_violation"
    assert by_id["run-h-blocked-uncited-and-nonblind"]["denominator"]["uncited_count"] == 1
    assert by_id["run-h-blocked-uncited-and-nonblind"]["denominator"]["non_blind_auditor_count"] == 1
    assert "auditor_not_blind_refused" in by_id["run-h-blocked-uncited-and-nonblind"]["refusals"]
    assert "label_contradicts_shape_refused" in by_id["run-h-blocked-uncited-and-nonblind"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("claim_citation_audit:run-a-complete-faithful", "cca_verdict", "faithful_complete") in triples
    assert ("claim_citation_audit:run-c-partial-drift-qualifier", "cca_drift_count", "1") in triples
    assert ("claim_citation_audit:run-h-blocked-uncited-and-nonblind", "cca_refusal", "auditor_not_blind_refused") in triples
    assert ("claim_citation_audit:run-a-complete-faithful", "cca_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_claim_citation_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-faithful"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is True
    assert by_id["run-c-partial-drift-qualifier"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is False
    assert by_id["run-g-blocked-unsupported-and-broken"]["surfaces"]["portal_hub"]["has_citation_block"] is True
    assert by_id["run-a-complete-faithful"]["surfaces"]["model_gateway"]["safe_to_claim_faithful"] is True
    assert by_id["run-c-partial-drift-qualifier"]["surfaces"]["model_gateway"]["must_disclose_drift_or_gap"] is True
    assert by_id["run-f-unknown-stale-cache"]["surfaces"]["policy_compile"]["stale_cache_count"] == 1
    assert by_id["run-h-blocked-uncited-and-nonblind"]["surfaces"]["policy_compile"]["non_blind_auditor_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_llm_faithfulness_judge"
    with pytest.raises(cca.ClaimCitationAuditFailure, match="unsupported_surface"):
        evaluate_claim_citation_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_citations"] = True
    with pytest.raises(cca.ClaimCitationAuditFailure, match="unknown_key"):
        evaluate_claim_citation_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "claim-citation-audit", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-ClaimCitationAudit-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_claim_citation_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"allow_stale_cache_reuse": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "claim-citation-audit", str(bad_path), "--detail", "summary"],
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
    assert val["recipe_id"] == "claim_citation_audit_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-claim-citation-audit-manifest-json")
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
    for name in cca.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
