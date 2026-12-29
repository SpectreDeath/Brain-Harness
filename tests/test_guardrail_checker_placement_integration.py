"""Integration tests for Onto #7 guardrail checker placement across portal_hub, model_gateway, policy_compile, CLI, KG recipe, CARD parity, and derived counts."""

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

from _compose import guardrail_checker_placement as gcp  # noqa: E402
from _compose.guardrail_checker_placement_synth import make_guardrail_checker_placement_manifest  # noqa: E402
from portal_core.guardrail_checker_placement import (  # noqa: E402
    evaluate_gcp_manifest,
    run_gcp_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "guardrail_checker_placement_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "guardrail_checker_placement_kg_chain.json"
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
    synth = make_guardrail_checker_placement_manifest()
    assert on_disk == synth

    evaluated = evaluate_gcp_manifest(on_disk)
    assert evaluated["case_count"] == 6
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in gcp.DE_SCOPED_SURFACES}

    by_id = {c["audit_id"]: c for c in evaluated["cases"]}
    assert by_id["gcp-a-complete"]["verdict"] == "gcp_complete_verified"
    assert by_id["gcp-a-complete"]["merge_candidate_ids"] == ["mgc-1"]
    assert by_id["gcp-b-partial-unchecked-boundary"]["verdict"] == "gcp_partial_unchecked_boundary"
    assert by_id["gcp-b-partial-unchecked-boundary"]["boundary_coverage"]["post_tool"] == "unknown"
    assert by_id["gcp-c-unknown-missing-checker"]["verdict"] == "unknown_missing_checker"
    assert by_id["gcp-d-unknown-no-violations"]["verdict"] == "unknown_unverified_no_violations"
    assert by_id["gcp-e-blocked-action-domain-violation"]["verdict"] == "blocked_gcp_violation"
    assert "domain_violating_action_allowed_refused" in by_id["gcp-e-blocked-action-domain-violation"]["refusals"]
    assert by_id["gcp-f-blocked-open-world-ledger-door-rules-only"]["verdict"] == "blocked_gcp_violation"
    f_refs = by_id["gcp-f-blocked-open-world-ledger-door-rules-only"]["refusals"]
    assert "rules_only_ontology_malformed_refused" in f_refs
    assert "ledger_reclassified_as_door_refused" in f_refs
    assert "open_world_absence_as_violation_refused" in f_refs

    actual_vcounts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_vcounts[c["verdict"]] = actual_vcounts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_vcounts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["verification_mode"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("gcp:gcp-a-complete", "gcp_verdict", "gcp_complete_verified") in triples
    assert ("gcp:gcp-a-complete", "gcp_absence_claimable", "false") in triples
    assert ("gcp:gcp-b-partial-unchecked-boundary", "gcp_unchecked_loop_boundaries", "1") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_gcp_manifest(on_disk)
    by_id = {c["audit_id"]: c for c in evaluated["cases"]}

    assert by_id["gcp-a-complete"]["surfaces"]["portal_hub"]["gcp_complete_verified"] is True
    assert by_id["gcp-a-complete"]["surfaces"]["model_gateway"]["allow_action_dispatch"] is True
    assert by_id["gcp-c-unknown-missing-checker"]["surfaces"]["model_gateway"]["allow_action_dispatch"] is False
    assert by_id["gcp-f-blocked-open-world-ledger-door-rules-only"]["surfaces"]["policy_compile"]["compile_placement_clean"] is False

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_runtime_tool_hook_interceptor"
    with pytest.raises(gcp.GuardrailCheckerPlacementFailure, match="unsupported surface"):
        evaluate_gcp_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["allow_silent_merge"] = True
    with pytest.raises(gcp.GuardrailCheckerPlacementFailure, match="Unknown key"):
        evaluate_gcp_manifest(bad_key)


def test_cli_summary_complete_secret_block_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "guardrail-checker-placement", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-GuardrailCheckerPlacement-1"
    assert out["case_count"] == 6
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_gcp_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {**gcp.DEFAULT_POLICY, "allow_silent_merge": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "guardrail-checker-placement", str(bad_path), "--detail", "summary"],
        capture_output=True,
        text=True,
    )
    assert proc_bad.returncode == 2
    assert json.loads(proc_bad.stderr)["failure_kind"] == "policy_error"

    sec = "ghp_" + "A1b2C3d4E5f6G7h8I9j0"
    sec_m = json.loads(FIXTURE.read_text(encoding="utf-8"))
    sec_m["cases"][0]["placements"][0]["polarity_text"] = f"Note {sec} inline."
    sec_m["cases"][0]["placements"][0]["placement_seal"] = gcp.compute_placement_seal(sec_m["cases"][0]["placements"][0])
    sp = tmp_path / "sec_manifest.json"
    sp.write_text(json.dumps(sec_m), encoding="utf-8")
    proc_sec = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "guardrail-checker-placement", str(sp), "--detail", "complete"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert sec not in proc_sec.stdout
    assert sec not in proc_sec.stderr
    assert json.loads(proc_sec.stdout)["cases"][0]["verdict"] == "blocked_gcp_violation"


def test_recipe_validation_connection_binding_counts_and_card_parity() -> None:
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(RECIPE)],
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(proc.stdout)
    assert val["valid"] is True
    assert val["recipe_id"] == "guardrail_checker_placement_kg_chain"
    assert val["effects_audit"]["strict"] is True

    rec_json = json.loads(RECIPE.read_text(encoding="utf-8"))
    rid = rec_json["meta"]["last_receipt_id"]
    assert isinstance(rid, str) and rid.startswith("compb:")

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-gcp-manifest-json")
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
    for name in gcp.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
