"""Integration tests for Skills2 #6 compression fidelity across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import compression_fidelity as cf  # noqa: E402
from _compose.compression_fidelity_synth import make_compression_fidelity_manifest  # noqa: E402
from portal_core.compression_fidelity import (  # noqa: E402
    evaluate_compression_fidelity_manifest,
    run_compression_fidelity_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "compression_fidelity_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "compression_fidelity_kg_chain.json"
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
    synth = make_compression_fidelity_manifest()
    assert on_disk == synth

    evaluated = evaluate_compression_fidelity_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in cf.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-net-positive"]["verdict"] == "complete_fidelity_verified"
    assert by_id["run-a-complete-net-positive"]["promotion_eligible"] is True
    assert by_id["run-a-complete-net-positive"]["denominator"]["total_net_session_tokens_saved"] == 60

    assert by_id["run-b-complete-break-glass-prose"]["verdict"] == "complete_fidelity_verified"
    assert by_id["run-b-complete-break-glass-prose"]["denominator"]["break_glass_full_prose_count"] == 1
    assert "full_prose_break_glass" in by_id["run-b-complete-break-glass-prose"]["named_transforms"]

    assert by_id["run-c-complete-output-only-labelled"]["verdict"] == "complete_fidelity_verified"
    assert by_id["run-c-complete-output-only-labelled"]["saving_metric_label"] == "output_only_not_session_saving"

    assert by_id["run-d-partial-invented-abbrev"]["verdict"] == "partial_fidelity_gaps"
    assert "invented_abbreviation" in by_id["run-d-partial-invented-abbrev"]["named_transforms"]

    assert by_id["run-e-partial-net-negative-overhead"]["verdict"] == "partial_fidelity_gaps"
    assert by_id["run-e-partial-net-negative-overhead"]["denominator"]["total_output_tokens_saved"] == 20
    assert by_id["run-e-partial-net-negative-overhead"]["denominator"]["total_net_session_tokens_saved"] == -20
    assert "net_negative_saving" in by_id["run-e-partial-net-negative-overhead"]["named_transforms"]

    assert by_id["run-f-unknown-missing-session-input"]["verdict"] == "unknown_incomplete"
    assert by_id["run-f-unknown-missing-session-input"]["denominator"]["missing_session_input_count"] == 1

    assert by_id["run-g-blocked-negation-dropped"]["verdict"] == "blocked_fidelity_violation"
    assert "negation_dropped_refused" in by_id["run-g-blocked-negation-dropped"]["refusals"]
    assert "label_contradicts_shape_refused" in by_id["run-g-blocked-negation-dropped"]["refusals"]

    assert by_id["run-h-blocked-break-glass-and-overhead"]["verdict"] == "blocked_fidelity_violation"
    assert "break_glass_compressed_refused" in by_id["run-h-blocked-break-glass-and-overhead"]["refusals"]
    assert "overhead_omitted_from_saving_refused" in by_id["run-h-blocked-break-glass-and-overhead"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("compression_fidelity:run-a-complete-net-positive", "cf_verdict", "complete_fidelity_verified") in triples
    assert ("compression_fidelity:run-c-complete-output-only-labelled", "cf_saving_metric_label", "output_only_not_session_saving") in triples
    assert ("compression_fidelity:run-e-partial-net-negative-overhead", "cf_total_net_session_tokens_saved", "-20") in triples
    assert ("compression_fidelity:run-g-blocked-negation-dropped", "cf_refusal", "negation_dropped_refused") in triples
    assert ("compression_fidelity:run-h-blocked-break-glass-and-overhead", "cf_refusal", "overhead_omitted_from_saving_refused") in triples
    assert ("compression_fidelity:run-a-complete-net-positive", "cf_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_compression_fidelity_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-net-positive"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is True
    assert by_id["run-d-partial-invented-abbrev"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is False
    assert by_id["run-g-blocked-negation-dropped"]["surfaces"]["portal_hub"]["has_fidelity_block"] is True
    assert by_id["run-a-complete-net-positive"]["surfaces"]["model_gateway"]["safe_to_claim_lossless"] is True
    assert by_id["run-c-complete-output-only-labelled"]["surfaces"]["model_gateway"]["saving_metric_label"] == "output_only_not_session_saving"
    assert by_id["run-e-partial-net-negative-overhead"]["surfaces"]["model_gateway"]["must_disclose_overhead_or_gaps"] is True
    assert by_id["run-g-blocked-negation-dropped"]["surfaces"]["policy_compile"]["dropped_negation_record_count"] == 1
    assert by_id["run-h-blocked-break-glass-and-overhead"]["surfaces"]["policy_compile"]["break_glass_violation_count"] == 1
    assert by_id["run-f-unknown-missing-session-input"]["surfaces"]["policy_compile"]["missing_session_input_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_llm_output_stream"
    with pytest.raises(cf.CompressionFidelityFailure, match="unsupported_surface"):
        evaluate_compression_fidelity_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_savings"] = True
    with pytest.raises(cf.CompressionFidelityFailure, match="unknown_key"):
        evaluate_compression_fidelity_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "compression-fidelity", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-CompressionFidelity-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_compression_fidelity_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"allow_dropped_negation": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "compression-fidelity", str(bad_path), "--detail", "summary"],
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
    assert val["recipe_id"] == "compression_fidelity_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-compression-fidelity-manifest-json")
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
    for name in cf.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
