"""Integration tests for Dasel #4 explicit format binding across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and CARD parity."""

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

from _compose import explicit_format_binding as efb  # noqa: E402
from _compose import record_binding_guard as rbg  # noqa: E402
from _compose.explicit_format_binding_synth import make_explicit_format_binding_manifest  # noqa: E402
from portal_core.explicit_format_binding import (  # noqa: E402
    evaluate_efb_manifest,
    run_efb_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "explicit_format_binding_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "explicit_format_binding_kg_chain.json"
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
    synth = make_explicit_format_binding_manifest()
    assert on_disk == synth

    evaluated = evaluate_efb_manifest(on_disk)
    assert evaluated["case_count"] == 6
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["bounded_default_format"] is None
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in efb.DE_SCOPED_SURFACES}
    assert evaluated["de_scoped_formats"] == ["hcl", "kdl", "yaml"]

    by_id = {c["binding_run_id"]: c for c in evaluated["cases"]}
    assert by_id["efb-a-complete"]["verdict"] == "format_binding_complete_verified"
    assert by_id["efb-a-complete"]["complete"] is True
    assert by_id["efb-b-partial-mixed"]["verdict"] == "partial_format_binding"
    assert by_id["efb-b-partial-mixed"]["denominator"]["explicit_bound_count"] == 1
    assert by_id["efb-b-partial-mixed"]["denominator"]["extension_bound_count"] == 1
    assert by_id["efb-c-unknown-yaml"]["verdict"] == "unknown_unsupported_format"
    assert by_id["efb-d-unknown-ambient-default"]["verdict"] == "unknown_ambient_default"
    assert by_id["efb-d-unknown-ambient-default"]["config_default_present"] is True
    assert by_id["efb-e-unknown-missing-prov"]["verdict"] == "unknown_missing_provenance"
    assert by_id["efb-f-blocked-shape-contra"]["verdict"] == "blocked_format_binding_violation"

    actual_vcounts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_vcounts[c["verdict"]] = actual_vcounts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_vcounts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["verification_mode"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("efb:efb-a-complete", "efb_verdict", "format_binding_complete_verified") in triples
    assert ("efb:efb-d-unknown-ambient-default", "efb_config_default_present", "true") in triples
    assert ("efb:efb-a-complete", "efb_absence_claimable", "false") in triples
    assert ("efb:efb-f-blocked-shape-contra", "efb_contradictory_shape_check_count", "1") in triples


def test_wired_surfaces_descoped_surface_and_universal_guard() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_efb_manifest(on_disk)
    by_id = {c["binding_run_id"]: c for c in evaluated["cases"]}

    assert by_id["efb-a-complete"]["surfaces"]["portal_hub"]["format_binding_complete_verified"] is True
    assert by_id["efb-a-complete"]["surfaces"]["model_gateway"]["allow_format_ingest"] is True
    assert by_id["efb-a-complete"]["surfaces"]["policy_compile"]["compile_format_binding_clean"] is True
    assert by_id["efb-d-unknown-ambient-default"]["surfaces"]["model_gateway"]["allow_format_ingest"] is False
    assert by_id["efb-f-blocked-shape-contra"]["surfaces"]["policy_compile"]["compile_format_binding_clean"] is False

    bad_surf = copy.deepcopy(on_disk)
    bad_surf["cases"][0]["surface"] = "dasel_go_binary"
    with pytest.raises(efb.ExplicitFormatBindingFailure, match="unsupported surface"):
        evaluate_efb_manifest(bad_surf)

    bad_key = copy.deepcopy(on_disk)
    bad_key["allow_ambient_default"] = True
    with pytest.raises(efb.ExplicitFormatBindingFailure, match="Unknown key"):
        evaluate_efb_manifest(bad_key)

    assert "explicit_format_binding" in rbg.SURFACE_BINDING_CONTRACTS


def test_cli_summary_complete_recipe_and_card_parity() -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "explicit-format-binding", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-ExplicitFormatBinding-1"
    assert out["case_count"] == 6
    assert out["absence_claimable"] is False
    assert out["bounded_default_format"] is None
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_efb_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    local_text = CARD_LOCAL.read_text(encoding="utf-8")
    mirror_text = CARD_MIRROR.read_text(encoding="utf-8")
    assert local_text == mirror_text
    assert "explicit-format-binding" in local_text
    assert "live_format_ingest_runtime" in local_text
    assert "yaml_hcl_kdl_parsers" in local_text

    recipe = json.loads(RECIPE.read_text(encoding="utf-8"))
    assert recipe["recipe_id"] == "explicit_format_binding_kg_chain"
    assert recipe["meta"]["last_receipt_id"].startswith("compb:")

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-efb-manifest-json")
    assert entry["expected_sha256"] == hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
