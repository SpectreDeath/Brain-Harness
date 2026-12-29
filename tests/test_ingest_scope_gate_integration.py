"""Integration tests for Synthadoc #6 ingest scope gate + truncation provenance across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import ingest_scope_gate as isg  # noqa: E402
from _compose.ingest_scope_gate_synth import (  # noqa: E402
    make_ingest_scope_gate_manifest,
)
from portal_core.ingest_scope_gate import (  # noqa: E402
    evaluate_ingest_scope_manifest,
    run_ingest_scope_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "ingest_scope_gate_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "ingest_scope_gate_kg_chain.json"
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
    synth = make_ingest_scope_gate_manifest()
    assert on_disk == synth

    evaluated = evaluate_ingest_scope_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in isg.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-verified"]["verdict"] == "ingest_scope_complete_verified"
    assert by_id["run-a-complete-verified"]["complete_eligible"] is True
    assert by_id["run-a-complete-verified"]["decision_counts"] == {"skip": 0, "create": 1, "update": 1, "flag": 0}

    assert by_id["run-b-skipped-and-flagged"]["verdict"] == "ingest_scope_flagged_verified"
    assert by_id["run-b-skipped-and-flagged"]["decision_counts"] == {"skip": 1, "create": 0, "update": 0, "flag": 1}
    assert by_id["run-b-skipped-and-flagged"]["skipped_sources"][0]["reason_class"] == "off_domain"
    assert by_id["run-b-skipped-and-flagged"]["flagged_sources"][0]["target_new_state"] == "contradicted"

    assert by_id["run-c-truncated-inherited"]["verdict"] == "ingest_scope_truncated_verified"
    assert by_id["run-c-truncated-inherited"]["truncation_present"] is True
    assert by_id["run-c-truncated-inherited"]["truncated_page_ids"] == ["page-c1"]
    assert by_id["run-c-truncated-inherited"]["truncated_claim_ids"] == ["claim-c1"]

    assert by_id["run-d-partial-undecided"]["verdict"] == "ingest_scope_partial"
    assert by_id["run-d-partial-undecided"]["denominator"]["undecided_source_count"] == 1

    assert by_id["run-e-unknown-missing-purpose"]["verdict"] == "unknown_incomplete"
    assert "missing_purpose_scope" in by_id["run-e-unknown-missing-purpose"]["reasons"]

    assert by_id["run-f-unknown-empty-sources"]["verdict"] == "unknown_incomplete"
    assert "empty_source_set_unknown" in by_id["run-f-unknown-empty-sources"]["reasons"]

    assert by_id["run-g-blocked-offdomain-conflict"]["verdict"] == "blocked_ingest_scope_violation"
    assert "off_domain_create_refused" in by_id["run-g-blocked-offdomain-conflict"]["refusals"]
    assert "conflict_overwrite_refused" in by_id["run-g-blocked-offdomain-conflict"]["refusals"]
    assert "update_missing_or_mismatched_prior_digest_refused" in by_id["run-g-blocked-offdomain-conflict"]["refusals"]

    assert by_id["run-h-blocked-truncation-dropped"]["verdict"] == "blocked_ingest_scope_violation"
    assert "truncation_dropped_refused" in by_id["run-h-blocked-truncation-dropped"]["refusals"]
    assert "completeness_on_truncated_lineage_refused" in by_id["run-h-blocked-truncation-dropped"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("ingest_scope_gate:run-a-complete-verified", "isg_verdict", "ingest_scope_complete_verified") in triples
    assert ("ingest_scope_gate:run-c-truncated-inherited", "isg_truncation_present", "true") in triples
    assert ("ingest_scope_gate:run-g-blocked-offdomain-conflict", "isg_refusal", "off_domain_create_refused") in triples
    assert ("ingest_scope_gate:run-a-complete-verified", "isg_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_ingest_scope_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-verified"]["surfaces"]["portal_hub"]["complete_ingest_gate_passed"] is True
    assert by_id["run-b-skipped-and-flagged"]["surfaces"]["portal_hub"]["skipped_source_count"] == 1
    assert by_id["run-b-skipped-and-flagged"]["surfaces"]["portal_hub"]["flagged_source_count"] == 1
    assert by_id["run-c-truncated-inherited"]["surfaces"]["model_gateway"]["must_mark_truncated_context"] is True
    assert by_id["run-c-truncated-inherited"]["surfaces"]["model_gateway"]["truncated_claim_ids"] == ["claim-c1"]
    assert by_id["run-g-blocked-offdomain-conflict"]["surfaces"]["policy_compile"]["off_domain_accepted_count"] == 1
    assert by_id["run-h-blocked-truncation-dropped"]["surfaces"]["policy_compile"]["truncation_dropped_count"] == 2

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_ingest_pipeline"
    with pytest.raises(isg.IngestScopeGateFailure, match="unsupported_surface"):
        evaluate_ingest_scope_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["skip_scope_gate"] = True
    with pytest.raises(isg.IngestScopeGateFailure, match="unknown_key"):
        evaluate_ingest_scope_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "ingest-scope-gate", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-IngestScopeGate-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_ingest_scope_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"size_cap": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "ingest-scope-gate", str(bad_path), "--detail", "summary"],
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
    assert val["recipe_id"] == "ingest_scope_gate_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-ingest-scope-gate-manifest-json")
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
    for name in isg.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
