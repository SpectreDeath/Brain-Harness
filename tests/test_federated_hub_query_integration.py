"""Integration tests for Medallion #1 federated hub query honesty across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import federated_hub_query as fhq  # noqa: E402
from _compose.federated_hub_query_synth import make_federated_hub_query_manifest  # noqa: E402
from portal_core.federated_hub_query import (  # noqa: E402
    evaluate_federated_hub_query_manifest,
    run_federated_hub_query_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "federated_hub_query_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "federated_hub_query_kg_chain.json"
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
    synth = make_federated_hub_query_manifest()
    assert on_disk == synth

    evaluated = evaluate_federated_hub_query_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_connectors_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in fhq.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-federated"]["verdict"] == "federated_complete_verified"
    assert by_id["run-a-complete-federated"]["claim_blocked"] is False
    assert by_id["run-a-complete-federated"]["denominator"]["ok_source_count"] == 3

    assert by_id["run-b-partial-dead-empty"]["verdict"] == "federated_partial_incomplete"
    assert by_id["run-b-partial-dead-empty"]["claim_blocked"] is True
    assert by_id["run-b-partial-dead-empty"]["denominator"]["unreachable_source_count"] == 1
    assert by_id["run-b-partial-dead-empty"]["denominator"]["empty_failed_source_count"] == 1

    assert by_id["run-c-partial-stale-live-label"]["verdict"] == "federated_partial_incomplete"
    assert by_id["run-c-partial-stale-live-label"]["freshness_status"] == "mixed"
    assert by_id["run-c-partial-stale-live-label"]["contradictions"]

    assert by_id["run-d-unknown-missing-result"]["verdict"] == "unknown_incomplete"
    assert by_id["run-d-unknown-missing-result"]["denominator"]["missing_result_count"] == 1

    assert by_id["run-e-blocked-schema-drift"]["verdict"] == "blocked_federation_violation"
    assert "schema_drift_uncoerced" in by_id["run-e-blocked-schema-drift"]["refusals"]

    assert by_id["run-f-blocked-near-name-join"]["verdict"] == "blocked_federation_violation"
    assert "near_name_join_key_refused" in by_id["run-f-blocked-near-name-join"]["refusals"]

    assert by_id["run-g-blocked-copied-snapshot"]["verdict"] == "blocked_federation_violation"
    assert "copied_snapshot_refused" in by_id["run-g-blocked-copied-snapshot"]["refusals"]

    assert by_id["run-h-blocked-subset-unregistered"]["verdict"] == "blocked_federation_violation"
    assert by_id["run-h-blocked-subset-unregistered"]["all_catalog_sources_included"] is False
    assert "unregistered_source_refused" in by_id["run-h-blocked-subset-unregistered"]["refusals"]
    assert "subset_catalog_presented_as_all_sources" in by_id["run-h-blocked-subset-unregistered"]["contradictions"]

    # Counts derived from code match actual case records.
    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    # KG triples carry verbatim export_verification=source_rederived & absence_claimable=false.
    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("federated_hub_query:run-a-complete-federated", "fhq_verdict", "federated_complete_verified") in triples
    assert ("federated_hub_query:run-b-partial-dead-empty", "fhq_empty_failed_source_count", "1") in triples
    assert ("federated_hub_query:run-e-blocked-schema-drift", "fhq_refusal", "schema_drift_uncoerced") in triples
    assert ("federated_hub_query:run-b-partial-dead-empty", "fhq_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_federated_hub_query_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-federated"]["surfaces"]["model_gateway"]["context_safe_for_whole_answer"] is True
    assert by_id["run-b-partial-dead-empty"]["surfaces"]["model_gateway"]["context_safe_for_whole_answer"] is False
    assert by_id["run-b-partial-dead-empty"]["surfaces"]["portal_hub"]["empty_failed_source_ids"] == ["src-stream-b"]
    assert by_id["run-e-blocked-schema-drift"]["surfaces"]["portal_hub"]["schema_drift_source_ids"] == ["src-table-e"]
    assert by_id["run-f-blocked-near-name-join"]["surfaces"]["policy_compile"]["invalid_join_count"] == 1
    assert by_id["run-h-blocked-subset-unregistered"]["surfaces"]["policy_compile"]["unregistered_source_count"] == 1

    # De-scoped live surface refused at manifest evaluation level.
    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_presto_trino_coordinator"
    with pytest.raises(fhq.FederatedHubQueryFailure, match="unsupported_surface"):
        evaluate_federated_hub_query_manifest(bad)

    # Unknown key in manifest or case rejected.
    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_all"] = True
    with pytest.raises(fhq.FederatedHubQueryFailure, match="unknown_key"):
        evaluate_federated_hub_query_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "federated-hub-query", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-FederatedHubQuery-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_connectors_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_federated_hub_query_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"trust_label": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "federated-hub-query", str(bad_path), "--detail", "summary"],
        capture_output=True,
        text=True,
    )
    assert proc_bad.returncode == 2
    err = json.loads(proc_bad.stderr)
    assert err["failure_kind"] == "policy_floor_violation"


def test_recipe_validation_connection_binding_and_card_parity() -> None:
    # Recipe validates cleanly via compose_cli.py.
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(RECIPE)],
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(proc.stdout)
    assert val["valid"] is True
    assert val["recipe_id"] == "federated_hub_query_kg_chain"
    assert val["effects_audit"]["strict"] is True

    # Connection binding hash matches fixture on disk and counts are derived accurately.
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-federated-hub-query-manifest-json")
    actual_sha = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    assert entry["expected_sha256"] == actual_sha

    # Both CARD.md copies remain byte-identical.
    c1 = (_REPO_ROOT / "harness-portal-hub" / "CARD.md").read_bytes()
    c2 = (_REPO_ROOT / "cards" / "harness-portal-hub.md").read_bytes()
    assert c1 == c2
    for name in fhq.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
