"""Integration tests for Medallion #4 idempotent merge across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import idempotent_merge as idm  # noqa: E402
from _compose.idempotent_merge_synth import make_idempotent_merge_manifest  # noqa: E402
from portal_core.idempotent_merge import (  # noqa: E402
    evaluate_idempotent_merge_manifest,
    run_idempotent_merge_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "idempotent_merge_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "idempotent_merge_kg_chain.json"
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
    synth = make_idempotent_merge_manifest()
    assert on_disk == synth

    evaluated = evaluate_idempotent_merge_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_connectors_executed"] is False
    assert evaluated["hash_is_change_detection_not_identity_proof"] is True
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in idm.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-applied-complete"]["verdict"] == "merge_applied_verified"
    assert by_id["run-a-applied-complete"]["claim_blocked"] is False
    assert by_id["run-a-applied-complete"]["no_new_snapshot"] is False
    assert by_id["run-a-applied-complete"]["denominator"]["inserted_count"] == 1
    assert by_id["run-a-applied-complete"]["denominator"]["updated_count"] == 1
    assert by_id["run-a-applied-complete"]["denominator"]["unchanged_count"] == 1
    assert by_id["run-a-applied-complete"]["denominator"]["deleted_count"] == 1

    assert by_id["run-b-noop-exact-replay"]["verdict"] == "merge_no_op_verified"
    assert by_id["run-b-noop-exact-replay"]["replay_detected"] is True
    assert by_id["run-b-noop-exact-replay"]["no_new_snapshot"] is True
    assert by_id["run-b-noop-exact-replay"]["denominator"]["inserted_count"] == 0
    assert by_id["run-b-noop-exact-replay"]["denominator"]["updated_count"] == 0
    assert by_id["run-b-noop-exact-replay"]["target_digest_before"] == by_id["run-b-noop-exact-replay"]["target_digest_after"]

    assert by_id["run-c-partial-omitted-preserved"]["verdict"] == "merge_partial_incomplete"
    assert by_id["run-c-partial-omitted-preserved"]["denominator"]["omitted_target_keys_preserved_count"] == 2
    assert by_id["run-c-partial-omitted-preserved"]["denominator"]["deleted_count"] == 0

    assert by_id["run-d-unknown-missing-hash-scope"]["verdict"] == "unknown_incomplete"
    assert by_id["run-d-unknown-missing-hash-scope"]["denominator"]["missing_gate_count"] >= 1

    assert by_id["run-e-unknown-stale-fresh-label"]["verdict"] == "unknown_incomplete"
    assert by_id["run-e-unknown-stale-fresh-label"]["is_stale"] is True
    assert by_id["run-e-unknown-stale-fresh-label"]["contradictions"]

    assert by_id["run-f-blocked-mutated-replay"]["verdict"] == "blocked_merge_violation"
    assert "mutated_replay_conflict_refused" in by_id["run-f-blocked-mutated-replay"]["refusals"]

    assert by_id["run-g-blocked-subset-as-full-refresh"]["verdict"] == "blocked_merge_violation"
    assert "subset_as_full_refresh_refused" in by_id["run-g-blocked-subset-as-full-refresh"]["refusals"]

    assert by_id["run-h-blocked-hash-scope-omits-column"]["verdict"] == "blocked_merge_violation"
    assert "hash_scope_omits_changed_column_refused" in by_id["run-h-blocked-hash-scope-omits-column"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("idempotent_merge:run-a-applied-complete", "idm_verdict", "merge_applied_verified") in triples
    assert ("idempotent_merge:run-b-noop-exact-replay", "idm_no_new_snapshot", "true") in triples
    assert ("idempotent_merge:run-c-partial-omitted-preserved", "idm_omitted_target_keys_preserved_count", "2") in triples
    assert ("idempotent_merge:run-f-blocked-mutated-replay", "idm_refusal", "mutated_replay_conflict_refused") in triples
    assert ("idempotent_merge:run-e-unknown-stale-fresh-label", "idm_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_idempotent_merge_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-applied-complete"]["surfaces"]["portal_hub"]["snapshot_committed"] is True
    assert by_id["run-b-noop-exact-replay"]["surfaces"]["portal_hub"]["safe_noop_replay"] is True
    assert by_id["run-a-applied-complete"]["surfaces"]["model_gateway"]["context_safe_for_merged_answer"] is True
    assert by_id["run-c-partial-omitted-preserved"]["surfaces"]["model_gateway"]["context_safe_for_merged_answer"] is False
    assert by_id["run-f-blocked-mutated-replay"]["surfaces"]["policy_compile"]["conflict_count"] == 1
    assert by_id["run-h-blocked-hash-scope-omits-column"]["surfaces"]["policy_compile"]["omitted_changed_column_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_delta_lake_merge"
    with pytest.raises(idm.IdempotentMergeFailure, match="unsupported_surface"):
        evaluate_idempotent_merge_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_all"] = True
    with pytest.raises(idm.IdempotentMergeFailure, match="unknown_key"):
        evaluate_idempotent_merge_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "idempotent-merge", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-IdempotentMerge-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_connectors_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_idempotent_merge_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"trust_label": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "idempotent-merge", str(bad_path), "--detail", "summary"],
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
    assert val["recipe_id"] == "idempotent_merge_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-idempotent-merge-manifest-json")
    actual_sha = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    assert entry["expected_sha256"] == actual_sha

    c1 = (_REPO_ROOT / "harness-portal-hub" / "CARD.md").read_bytes()
    c2 = (_REPO_ROOT / "cards" / "harness-portal-hub.md").read_bytes()
    assert c1 == c2
    for name in idm.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
