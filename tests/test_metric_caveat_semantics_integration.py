"""Integration tests for Medallion #7 metric caveat semantics across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import metric_caveat_semantics as mcs  # noqa: E402
from _compose.metric_caveat_semantics_synth import make_metric_caveat_manifest  # noqa: E402
from portal_core.metric_caveat_semantics import (  # noqa: E402
    evaluate_metric_caveat_manifest,
    run_metric_caveat_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "metric_caveat_semantics_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "metric_caveat_semantics_kg_chain.json"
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
    synth = make_metric_caveat_manifest()
    assert on_disk == synth

    evaluated = evaluate_metric_caveat_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_connectors_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in mcs.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-verified-caveated-at-floor"]["verdict"] == "metric_caveated_verified"
    assert by_id["run-a-verified-caveated-at-floor"]["claim_blocked"] is False
    assert by_id["run-a-verified-caveated-at-floor"]["observation_audits"][0]["effective_value"] == 8000
    assert len(by_id["run-a-verified-caveated-at-floor"]["observation_audits"][0]["attached_caveats"]) == 1

    assert by_id["run-b-honest-unknown-cause-nulled"]["verdict"] == "metric_nulled_honest"
    assert by_id["run-b-honest-unknown-cause-nulled"]["observation_audits"][0]["effective_value"] is None
    assert by_id["run-b-honest-unknown-cause-nulled"]["observation_audits"][0]["null_reason"] == "unknown_cause_share_exceeds_threshold"

    assert by_id["run-c-partial-regime-mismatch"]["verdict"] == "metric_partial_incomplete"
    assert by_id["run-c-partial-regime-mismatch"]["observation_audits"][0]["effective_value"] is None
    assert by_id["run-c-partial-regime-mismatch"]["denominator"]["regime_mismatch_count"] == 1

    assert by_id["run-d-unknown-missing-denominator"]["verdict"] == "unknown_incomplete"
    assert by_id["run-d-unknown-missing-denominator"]["observation_audits"][0]["effective_value"] is None

    assert by_id["run-e-blocked-caveat-stripped"]["verdict"] == "blocked_metric_violation"
    assert "caveat_stripped_refused" in by_id["run-e-blocked-caveat-stripped"]["refusals"]

    assert by_id["run-f-blocked-unknown-excluded-from-denom"]["verdict"] == "blocked_metric_violation"
    assert "unknown_excluded_from_denominator_refused" in by_id["run-f-blocked-unknown-excluded-from-denom"]["refusals"]

    assert by_id["run-g-blocked-known-subset-presented-whole"]["verdict"] == "blocked_metric_violation"
    assert "known_subset_presented_whole_refused" in by_id["run-g-blocked-known-subset-presented-whole"]["refusals"]

    assert by_id["run-h-blocked-definition-drift-merge"]["verdict"] == "blocked_metric_violation"
    assert "definition_drift_merge_refused" in by_id["run-h-blocked-definition-drift-merge"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("metric_caveat_semantics:run-a-verified-caveated-at-floor", "mcs_verdict", "metric_caveated_verified") in triples
    assert ("metric_caveat_semantics:run-b-honest-unknown-cause-nulled:obs:obs-b-null", "mcs_effective_value", "null") in triples
    assert ("metric_caveat_semantics:run-b-honest-unknown-cause-nulled:obs:obs-b-null", "mcs_null_reason", "unknown_cause_share_exceeds_threshold") in triples
    assert ("metric_caveat_semantics:run-e-blocked-caveat-stripped", "mcs_caveat_stripped_count", "2") in triples
    assert ("metric_caveat_semantics:run-f-blocked-unknown-excluded-from-denom", "mcs_unknown_excluded_count", "1") in triples
    assert ("metric_caveat_semantics:run-h-blocked-definition-drift-merge", "mcs_definition_drift_merge_count", "1") in triples
    assert ("metric_caveat_semantics:run-h-blocked-definition-drift-merge", "mcs_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_metric_caveat_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-verified-caveated-at-floor"]["surfaces"]["portal_hub"]["metrics_usable"] is True
    assert by_id["run-b-honest-unknown-cause-nulled"]["surfaces"]["portal_hub"]["nulled_honest"] is True
    assert by_id["run-b-honest-unknown-cause-nulled"]["surfaces"]["model_gateway"]["metric_safe_to_serve"] is True
    assert by_id["run-b-honest-unknown-cause-nulled"]["surfaces"]["model_gateway"]["must_state_null_reason"] is True
    assert by_id["run-e-blocked-caveat-stripped"]["surfaces"]["policy_compile"]["caveat_stripped_count"] >= 1
    assert by_id["run-f-blocked-unknown-excluded-from-denom"]["surfaces"]["policy_compile"]["unknown_excluded_count"] == 1
    assert by_id["run-g-blocked-known-subset-presented-whole"]["surfaces"]["policy_compile"]["known_subset_whole_count"] == 1
    assert by_id["run-h-blocked-definition-drift-merge"]["surfaces"]["policy_compile"]["definition_drift_merge_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_semantic_layer_catalog"
    with pytest.raises(mcs.MetricCaveatFailure, match="unsupported_surface"):
        evaluate_metric_caveat_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_all"] = True
    with pytest.raises(mcs.MetricCaveatFailure, match="unknown_key"):
        evaluate_metric_caveat_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "metric-caveat-semantics", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-MetricCaveatSemantics-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_connectors_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_metric_caveat_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"max_unknown_share_bps": 0}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "metric-caveat-semantics", str(bad_path), "--detail", "summary"],
        capture_output=True,
        text=True,
    )
    assert proc_bad.returncode == 2
    err = json.loads(proc_bad.stderr)
    assert err["failure_kind"] == "out_of_bounds"


def test_recipe_validation_connection_binding_and_card_parity() -> None:
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(RECIPE)],
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(proc.stdout)
    assert val["valid"] is True
    assert val["recipe_id"] == "metric_caveat_semantics_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-metric-caveat-semantics-manifest-json")
    actual_sha = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    assert entry["expected_sha256"] == actual_sha

    c1 = (_REPO_ROOT / "harness-portal-hub" / "CARD.md").read_bytes()
    c2 = (_REPO_ROOT / "cards" / "harness-portal-hub.md").read_bytes()
    assert c1 == c2
    for name in mcs.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
