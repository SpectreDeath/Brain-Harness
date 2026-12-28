"""Integration tests for Medallion #6 describe-before-query across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import describe_before_query as dbq  # noqa: E402
from _compose.describe_before_query_synth import make_describe_before_query_manifest  # noqa: E402
from portal_core.describe_before_query import (  # noqa: E402
    evaluate_describe_before_query_manifest,
    run_describe_before_query_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "describe_before_query_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "describe_before_query_kg_chain.json"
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
    synth = make_describe_before_query_manifest()
    assert on_disk == synth

    evaluated = evaluate_describe_before_query_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_connectors_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in dbq.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-verified-readonly-session"]["verdict"] == "session_read_only_verified"
    assert by_id["run-a-verified-readonly-session"]["read_only_shape_verified"] is True
    assert by_id["run-a-verified-readonly-session"]["claim_blocked"] is False

    assert by_id["run-b-honest-cannot-answer"]["verdict"] == "cannot_answer_honest"
    assert by_id["run-b-honest-cannot-answer"]["cannot_answer"] is True
    assert by_id["run-b-honest-cannot-answer"]["cannot_answer_reason"] == "no_column"

    assert by_id["run-c-partial-table-total-mismatch"]["verdict"] == "session_partial_incomplete"
    assert by_id["run-c-partial-table-total-mismatch"]["claim_blocked"] is True

    assert by_id["run-d-unknown-label-only-describe"]["verdict"] == "unknown_incomplete"
    assert by_id["run-d-unknown-label-only-describe"]["claim_blocked"] is True

    assert by_id["run-e-blocked-mutating-tool-unused"]["verdict"] == "blocked_session_violation"
    assert "mutating_tool_allowlisted_refused" in by_id["run-e-blocked-mutating-tool-unused"]["refusals"]

    assert by_id["run-f-blocked-guessed-column-and-drift"]["verdict"] == "blocked_session_violation"
    assert "guessed_undescribed_column_refused" in by_id["run-f-blocked-guessed-column-and-drift"]["refusals"]
    assert "schema_changed_after_describe_refused" in by_id["run-f-blocked-guessed-column-and-drift"]["refusals"]

    assert by_id["run-g-blocked-memory-answer-as-data"]["verdict"] == "blocked_session_violation"
    assert "memory_answer_labelled_data_refused" in by_id["run-g-blocked-memory-answer-as-data"]["refusals"]

    assert by_id["run-h-blocked-silent-raw-over-gold"]["verdict"] == "blocked_session_violation"
    assert "gold_first_violated_raw_queried_refused" in by_id["run-h-blocked-silent-raw-over-gold"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("describe_before_query:run-a-verified-readonly-session", "dbq_verdict", "session_read_only_verified") in triples
    assert ("describe_before_query:run-b-honest-cannot-answer", "dbq_cannot_answer_reason", "no_column") in triples
    assert ("describe_before_query:run-e-blocked-mutating-tool-unused", "dbq_mutating_tool_count", "1") in triples
    assert ("describe_before_query:run-f-blocked-guessed-column-and-drift", "dbq_guessed_column_count", "1") in triples
    assert ("describe_before_query:run-h-blocked-silent-raw-over-gold", "dbq_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_describe_before_query_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-verified-readonly-session"]["surfaces"]["portal_hub"]["query_session_usable"] is True
    assert by_id["run-b-honest-cannot-answer"]["surfaces"]["portal_hub"]["honest_abstention"] is True
    assert by_id["run-b-honest-cannot-answer"]["surfaces"]["model_gateway"]["answer_safe_to_serve"] is True
    assert by_id["run-g-blocked-memory-answer-as-data"]["surfaces"]["model_gateway"]["must_abstain_not_memory"] is True
    assert by_id["run-e-blocked-mutating-tool-unused"]["surfaces"]["policy_compile"]["mutating_tool_count"] == 1
    assert by_id["run-f-blocked-guessed-column-and-drift"]["surfaces"]["policy_compile"]["schema_drift_count"] == 1
    assert by_id["run-h-blocked-silent-raw-over-gold"]["surfaces"]["policy_compile"]["gold_first_violation_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_mcp_sql_server"
    with pytest.raises(dbq.DescribeBeforeQueryFailure, match="unsupported_surface"):
        evaluate_describe_before_query_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_all"] = True
    with pytest.raises(dbq.DescribeBeforeQueryFailure, match="unknown_key"):
        evaluate_describe_before_query_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "describe-before-query", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-DescribeBeforeQuery-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_connectors_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_describe_before_query_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"trust_label": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "describe-before-query", str(bad_path), "--detail", "summary"],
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
    assert val["recipe_id"] == "describe_before_query_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-describe-before-query-manifest-json")
    actual_sha = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    assert entry["expected_sha256"] == actual_sha

    c1 = (_REPO_ROOT / "harness-portal-hub" / "CARD.md").read_bytes()
    c2 = (_REPO_ROOT / "cards" / "harness-portal-hub.md").read_bytes()
    assert c1 == c2
    for name in dbq.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
