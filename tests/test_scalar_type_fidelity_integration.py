"""Integration tests for Dasel #5 scalar type fidelity across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and CARD parity."""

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
from _compose import scalar_type_fidelity as stf  # noqa: E402
from _compose.scalar_type_fidelity_synth import make_scalar_type_fidelity_manifest  # noqa: E402
from portal_core.scalar_type_fidelity import (  # noqa: E402
    evaluate_stf_manifest,
    run_stf_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "scalar_type_fidelity_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "scalar_type_fidelity_kg_chain.json"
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
    synth = make_scalar_type_fidelity_manifest()
    assert on_disk == synth

    evaluated = evaluate_stf_manifest(on_disk)
    assert evaluated["case_count"] == 6
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in stf.DE_SCOPED_SURFACES}
    assert evaluated["de_scoped_formats"] == ["hcl", "kdl", "yaml"]

    by_id = {c["audit_run_id"]: c for c in evaluated["cases"]}
    assert by_id["stf-a-complete"]["verdict"] == "scalar_fidelity_complete_verified"
    assert by_id["stf-a-complete"]["complete"] is True
    assert by_id["stf-b-inferred"]["verdict"] == "scalar_fidelity_inferred_verified"
    assert by_id["stf-b-inferred"]["complete"] is False
    assert by_id["stf-b-inferred"]["has_inferred"] is True
    assert by_id["stf-c-partial-ambig"]["verdict"] == "partial_scalar_fidelity"
    assert by_id["stf-c-partial-ambig"]["denominator"]["ambiguous_preserved_count"] == 1
    assert by_id["stf-d-partial-lossy"]["verdict"] == "partial_scalar_fidelity"
    assert by_id["stf-d-partial-lossy"]["denominator"]["precision_lossy_count"] == 1
    assert by_id["stf-e-unknown-yaml"]["verdict"] == "unknown_unsupported_format"
    assert by_id["stf-f-blocked-schema-free"]["verdict"] == "blocked_scalar_type_violation"

    actual_vcounts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_vcounts[c["verdict"]] = actual_vcounts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_vcounts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["verification_mode"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("urn:harnesses:stf:stf-a-complete", "stf_verdict", "scalar_fidelity_complete_verified") in triples
    assert ("urn:harnesses:stf:stf-b-inferred", "stf_verdict", "scalar_fidelity_inferred_verified") in triples
    assert ("urn:harnesses:stf:stf-a-complete", "stf_absence_claimable", "false") in triples
    assert ("urn:harnesses:stf:stf-f-blocked-schema-free", "stf_contradiction_count", "1") in triples


def test_wired_surfaces_descoped_surface_and_closed_set_guard() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_stf_manifest(on_disk)
    by_id = {c["audit_run_id"]: c for c in evaluated["cases"]}

    assert by_id["stf-a-complete"]["surfaces"]["portal_hub"]["scalar_fidelity_complete_verified"] is True
    assert by_id["stf-a-complete"]["surfaces"]["model_gateway"]["declared_scalar_count"] == 2
    assert by_id["stf-a-complete"]["surfaces"]["policy_compile"]["bounds_safe_exact"] is True
    assert by_id["stf-b-inferred"]["surfaces"]["portal_hub"]["scalar_fidelity_complete_verified"] is False
    assert by_id["stf-f-blocked-schema-free"]["surfaces"]["policy_compile"]["bounds_safe_exact"] is False

    bad_surf = copy.deepcopy(on_disk)
    bad_surf["cases"][0]["surface"] = "dasel_go_binary"
    with pytest.raises(stf.ScalarTypeFidelityFailure, match="unsupported surface"):
        evaluate_stf_manifest(bad_surf)

    bad_key = copy.deepcopy(on_disk)
    bad_key["allow_silent_coercion"] = True
    with pytest.raises(stf.ScalarTypeFidelityFailure, match="Unknown key"):
        evaluate_stf_manifest(bad_key)

    assert "scalar_type_fidelity" in rbg.SURFACE_BINDING_CONTRACTS


def test_cli_summary_complete_recipe_and_card_parity() -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "scalar-type-fidelity", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-ScalarTypeFidelity-1"
    assert out["case_count"] == 6
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_stf_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    local_text = CARD_LOCAL.read_text(encoding="utf-8")
    mirror_text = CARD_MIRROR.read_text(encoding="utf-8")
    assert local_text == mirror_text
    assert "scalar-type-fidelity" in local_text
    assert "live_scalar_ingest_runtime" in local_text
    assert "yaml_hcl_kdl_parsers" in local_text

    recipe = json.loads(RECIPE.read_text(encoding="utf-8"))
    assert recipe["recipe_id"] == "scalar_type_fidelity_kg_chain"
    assert recipe["meta"]["last_receipt_id"].startswith("compb:")

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-stf-manifest-json")
    assert entry["expected_sha256"] == hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
