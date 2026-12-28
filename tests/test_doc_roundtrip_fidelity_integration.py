"""Integration tests for Skills2 #4 document round-trip fidelity verifier across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import doc_roundtrip_fidelity as drf  # noqa: E402
from _compose.doc_roundtrip_fidelity_synth import make_doc_roundtrip_manifest  # noqa: E402
from portal_core.doc_roundtrip_fidelity import (  # noqa: E402
    evaluate_doc_roundtrip_manifest,
    run_doc_roundtrip_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "doc_roundtrip_fidelity_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "doc_roundtrip_fidelity_kg_chain.json"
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
    synth = make_doc_roundtrip_manifest()
    assert on_disk == synth

    evaluated = evaluate_doc_roundtrip_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_converter_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in drf.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-faithful"]["verdict"] == "complete_fidelity_verified"
    assert by_id["run-a-complete-faithful"]["promotion_eligible"] is True
    assert by_id["run-a-complete-faithful"]["claim_blocked"] is False

    assert by_id["run-b-partial-dropped-part"]["verdict"] == "partial_fidelity_gaps"
    assert by_id["run-b-partial-dropped-part"]["denominator"]["dropped_part_count"] == 1
    assert by_id["run-b-partial-dropped-part"]["denominator"]["unknown_part_dropped_count"] == 1

    assert by_id["run-c-partial-dropped-comments"]["verdict"] == "partial_fidelity_gaps"
    assert by_id["run-c-partial-dropped-comments"]["denominator"]["comments_dropped_total"] == 1

    assert by_id["run-d-partial-rendered-issues"]["verdict"] == "partial_fidelity_gaps"
    assert by_id["run-d-partial-rendered-issues"]["denominator"]["rendered_inspect_issues_count"] == 1

    assert by_id["run-e-unknown-recalc-no-spot-check"]["verdict"] == "unknown_incomplete"
    assert by_id["run-e-unknown-recalc-no-spot-check"]["denominator"]["recalc_without_spot_check_count"] == 1

    assert by_id["run-f-unknown-render-not-run"]["verdict"] == "unknown_incomplete"
    assert by_id["run-f-unknown-render-not-run"]["denominator"]["rendered_inspect_missing_count"] == 1

    assert by_id["run-g-blocked-dropped-part-faithful-label"]["verdict"] == "blocked_fidelity_violation"
    assert "dropped_part_fidelity_label_refused" in by_id["run-g-blocked-dropped-part-faithful-label"]["refusals"]
    assert by_id["run-g-blocked-dropped-part-faithful-label"]["denominator"]["faithful_verified_transform_count"] == 0

    assert by_id["run-h-blocked-recalc-spot-check-mismatch"]["verdict"] == "blocked_fidelity_violation"
    assert "recalc_clean_contradicts_spot_check_refused" in by_id["run-h-blocked-recalc-spot-check-mismatch"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("doc_roundtrip:run-a-complete-faithful", "drf_verdict", "complete_fidelity_verified") in triples
    assert ("doc_roundtrip:run-b-partial-dropped-part", "drf_dropped_part_count", "1") in triples
    assert ("doc_roundtrip:run-c-partial-dropped-comments", "drf_comments_dropped_total", "1") in triples
    assert ("doc_roundtrip:run-e-unknown-recalc-no-spot-check", "drf_recalc_without_spot_check_count", "1") in triples
    assert ("doc_roundtrip:run-g-blocked-dropped-part-faithful-label", "drf_refusal", "dropped_part_fidelity_label_refused") in triples
    assert ("doc_roundtrip:run-a-complete-faithful", "drf_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_doc_roundtrip_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-faithful"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is True
    assert by_id["run-b-partial-dropped-part"]["surfaces"]["portal_hub"]["promotion_gate_passed"] is False
    assert by_id["run-g-blocked-dropped-part-faithful-label"]["surfaces"]["portal_hub"]["has_fidelity_block"] is True
    assert by_id["run-a-complete-faithful"]["surfaces"]["model_gateway"]["safe_to_claim_faithful"] is True
    assert by_id["run-c-partial-dropped-comments"]["surfaces"]["model_gateway"]["must_disclose_repairs_or_gaps"] is True
    assert by_id["run-b-partial-dropped-part"]["surfaces"]["policy_compile"]["dropped_part_count"] == 1
    assert by_id["run-e-unknown-recalc-no-spot-check"]["surfaces"]["policy_compile"]["recalc_without_spot_check_count"] == 1
    assert by_id["run-h-blocked-recalc-spot-check-mismatch"]["surfaces"]["policy_compile"]["spot_check_mismatch_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_libreoffice_recalc"
    with pytest.raises(drf.DocRoundtripFailure, match="unsupported_surface"):
        evaluate_doc_roundtrip_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_all"] = True
    with pytest.raises(drf.DocRoundtripFailure, match="unknown_key"):
        evaluate_doc_roundtrip_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "doc-roundtrip-fidelity", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-DocRoundtripFidelity-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_converter_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_doc_roundtrip_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"allow_dropped_part_faithful": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "doc-roundtrip-fidelity", str(bad_path), "--detail", "summary"],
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
    assert val["recipe_id"] == "doc_roundtrip_fidelity_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-doc-roundtrip-fidelity-manifest-json")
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
    for name in drf.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
