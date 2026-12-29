"""Integration tests for Synthadoc #4 sensitive-data retraction across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import retraction_derived_copies as rdc  # noqa: E402
from _compose.retraction_derived_copies_synth import (  # noqa: E402
    SYNTH_CANARY_A,
    SYNTH_CANARY_B,
    make_retraction_derived_copies_manifest,
)
from portal_core.retraction_derived_copies import (  # noqa: E402
    evaluate_retraction_manifest,
    run_retraction_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "retraction_derived_copies_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "retraction_derived_copies_kg_chain.json"
CLI_SCRIPT = (
    _REPO_ROOT
    / "harness-portal-hub"
    / ".agents"
    / "skills"
    / "agora-mcp-workbench-architect"
    / "scripts"
    / "portal_cli.py"
)


def test_fixture_matches_synth_canary_safe_and_all_verdicts_honest() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    synth = make_retraction_derived_copies_manifest()
    assert on_disk == synth

    evaluated = evaluate_retraction_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in rdc.DE_SCOPED_SURFACES}

    # Canary strings must NEVER appear anywhere in evaluated report, projections, or KG triples!
    serialized = rdc.canonical_json(evaluated).lower()
    assert SYNTH_CANARY_A.lower() not in serialized
    assert SYNTH_CANARY_B.lower() not in serialized

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-full-backfill"]["verdict"] == "retraction_complete_verified"
    assert by_id["run-a-complete-full-backfill"]["promotion_eligible"] is True
    assert by_id["run-a-complete-full-backfill"]["denominator"]["backfill_covered_count"] == 1

    assert by_id["run-b-complete-incremental"]["verdict"] == "retraction_complete_verified"
    assert by_id["run-b-complete-incremental"]["denominator"]["unchanged_verified_page_count"] == 1

    assert by_id["run-c-dry-run-ready"]["verdict"] == "retraction_dry_run_ready"
    assert by_id["run-c-dry-run-ready"]["dry_run_only"] is True
    assert by_id["run-c-dry-run-ready"]["promotion_eligible"] is False

    assert by_id["run-d-partial-unredacted-remainder"]["verdict"] == "retraction_partial"
    assert "page-4-exp" in by_id["run-d-partial-unredacted-remainder"]["unredacted_copy_ids"]

    assert by_id["run-e-partial-backfill-pending"]["verdict"] == "retraction_partial"
    assert by_id["run-e-partial-backfill-pending"]["denominator"]["backfill_missing_count"] == 1

    assert by_id["run-f-unknown-watermark-gap"]["verdict"] == "unknown_incomplete"
    assert by_id["run-f-unknown-watermark-gap"]["full_scan_required"] is True

    assert by_id["run-g-blocked-residual-canary"]["verdict"] == "blocked_retraction_violation"
    assert "residual_match_detected_refused" in by_id["run-g-blocked-residual-canary"]["refusals"]
    assert "label_contradicts_shape_refused" in by_id["run-g-blocked-residual-canary"]["refusals"]

    assert by_id["run-h-blocked-dryrun-conf-negated"]["verdict"] == "blocked_retraction_violation"
    assert "dry_run_confirmation_cannot_apply_refused" in by_id["run-h-blocked-dryrun-conf-negated"]["refusals"]
    assert "negated_confirmation_refused" in by_id["run-h-blocked-dryrun-conf-negated"]["refusals"]
    assert "out_of_order_lifecycle_timestamp_refused" in by_id["run-h-blocked-dryrun-conf-negated"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("retraction:run-a-complete-full-backfill", "rdc_verdict", "retraction_complete_verified") in triples
    assert ("retraction:run-c-dry-run-ready", "rdc_dry_run_only", "true") in triples
    assert ("retraction:run-g-blocked-residual-canary", "rdc_refusal", "residual_match_detected_refused") in triples
    assert ("retraction:run-a-complete-full-backfill", "rdc_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_retraction_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-full-backfill"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is True
    assert by_id["run-c-dry-run-ready"]["surfaces"]["portal_hub"]["dry_run_only"] is True
    assert by_id["run-c-dry-run-ready"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is False
    assert by_id["run-g-blocked-residual-canary"]["surfaces"]["portal_hub"]["has_retraction_block"] is True
    assert by_id["run-a-complete-full-backfill"]["surfaces"]["model_gateway"]["safe_to_serve_derived_copies"] is True
    assert by_id["run-f-unknown-watermark-gap"]["surfaces"]["model_gateway"]["must_quarantine_derived_copies"] is True
    assert by_id["run-h-blocked-dryrun-conf-negated"]["surfaces"]["policy_compile"]["confirmation_mismatch_count"] >= 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_secret_scanner_daemon"
    with pytest.raises(rdc.RetractionFailure, match="unsupported_surface"):
        evaluate_retraction_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["skip_retraction_checks"] = True
    with pytest.raises(rdc.RetractionFailure, match="unknown_key"):
        evaluate_retraction_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "retraction-derived-copies", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-RetractionDerivedCopies-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_retraction_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"allow_secret_values_in_audit": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "retraction-derived-copies", str(bad_path), "--detail", "summary"],
        capture_output=True,
        text=True,
    )
    assert proc_bad.returncode == 2
    err = json.loads(proc_bad.stderr)
    assert err["failure_kind"] == "policy_weakened"


def test_recipe_validation_connection_binding_counts_and_card_parity() -> None:
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(RECIPE)],
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(proc.stdout)
    assert val["valid"] is True
    assert val["recipe_id"] == "retraction_derived_copies_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-retraction-derived-copies-manifest-json")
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
    for name in rdc.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
