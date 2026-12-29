"""Integration tests for Synthadoc #7 query decomposition + knowledge-gap honesty across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import query_gap_honesty as qgh  # noqa: E402
from _compose.query_gap_honesty_synth import (  # noqa: E402
    make_query_gap_honesty_manifest,
)
from portal_core.query_gap_honesty import (  # noqa: E402
    evaluate_query_gap_manifest,
    run_query_gap_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "query_gap_honesty_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "query_gap_honesty_kg_chain.json"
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
    synth = make_query_gap_honesty_manifest()
    assert on_disk == synth

    evaluated = evaluate_query_gap_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in qgh.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-verified"]["verdict"] == "query_gap_complete_verified"
    assert by_id["run-a-complete-verified"]["complete_eligible"] is True
    assert by_id["run-a-complete-verified"]["confidence_overall"] == "bounded_high"

    assert by_id["run-b-partial-thin-gap"]["verdict"] == "query_gap_partial"
    assert by_id["run-b-partial-thin-gap"]["gap_present"] is True
    assert by_id["run-b-partial-thin-gap"]["gap_sub_question_ids"] == ["subq-2"]

    assert by_id["run-c-partial-unreachable-peer"]["verdict"] == "query_gap_partial"
    assert by_id["run-c-partial-unreachable-peer"]["unreachable_present"] is True
    assert by_id["run-c-partial-unreachable-peer"]["unreachable_source_ids"] == ["peer-2"]

    assert by_id["run-d-unknown-gap-all-thin"]["verdict"] == "unknown_gap"
    assert by_id["run-d-unknown-gap-all-thin"]["gap_sub_question_ids"] == ["subq-1", "subq-2"]

    assert by_id["run-e-unknown-missing-inventory"]["verdict"] == "unknown_incomplete"
    assert "missing_inventory" in by_id["run-e-unknown-missing-inventory"]["reasons"]

    assert by_id["run-f-unknown-confidence"]["verdict"] == "unknown_incomplete"
    assert by_id["run-f-unknown-confidence"]["confidence_overall"] == "unknown"

    assert by_id["run-g-blocked-proposal-and-gap-omitted"]["verdict"] == "blocked_query_gap_violation"
    assert "proposal_counted_as_evidence_refused" in by_id["run-g-blocked-proposal-and-gap-omitted"]["refusals"]
    assert "missing_gap_callout_refused" in by_id["run-g-blocked-proposal-and-gap-omitted"]["refusals"]

    assert by_id["run-h-blocked-available-only-and-negated-gap"]["verdict"] == "blocked_query_gap_violation"
    assert "available_only_claimed_complete_refused" in by_id["run-h-blocked-available-only-and-negated-gap"]["refusals"]
    assert "negated_gap_callout_refused" in by_id["run-h-blocked-available-only-and-negated-gap"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("query_gap_honesty:run-a-complete-verified", "qgh_verdict", "query_gap_complete_verified") in triples
    assert ("query_gap_honesty:run-b-partial-thin-gap", "qgh_gap_sub_question", "subq-2") in triples
    assert ("query_gap_honesty:run-c-partial-unreachable-peer", "qgh_unreachable_source", "peer-2") in triples
    assert ("query_gap_honesty:run-a-complete-verified", "qgh_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_query_gap_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-verified"]["surfaces"]["portal_hub"]["complete_query_gate_passed"] is True
    assert by_id["run-b-partial-thin-gap"]["surfaces"]["model_gateway"]["must_surface_gap_banner"] is True
    assert by_id["run-c-partial-unreachable-peer"]["surfaces"]["portal_hub"]["unreachable_source_peer_count"] == 1
    assert by_id["run-g-blocked-proposal-and-gap-omitted"]["surfaces"]["policy_compile"]["proposal_as_evidence_count"] >= 1
    assert by_id["run-f-unknown-confidence"]["surfaces"]["policy_compile"]["unknown_confidence_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_parallel_search_executor"
    with pytest.raises(qgh.QueryGapHonestyFailure, match="unsupported_surface"):
        evaluate_query_gap_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["allow_proposals_as_evidence"] = True
    with pytest.raises(qgh.QueryGapHonestyFailure, match="unknown_key"):
        evaluate_query_gap_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "query-gap-honesty", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-QueryGapHonesty-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_query_gap_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"thin_result_floor": 0}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "query-gap-honesty", str(bad_path), "--detail", "summary"],
        capture_output=True,
        text=True,
    )
    assert proc_bad.returncode == 2
    err = json.loads(proc_bad.stderr)
    assert err["failure_kind"] == "bound_error"


def test_recipe_validation_connection_binding_counts_and_card_parity() -> None:
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(RECIPE)],
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(proc.stdout)
    assert val["valid"] is True
    assert val["recipe_id"] == "query_gap_honesty_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-query-gap-honesty-manifest-json")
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
    for name in qgh.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1


def test_item0_cli_blocks_and_never_echoes_ghp_or_akia(tmp_path: Path) -> None:
    for tok in ("ghp_" + "A1b2C3d4E5f6G7h8I9j0", "AKIA" + "IOSFODNN7TESTKEY"):
        manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
        case = manifest["cases"][0]
        case["evidence_items"][0] = qgh.build_evidence_record(
            evidence_id="ev-1",
            run_id=case["run_id"],
            sub_question_id=case["evidence_items"][0]["sub_question_id"],
            source_id=case["evidence_items"][0]["source_id"],
            summary_text=f"Evidence record referencing {tok} inline.",
            confidence_score=8500,
            confidence_bound_low=7500,
            confidence_bound_high=9200,
            recorded_at_utc=case["evidence_items"][0]["recorded_at_utc"],
        )
        p = tmp_path / "sec_manifest.json"
        p.write_text(json.dumps(manifest), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), "query-gap-honesty", str(p), "--detail", "complete"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert tok not in proc.stdout
        assert tok not in proc.stderr
        out = json.loads(proc.stdout)
        c0 = out["cases"][0]
        assert c0["verdict"] == "blocked_query_gap_violation"
        assert "secret_shaped_content_refused" in c0["refusals"]
