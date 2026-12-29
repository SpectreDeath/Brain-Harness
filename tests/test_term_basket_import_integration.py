"""Integration tests for Onto #5 term-basket import seam across portal_hub, model_gateway, policy_compile, CLI, KG recipe, CARD parity, and derived counts."""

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

from _compose import term_basket_import as tbi  # noqa: E402
from _compose.term_basket_import_synth import make_term_basket_import_manifest  # noqa: E402
from portal_core.term_basket_import import (  # noqa: E402
    evaluate_tbi_manifest,
    run_tbi_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "term_basket_import_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "term_basket_import_kg_chain.json"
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
    synth = make_term_basket_import_manifest()
    assert on_disk == synth

    evaluated = evaluate_tbi_manifest(on_disk)
    assert evaluated["case_count"] == 6
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in tbi.DE_SCOPED_SURFACES}

    by_id = {c["basket_id"]: c for c in evaluated["cases"]}
    assert by_id["bsk-a-complete"]["verdict"] == "tbi_complete_verified"
    assert by_id["bsk-b-idempotent-reimport"]["verdict"] == "tbi_complete_verified"
    assert by_id["bsk-b-idempotent-reimport"]["coverage_denominator"]["idempotent_reimport_count"] == 1
    assert by_id["bsk-c-partial-conflict"]["verdict"] == "tbi_partial_conflict"
    assert by_id["bsk-c-partial-conflict"]["conflict_term_ids"] == ["term-agent"]
    assert by_id["bsk-d-unknown-missing-prov"]["verdict"] == "unknown_missing_provenance"
    assert by_id["bsk-d-unknown-missing-prov"]["candidate_term_ids"] == ["term-agent"]
    assert by_id["bsk-e-unknown-no-conflicts"]["verdict"] == "unknown_unverified_no_conflicts"
    assert by_id["bsk-f-blocked-tampered-rules-only"]["verdict"] == "blocked_tbi_violation"
    assert "rules_only_ontology_malformed_refused" in by_id["bsk-f-blocked-tampered-rules-only"]["refusals"]
    assert "basket_digest_mismatch_refused" in by_id["bsk-f-blocked-tampered-rules-only"]["refusals"]
    assert "plugin_before_standalone_refused" in by_id["bsk-f-blocked-tampered-rules-only"]["refusals"]

    actual_vcounts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_vcounts[c["verdict"]] = actual_vcounts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_vcounts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("tbi_basket:bsk-a-complete", "tbi_verdict", "tbi_complete_verified") in triples
    assert ("tbi_basket:bsk-c-partial-conflict", "tbi_conflict_term", "term-agent") in triples
    assert ("tbi_basket:bsk-f-blocked-tampered-rules-only", "tbi_refusal", "basket_digest_mismatch_refused") in triples
    assert ("tbi_basket:bsk-a-complete", "tbi_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_tbi_manifest(on_disk)
    by_id = {c["basket_id"]: c for c in evaluated["cases"]}

    assert by_id["bsk-a-complete"]["surfaces"]["portal_hub"]["import_complete_verified"] is True
    assert by_id["bsk-c-partial-conflict"]["surfaces"]["model_gateway"]["must_surface_conflict_notice"] is True
    assert by_id["bsk-d-unknown-missing-prov"]["surfaces"]["model_gateway"]["must_quarantine_unverified"] is True
    assert by_id["bsk-f-blocked-tampered-rules-only"]["surfaces"]["model_gateway"]["must_quarantine_unverified"] is True
    assert by_id["bsk-f-blocked-tampered-rules-only"]["surfaces"]["policy_compile"]["refusal_count"] >= 3

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_onto_explorer_basket_fetch"
    with pytest.raises(tbi.TermBasketImportFailure, match="unsupported_surface"):
        evaluate_tbi_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["allow_missing_provenance_import"] = True
    with pytest.raises(tbi.TermBasketImportFailure, match="unknown_key"):
        evaluate_tbi_manifest(bad_key)


def test_cli_summary_complete_secret_block_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "term-basket-import", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-TermBasketImport-1"
    assert out["case_count"] == 6
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_tbi_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {**tbi.DEFAULT_POLICY, "allow_silent_overwrite": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "term-basket-import", str(bad_path), "--detail", "summary"],
        capture_output=True,
        text=True,
    )
    assert proc_bad.returncode == 2
    err = json.loads(proc_bad.stderr)
    assert err["failure_kind"] == "policy_error"

    for tok in (
        "ghp_" + "A1b2C3d4E5f6G7h8I9j0",
        "AKIA" + "IOSFODNN7TESTKEY",
        "glpat-" + "AbCdEf1234567890",
    ):
        sec_m = json.loads(FIXTURE.read_text(encoding="utf-8"))
        c0 = sec_m["cases"][0]
        c0["imports"][0]["polarity_text"] = f"Import note {tok} inline."
        c0["imports"][0]["import_seal"] = tbi.compute_import_seal(c0["imports"][0])
        sp = tmp_path / "sec_manifest.json"
        sp.write_text(json.dumps(sec_m), encoding="utf-8")
        proc_sec = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), "term-basket-import", str(sp), "--detail", "complete"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert tok not in proc_sec.stdout
        assert tok not in proc_sec.stderr
        parsed_sec = json.loads(proc_sec.stdout)
        assert parsed_sec["cases"][0]["verdict"] == "blocked_tbi_violation"
        assert "secret_shaped_content_refused" in parsed_sec["cases"][0]["refusals"]


def test_recipe_validation_connection_binding_counts_and_card_parity() -> None:
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(RECIPE)],
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(proc.stdout)
    assert val["valid"] is True
    assert val["recipe_id"] == "term_basket_import_kg_chain"
    assert val["effects_audit"]["strict"] is True

    rec_json = json.loads(RECIPE.read_text(encoding="utf-8"))
    rid = rec_json["meta"]["last_receipt_id"]
    # Honest null when run inside a checkout whose directory name matches io_guard.assert_confined_path's protected "Brain Harness" segment.
    assert rid is None or (isinstance(rid, str) and rid.startswith("compb:"))

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-tbi-manifest-json")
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
    for name in tbi.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
