"""Integration tests for Dasel #2 unified selector across portal_hub, model_gateway, policy_compile, CLI, KG recipe, CARD parity, and derived counts."""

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

from _compose import record_binding_guard as rbg  # noqa: E402
from _compose import unified_selector as us  # noqa: E402
from _compose.unified_selector_synth import make_unified_selector_manifest  # noqa: E402
from portal_core.unified_selector import (  # noqa: E402
    evaluate_us_manifest,
    run_us_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "unified_selector_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "unified_selector_kg_chain.json"
CARD_LOCAL = _REPO_ROOT / "harness-portal-hub" / "CARD.md"
CARD_MIRROR = _REPO_ROOT / "cards" / "harness-portal-hub.md"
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
    synth = make_unified_selector_manifest()
    assert on_disk == synth

    evaluated = evaluate_us_manifest(on_disk)
    assert evaluated["case_count"] == 7
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in us.DE_SCOPED_SURFACES}
    assert evaluated["de_scoped_formats"] == ["hcl", "kdl", "yaml"]

    by_id = {c["query_id"]: c for c in evaluated["cases"]}
    assert by_id["us-a-complete"]["verdict"] == "selector_complete_verified"
    assert by_id["us-a-complete"]["complete"] is True
    assert by_id["us-b-partial-buckets"]["verdict"] == "partial_selector_buckets"
    db = by_id["us-b-partial-buckets"]["denominator"]
    assert (db["documents_queried"], db["matched_count"], db["missing_count"], db["null_count"], db["empty_count"], db["wrong_type_count"]) == (5, 1, 1, 1, 1, 1)
    assert by_id["us-c-unknown-yaml"]["verdict"] == "unknown_unsupported_format"
    assert by_id["us-d-unknown-unsafe-selector"]["verdict"] == "unknown_unsupported_selector"
    assert by_id["us-e-unknown-unverified-empty"]["verdict"] == "unknown_unverified_empty_buckets"
    assert by_id["us-f-unknown-stale-digest"]["verdict"] == "unknown_stale_digest"
    assert by_id["us-g-blocked-reclassify"]["verdict"] == "blocked_selector_violation"
    assert "bucket_reclassification_refused" in by_id["us-g-blocked-reclassify"]["refusals"]

    actual_vcounts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_vcounts[c["verdict"]] = actual_vcounts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_vcounts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["verification_mode"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("us:us-a-complete", "us_verdict", "selector_complete_verified") in triples
    assert ("us:us-a-complete", "us_absence_claimable", "false") in triples
    assert ("us:us-b-partial-buckets", "us_missing_count", "1") in triples
    assert ("us:us-b-partial-buckets", "us_null_count", "1") in triples
    assert ("us:us-b-partial-buckets", "us_empty_count", "1") in triples


def test_wired_surfaces_and_descoped_surface_and_guard_universal() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_us_manifest(on_disk)
    by_id = {c["query_id"]: c for c in evaluated["cases"]}

    assert by_id["us-a-complete"]["surfaces"]["portal_hub"]["selector_complete_verified"] is True
    assert by_id["us-a-complete"]["surfaces"]["model_gateway"]["allow_selector_result_use"] is True
    assert by_id["us-a-complete"]["surfaces"]["policy_compile"]["compile_selector_clean"] is True
    assert by_id["us-c-unknown-yaml"]["surfaces"]["model_gateway"]["allow_selector_result_use"] is False
    assert by_id["us-g-blocked-reclassify"]["surfaces"]["policy_compile"]["compile_selector_clean"] is False

    bad_surf = copy.deepcopy(on_disk)
    bad_surf["cases"][0]["surface"] = "dasel_go_binary"
    with pytest.raises(us.UnifiedSelectorFailure, match="unsupported surface"):
        evaluate_us_manifest(bad_surf)

    bad_key = copy.deepcopy(on_disk)
    bad_key["allow_selector_eval"] = True
    with pytest.raises(us.UnifiedSelectorFailure, match="Unknown key"):
        evaluate_us_manifest(bad_key)

    assert rbg.UNRETROFITTED_DESCOPED_SURFACES == ()
    assert "unified_selector" in rbg.SURFACE_BINDING_CONTRACTS


def test_cli_summary_complete_recipe_and_card_parity() -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "unified-selector", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-UnifiedSelector-1"
    assert out["case_count"] == 7
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_us_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    # CARD both copies identical and mention Dasel #2 + de-scoped surfaces/formats + receipt.
    local_text = CARD_LOCAL.read_text(encoding="utf-8")
    mirror_text = CARD_MIRROR.read_text(encoding="utf-8")
    assert local_text == mirror_text
    assert "unified-selector" in local_text
    assert "live_selector_runtime" in local_text
    assert "yaml_hcl_kdl_parsers" in local_text

    # Recipe metadata matches fixture connection & receipt format.
    recipe = json.loads(RECIPE.read_text(encoding="utf-8"))
    assert recipe["recipe_id"] == "unified_selector_kg_chain"
    assert recipe["meta"]["last_receipt_id"].startswith("compb:")

    # Fixture SHA-256 matches connections.json binding (LF).
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-us-manifest-json")
    assert entry["expected_sha256"] == hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
