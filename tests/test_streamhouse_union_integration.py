"""Integration tests for Medallion #2 streamhouse union across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import streamhouse_union as shu  # noqa: E402
from _compose.streamhouse_union_synth import make_streamhouse_union_manifest  # noqa: E402
from portal_core.streamhouse_union import (  # noqa: E402
    evaluate_streamhouse_union_manifest,
    run_streamhouse_union_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "streamhouse_union_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "streamhouse_union_kg_chain.json"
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
    synth = make_streamhouse_union_manifest()
    assert on_disk == synth

    evaluated = evaluate_streamhouse_union_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_connectors_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in shu.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-in-lakehouse"]["verdict"] == "streamhouse_complete_verified"
    assert by_id["run-a-complete-in-lakehouse"]["claim_blocked"] is False
    assert by_id["run-a-complete-in-lakehouse"]["denominator"]["overlap_row_count"] == 2
    assert by_id["run-a-complete-in-lakehouse"]["denominator"]["union_row_count"] == 2

    assert by_id["run-b-partial-only-live-gap"]["verdict"] == "streamhouse_partial_incomplete"
    assert by_id["run-b-partial-only-live-gap"]["denominator"]["only_live_key_count"] == 1
    assert by_id["run-b-partial-only-live-gap"]["denominator"]["overlap_row_count"] == 1
    assert by_id["run-b-partial-only-live-gap"]["denominator"]["union_row_count"] == 2

    assert by_id["run-c-partial-lag-exceeded-fresh-label"]["verdict"] == "streamhouse_partial_incomplete"
    assert by_id["run-c-partial-lag-exceeded-fresh-label"]["is_stale"] is True
    assert by_id["run-c-partial-lag-exceeded-fresh-label"]["contradictions"]

    assert by_id["run-d-unknown-offset"]["verdict"] == "unknown_incomplete"
    assert by_id["run-d-unknown-offset"]["denominator"]["unknown_offset_count"] == 2

    assert by_id["run-e-unknown-retention-expired"]["verdict"] == "unknown_incomplete"
    assert by_id["run-e-unknown-retention-expired"]["denominator"]["retention_expired_range_count"] == 1
    assert by_id["run-e-unknown-retention-expired"]["denominator"]["historical_record_only_count"] == 1

    assert by_id["run-f-blocked-payload-conflict"]["verdict"] == "blocked_streamhouse_violation"
    assert "conflicting_payload_refused" in by_id["run-f-blocked-payload-conflict"]["refusals"]

    assert by_id["run-g-blocked-future-offset"]["verdict"] == "blocked_streamhouse_violation"
    assert "future_offset_refused" in by_id["run-g-blocked-future-offset"]["refusals"]

    assert by_id["run-h-blocked-subset-catalogwide"]["verdict"] == "blocked_streamhouse_violation"
    assert "subset_presented_as_all_sources" in by_id["run-h-blocked-subset-catalogwide"]["contradictions"]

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
    assert ("streamhouse_union:run-a-complete-in-lakehouse", "shu_verdict", "streamhouse_complete_verified") in triples
    assert ("streamhouse_union:run-b-partial-only-live-gap", "shu_only_live_key_count", "1") in triples
    assert ("streamhouse_union:run-e-unknown-retention-expired", "shu_historical_record_only_count", "1") in triples
    assert ("streamhouse_union:run-f-blocked-payload-conflict", "shu_refusal", "conflicting_payload_refused") in triples
    assert ("streamhouse_union:run-e-unknown-retention-expired", "shu_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_streamhouse_union_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-in-lakehouse"]["surfaces"]["model_gateway"]["context_safe_for_fresh_answer"] is True
    assert by_id["run-b-partial-only-live-gap"]["surfaces"]["model_gateway"]["context_safe_for_fresh_answer"] is False
    assert by_id["run-e-unknown-retention-expired"]["surfaces"]["portal_hub"]["retention_expired_ranges"] == ["src-stream-e:kr-01"]
    assert by_id["run-e-unknown-retention-expired"]["surfaces"]["portal_hub"]["historical_record_ranges"] == ["src-stream-e:kr-01"]
    assert by_id["run-c-partial-lag-exceeded-fresh-label"]["surfaces"]["portal_hub"]["lag_exceeded_ranges"] == ["src-stream-c:kr-01"]
    assert by_id["run-f-blocked-payload-conflict"]["surfaces"]["policy_compile"]["conflict_count"] == 1
    assert by_id["run-g-blocked-future-offset"]["surfaces"]["policy_compile"]["future_offset_count"] == 1

    # De-scoped live surface refused at manifest evaluation level.
    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_kafka_stream_consumer"
    with pytest.raises(shu.StreamhouseUnionFailure, match="unsupported_surface"):
        evaluate_streamhouse_union_manifest(bad)

    # Unknown key in manifest rejected.
    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_all"] = True
    with pytest.raises(shu.StreamhouseUnionFailure, match="unknown_key"):
        evaluate_streamhouse_union_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "streamhouse-union", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-StreamhouseUnion-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_connectors_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_streamhouse_union_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"trust_label": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "streamhouse-union", str(bad_path), "--detail", "summary"],
        capture_output=True,
        text=True,
    )
    assert proc_bad.returncode == 2
    err = json.loads(proc_bad.stderr)
    assert err["failure_kind"] == "policy_floor_violation"


def test_recipe_validation_connection_binding_and_card_parity() -> None:
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(RECIPE)],
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(proc.stdout)
    assert val["valid"] is True
    assert val["recipe_id"] == "streamhouse_union_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-streamhouse-union-manifest-json")
    actual_sha = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    assert entry["expected_sha256"] == actual_sha

    c1 = (_REPO_ROOT / "harness-portal-hub" / "CARD.md").read_bytes()
    c2 = (_REPO_ROOT / "cards" / "harness-portal-hub.md").read_bytes()
    assert c1 == c2
    for name in shu.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
