"""Integration tests for Dasel #1 cross-format conversion loss ledger across portal_hub, model_gateway, policy_compile, CLI, KG recipe, CARD parity, and derived counts."""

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

from _compose import conversion_loss_ledger as cll  # noqa: E402
from _compose.conversion_loss_ledger_synth import make_conversion_loss_ledger_manifest  # noqa: E402
from _compose import record_binding_guard as rbg  # noqa: E402
from portal_core.conversion_loss_ledger import (  # noqa: E402
    evaluate_cll_manifest,
    run_cll_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "conversion_loss_ledger_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "conversion_loss_ledger_kg_chain.json"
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
    synth = make_conversion_loss_ledger_manifest()
    assert on_disk == synth

    evaluated = evaluate_cll_manifest(on_disk)
    assert evaluated["case_count"] == 6
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in cll.DE_SCOPED_SURFACES}
    assert evaluated["de_scoped_formats"] == ["hcl", "kdl", "yaml"]

    by_id = {c["audit_id"]: c for c in evaluated["cases"]}
    assert by_id["cll-a-faithful"]["verdict"] == "conversion_complete_verified"
    assert by_id["cll-a-faithful"]["faithful"] is True
    assert by_id["cll-b-lossy-declared"]["verdict"] == "lossy_declared"
    assert by_id["cll-b-lossy-declared"]["faithful"] is False
    assert by_id["cll-c-unknown-yaml"]["verdict"] == "unknown_unsupported_format"
    assert by_id["cll-d-unknown-no-loss"]["verdict"] == "unknown_unverified_no_loss"
    assert by_id["cll-e-blocked-unrepresentable"]["verdict"] == "blocked_unrepresentable"
    assert by_id["cll-f-blocked-seamless-label"]["verdict"] == "blocked_conversion_violation"
    assert "seamless_label_contradicted_refused" in by_id["cll-f-blocked-seamless-label"]["refusals"]

    actual_vcounts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_vcounts[c["verdict"]] = actual_vcounts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_vcounts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["verification_mode"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("cll:cll-a-faithful", "cll_verdict", "conversion_complete_verified") in triples
    assert ("cll:cll-a-faithful", "cll_absence_claimable", "false") in triples
    assert ("cll:cll-a-faithful", "cll_seamless_claim_valid", "false") in triples
    assert ("cll:cll-b-lossy-declared", "cll_verdict", "lossy_declared") in triples


def test_wired_surfaces_and_descoped_surface_and_format_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_cll_manifest(on_disk)
    by_id = {c["audit_id"]: c for c in evaluated["cases"]}

    assert by_id["cll-a-faithful"]["surfaces"]["portal_hub"]["conversion_complete_verified"] is True
    assert by_id["cll-a-faithful"]["surfaces"]["model_gateway"]["allow_faithful_use"] is True
    assert by_id["cll-a-faithful"]["surfaces"]["policy_compile"]["compile_conversion_clean"] is True
    assert by_id["cll-c-unknown-yaml"]["surfaces"]["model_gateway"]["allow_faithful_use"] is False
    assert by_id["cll-f-blocked-seamless-label"]["surfaces"]["policy_compile"]["compile_conversion_clean"] is False

    bad_surf = copy.deepcopy(on_disk)
    bad_surf["cases"][0]["surface"] = "dasel_go_binary"
    with pytest.raises(cll.ConversionLossLedgerFailure, match="unsupported surface"):
        evaluate_cll_manifest(bad_surf)

    bad_key = copy.deepcopy(on_disk)
    bad_key["allow_seamless_label_override"] = True
    with pytest.raises(cll.ConversionLossLedgerFailure, match="Unknown key"):
        evaluate_cll_manifest(bad_key)

    # Every de-scoped non-onto *_complete_verified surface stays unguarded-rejected.
    for s in rbg.UNRETROFITTED_DESCOPED_SURFACES:
        v, findings = rbg.guard_complete_verdict(
            surface=s,
            candidate_verdict=f"{s}_complete_verified",
            complete_verdicts=frozenset({f"{s}_complete_verified"}),
            binding_result=None,
        )
        assert v == "unknown_incomplete" and findings


def test_cli_summary_complete_recipe_and_card_parity() -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "conversion-loss-ledger", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-ConversionLossLedger-1"
    assert out["case_count"] == 6
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_cll_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    # CARD both copies identical and mention Dasel #1 + de-scoped surfaces/formats + receipt.
    local_text = CARD_LOCAL.read_text(encoding="utf-8")
    mirror_text = CARD_MIRROR.read_text(encoding="utf-8")
    assert local_text == mirror_text
    assert "conversion-loss-ledger" in local_text
    assert "yaml_hcl_kdl_parsers" in local_text
    assert "dasel_go_binary" in local_text

    # Recipe metadata matches fixture connection & receipt format.
    recipe = json.loads(RECIPE.read_text(encoding="utf-8"))
    assert recipe["recipe_id"] == "conversion_loss_ledger_kg_chain"
    assert recipe["meta"]["last_receipt_id"].startswith("compb:")

    # Fixture SHA-256 matches connections.json binding (LF).
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-cll-manifest-json")
    assert entry["expected_sha256"] == hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
