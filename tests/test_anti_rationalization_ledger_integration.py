"""Integration tests for Skills2 #1 anti-rationalization ledger across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import anti_rationalization_ledger as arl  # noqa: E402
from _compose.anti_rationalization_ledger_synth import make_anti_rationalization_manifest  # noqa: E402
from portal_core.anti_rationalization_ledger import (  # noqa: E402
    evaluate_anti_rationalization_manifest,
    run_anti_rationalization_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "anti_rationalization_ledger_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "anti_rationalization_ledger_kg_chain.json"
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
    synth = make_anti_rationalization_manifest()
    assert on_disk == synth

    evaluated = evaluate_anti_rationalization_manifest(on_disk)
    assert evaluated["case_count"] == 9
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_hooks_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in arl.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-verified"]["verdict"] == "complete_verified"
    assert by_id["run-a-complete-verified"]["promotion_eligible"] is True
    assert by_id["run-a-complete-verified"]["claim_blocked"] is False

    assert by_id["run-b-partial-declared-skip"]["verdict"] == "partial_declared_skips"
    assert by_id["run-b-partial-declared-skip"]["promotion_eligible"] is False
    assert by_id["run-b-partial-declared-skip"]["denominator"]["declared_skip_count"] == 1
    assert by_id["run-b-partial-declared-skip"]["denominator"]["unique_required_step_count"] == 2

    assert by_id["run-c-partial-declared-skip-with-waiver"]["verdict"] == "partial_declared_skips"
    assert by_id["run-c-partial-declared-skip-with-waiver"]["promotion_eligible"] is False
    assert by_id["run-c-partial-declared-skip-with-waiver"]["denominator"]["waiver_claim_count"] == 1
    assert by_id["run-c-partial-declared-skip-with-waiver"]["red_flag_hits"] == []

    assert by_id["run-d-unknown-unlisted-excuse"]["verdict"] == "unknown_incomplete"
    assert by_id["run-d-unknown-unlisted-excuse"]["denominator"]["unknown_skip_count"] == 1

    assert by_id["run-e-blocked-excuse-only-skip"]["verdict"] == "blocked_rationalization"
    assert "excuse_only_skip_refused" in by_id["run-e-blocked-excuse-only-skip"]["refusals"]

    assert by_id["run-f-blocked-red-flag-in-rebuttal"]["verdict"] == "blocked_rationalization"
    assert "red_flag_in_rebuttal_refused" in by_id["run-f-blocked-red-flag-in-rebuttal"]["refusals"]

    assert by_id["run-g-blocked-unknown-excuse-waiver"]["verdict"] == "blocked_rationalization"
    assert "unknown_excuse_waiver_refused" in by_id["run-g-blocked-unknown-excuse-waiver"]["refusals"]

    assert by_id["run-h-blocked-subset-presented-whole"]["verdict"] == "blocked_rationalization"
    assert "subset_presented_whole_refused" in by_id["run-h-blocked-subset-presented-whole"]["refusals"]

    assert by_id["run-i-blocked-red-flag-in-excuse"]["verdict"] == "blocked_rationalization"
    assert "red_flag_in_excuse_refused" in by_id["run-i-blocked-red-flag-in-excuse"]["refusals"]
    assert "skip_for_now" in by_id["run-i-blocked-red-flag-in-excuse"]["red_flag_hits"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("anti_rationalization_ledger:run-a-complete-verified", "arl_verdict", "complete_verified") in triples
    assert ("anti_rationalization_ledger:run-b-partial-declared-skip", "arl_declared_skip_count", "1") in triples
    assert ("anti_rationalization_ledger:run-c-partial-declared-skip-with-waiver", "arl_promotion_eligible", "false") in triples
    assert ("anti_rationalization_ledger:run-d-unknown-unlisted-excuse", "arl_unknown_skip_count", "1") in triples
    assert ("anti_rationalization_ledger:run-e-blocked-excuse-only-skip", "arl_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_anti_rationalization_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-verified"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is True
    assert by_id["run-c-partial-declared-skip-with-waiver"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is False
    assert by_id["run-e-blocked-excuse-only-skip"]["surfaces"]["portal_hub"]["has_rationalization_block"] is True
    assert by_id["run-a-complete-verified"]["surfaces"]["model_gateway"]["safe_to_claim_complete"] is True
    assert by_id["run-b-partial-declared-skip"]["surfaces"]["model_gateway"]["safe_to_claim_complete"] is False
    assert by_id["run-b-partial-declared-skip"]["surfaces"]["model_gateway"]["must_disclose_skips_or_blocks"] is True
    assert by_id["run-b-partial-declared-skip"]["surfaces"]["policy_compile"]["declared_skip_count"] == 1
    assert by_id["run-d-unknown-unlisted-excuse"]["surfaces"]["policy_compile"]["unknown_skip_count"] == 1
    assert by_id["run-e-blocked-excuse-only-skip"]["surfaces"]["policy_compile"]["blocked_skip_count"] == 1
    assert by_id["run-c-partial-declared-skip-with-waiver"]["surfaces"]["policy_compile"]["waiver_claim_count"] == 1
    assert by_id["run-f-blocked-red-flag-in-rebuttal"]["surfaces"]["policy_compile"]["red_flag_count"] >= 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_agent_transcript_stream"
    with pytest.raises(arl.AntiRationalizationFailure, match="unsupported_surface"):
        evaluate_anti_rationalization_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_all"] = True
    with pytest.raises(arl.AntiRationalizationFailure, match="unknown_key"):
        evaluate_anti_rationalization_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "anti-rationalization-ledger", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-AntiRationalizationLedger-1"
    assert out["case_count"] == 9
    assert out["absence_claimable"] is False
    assert out["live_hooks_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_anti_rationalization_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"allow_waiver_upgrade": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "anti-rationalization-ledger", str(bad_path), "--detail", "summary"],
        capture_output=True,
        text=True,
    )
    assert proc_bad.returncode == 2
    err = json.loads(proc_bad.stderr)
    assert err["failure_kind"] == "policy_floor_violation"


def test_recipe_validation_connection_binding_counts_and_card_parity() -> None:
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(RECIPE)],
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(proc.stdout)
    assert val["valid"] is True
    assert val["recipe_id"] == "anti_rationalization_ledger_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-anti-rationalization-ledger-manifest-json")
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
    for name in arl.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
