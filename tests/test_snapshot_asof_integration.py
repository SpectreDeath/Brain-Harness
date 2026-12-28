"""Integration tests for Medallion #5 snapshot as-of across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import snapshot_asof as snp  # noqa: E402
from _compose.snapshot_asof_synth import make_snapshot_asof_manifest  # noqa: E402
from portal_core.snapshot_asof import (  # noqa: E402
    evaluate_snapshot_asof_manifest,
    run_snapshot_asof_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "snapshot_asof_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "snapshot_asof_kg_chain.json"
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
    synth = make_snapshot_asof_manifest()
    assert on_disk == synth

    evaluated = evaluate_snapshot_asof_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_connectors_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in snp.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-asof-same-instant-with-diff"]["verdict"] == "snapshot_asof_verified"
    assert by_id["run-a-asof-same-instant-with-diff"]["mixed_age_sources"] is False
    assert by_id["run-a-asof-same-instant-with-diff"]["diff_audit"]["added_count"] == 1
    assert by_id["run-a-asof-same-instant-with-diff"]["diff_audit"]["changed_count"] == 1

    assert by_id["run-b-asof-mixed-age-named"]["verdict"] == "snapshot_asof_verified"
    assert by_id["run-b-asof-mixed-age-named"]["mixed_age_sources"] is True
    assert by_id["run-b-asof-mixed-age-named"]["single_instant_consistent"] is False
    assert by_id["run-b-asof-mixed-age-named"]["age_spread_seconds"] == 900

    assert by_id["run-c-noop-write-no-new-snapshot"]["verdict"] == "snapshot_noop_verified"
    assert by_id["run-c-noop-write-no-new-snapshot"]["no_new_snapshot"] is True
    assert by_id["run-c-noop-write-no-new-snapshot"]["diff_audit"]["no_change_diff"] is True
    assert by_id["run-c-noop-write-no-new-snapshot"]["surfaces"]["portal_hub"]["noop_write_confirmed"] is True

    assert by_id["run-d-partial-source-total-mismatch"]["verdict"] == "snapshot_partial_incomplete"
    assert by_id["run-d-partial-source-total-mismatch"]["claim_blocked"] is True

    assert by_id["run-e-unknown-expired-snapshot"]["verdict"] == "unknown_incomplete"
    assert by_id["run-e-unknown-expired-snapshot"]["source_resolutions"][0]["resolution_status"] == "unknown_expired"
    assert by_id["run-e-unknown-expired-snapshot"]["source_resolutions"][0]["served_current_fallback"] is False

    assert by_id["run-f-blocked-mixed-age-single-instant"]["verdict"] == "blocked_snapshot_violation"
    assert "mixed_age_presented_as_single_instant_refused" in by_id["run-f-blocked-mixed-age-single-instant"]["refusals"]

    assert by_id["run-g-blocked-supplied-diff-mismatch"]["verdict"] == "blocked_snapshot_violation"
    assert "supplied_diff_disagrees_with_derived_refused" in by_id["run-g-blocked-supplied-diff-mismatch"]["refusals"]
    assert by_id["run-g-blocked-supplied-diff-mismatch"]["diff_audit"]["added_count"] == 1

    assert by_id["run-h-blocked-broken-parent-and-nochange-snap"]["verdict"] == "blocked_snapshot_violation"
    assert "broken_parent_chain_refused" in by_id["run-h-blocked-broken-parent-and-nochange-snap"]["refusals"]
    assert "no_change_snapshot_fabricated_refused" in by_id["run-h-blocked-broken-parent-and-nochange-snap"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("snapshot_asof:run-a-asof-same-instant-with-diff", "snp_verdict", "snapshot_asof_verified") in triples
    assert ("snapshot_asof:run-b-asof-mixed-age-named", "snp_mixed_age_sources", "true") in triples
    assert ("snapshot_asof:run-e-unknown-expired-snapshot:source:src-alpha", "snp_source_resolution_status", "unknown_expired") in triples
    assert ("snapshot_asof:run-g-blocked-supplied-diff-mismatch", "snp_diff_added_count", "1") in triples
    assert ("snapshot_asof:run-f-blocked-mixed-age-single-instant", "snp_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_snapshot_asof_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-asof-same-instant-with-diff"]["surfaces"]["portal_hub"]["asof_query_usable"] is True
    assert by_id["run-b-asof-mixed-age-named"]["surfaces"]["model_gateway"]["needs_mixed_age_caveat"] is True
    assert by_id["run-e-unknown-expired-snapshot"]["surfaces"]["model_gateway"]["context_safe_for_time_travel_answer"] is False
    assert by_id["run-g-blocked-supplied-diff-mismatch"]["surfaces"]["policy_compile"]["supplied_diff_mismatch_count"] == 1
    assert by_id["run-h-blocked-broken-parent-and-nochange-snap"]["surfaces"]["policy_compile"]["broken_parent_chain_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_iceberg_rest_catalog"
    with pytest.raises(snp.SnapshotAsOfFailure, match="unsupported_surface"):
        evaluate_snapshot_asof_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_all"] = True
    with pytest.raises(snp.SnapshotAsOfFailure, match="unknown_key"):
        evaluate_snapshot_asof_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "snapshot-asof", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-SnapshotAsOf-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_connectors_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_snapshot_asof_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"trust_label": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "snapshot-asof", str(bad_path), "--detail", "summary"],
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
    assert val["recipe_id"] == "snapshot_asof_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-snapshot-asof-manifest-json")
    actual_sha = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    assert entry["expected_sha256"] == actual_sha

    c1 = (_REPO_ROOT / "harness-portal-hub" / "CARD.md").read_bytes()
    c2 = (_REPO_ROOT / "cards" / "harness-portal-hub.md").read_bytes()
    assert c1 == c2
    for name in snp.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
