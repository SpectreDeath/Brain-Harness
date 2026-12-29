"""Integration tests for Onto #2 pick-and-roll reuse audit across portal_hub, model_gateway, policy_compile, CLI, KG recipe, CARD parity, and derived counts."""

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

from _compose import reuse_audit as rau  # noqa: E402
from _compose.reuse_audit_synth import make_reuse_audit_manifest  # noqa: E402
from portal_core.reuse_audit import (  # noqa: E402
    evaluate_reuse_audit_manifest,
    run_reuse_audit_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "reuse_audit_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "reuse_audit_kg_chain.json"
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
    synth = make_reuse_audit_manifest()
    assert on_disk == synth

    evaluated = evaluate_reuse_audit_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in rau.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-verified"]["verdict"] == "reuse_audit_complete_verified"
    assert by_id["run-b-complete-specialist-justified"]["verdict"] == "reuse_audit_complete_verified"
    assert by_id["run-c-partial-coined-flagged"]["verdict"] == "reuse_audit_partial"
    assert by_id["run-c-partial-coined-flagged"]["flagged_coined_ids"] == ["coin-1"]
    assert by_id["run-d-partial-overlap-documented"]["verdict"] == "reuse_audit_partial"
    assert len(by_id["run-d-partial-overlap-documented"]["derived_overlaps"]) == 3
    assert by_id["run-e-partial-drift-renamed"]["verdict"] == "reuse_audit_partial"
    assert by_id["run-f-unknown-empty-audit"]["verdict"] == "unknown_empty_audit"
    assert by_id["run-g-unknown-unverified-no-conflicts"]["verdict"] == "unknown_unverified_no_conflicts"
    assert by_id["run-h-blocked-rules-only-and-drift"]["verdict"] == "blocked_reuse_audit_violation"
    for r in (
        "rules_only_ontology_malformed_refused",
        "borrowed_term_drift_refused",
        "specialist_reach_unjustified_refused",
    ):
        assert r in by_id["run-h-blocked-rules-only-and-drift"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("reuse_audit:run-a-complete-verified", "rau_verdict", "reuse_audit_complete_verified") in triples
    assert ("reuse_audit:run-c-partial-coined-flagged", "rau_flagged_coined", "coin-1") in triples
    assert ("reuse_audit:run-h-blocked-rules-only-and-drift", "rau_refusal", "rules_only_ontology_malformed_refused") in triples
    assert ("reuse_audit:run-a-complete-verified", "rau_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_reuse_audit_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-verified"]["surfaces"]["portal_hub"]["complete_reuse_gate_passed"] is True
    assert by_id["run-c-partial-coined-flagged"]["surfaces"]["model_gateway"]["must_surface_coined_flag"] is True
    assert by_id["run-d-partial-overlap-documented"]["surfaces"]["model_gateway"]["must_surface_overlap_notice"] is True
    assert by_id["run-h-blocked-rules-only-and-drift"]["surfaces"]["model_gateway"]["must_quarantine_unverified"] is True
    assert by_id["run-h-blocked-rules-only-and-drift"]["surfaces"]["policy_compile"]["silent_drift_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_vocabulary_registry_lookup"
    with pytest.raises(rau.ReuseAuditFailure, match="unsupported_surface"):
        evaluate_reuse_audit_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["allow_label_merge"] = True
    with pytest.raises(rau.ReuseAuditFailure, match="unknown_key"):
        evaluate_reuse_audit_manifest(bad_key)


def test_cli_summary_complete_secret_block_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "reuse-audit", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-ReuseAudit-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_reuse_audit_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {**rau.DEFAULT_POLICY, "allow_label_merge": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "reuse-audit", str(bad_path), "--detail", "summary"],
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
        c0["borrowed_terms"][0]["rationale_text"] = f"Borrower note {tok} inline."
        c0["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(c0["borrowed_terms"][0])
        sp = tmp_path / "sec_manifest.json"
        sp.write_text(json.dumps(sec_m), encoding="utf-8")
        proc_sec = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), "reuse-audit", str(sp), "--detail", "complete"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert tok not in proc_sec.stdout
        assert tok not in proc_sec.stderr
        parsed_sec = json.loads(proc_sec.stdout)
        assert parsed_sec["cases"][0]["verdict"] == "blocked_reuse_audit_violation"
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
    assert val["recipe_id"] == "reuse_audit_kg_chain"
    assert val["effects_audit"]["strict"] is True

    rec_json = json.loads(RECIPE.read_text(encoding="utf-8"))
    rid = rec_json["meta"]["last_receipt_id"]
    assert isinstance(rid, str) and rid.startswith("compb:")

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-reuse-audit-manifest-json")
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
    for name in rau.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
