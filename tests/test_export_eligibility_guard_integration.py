"""Integration tests for Synthadoc #8 export eligibility + self-ingest loop guard across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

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

from _compose import export_eligibility_guard as eeg  # noqa: E402
from _compose.export_eligibility_guard_synth import (  # noqa: E402
    make_export_eligibility_guard_manifest,
)
from portal_core.export_eligibility_guard import (  # noqa: E402
    evaluate_export_eligibility_manifest,
    run_export_eligibility_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "export_eligibility_guard_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "export_eligibility_guard_kg_chain.json"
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
    synth = make_export_eligibility_guard_manifest()
    assert on_disk == synth

    evaluated = evaluate_export_eligibility_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_probe_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in eeg.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-complete-verified"]["verdict"] == "export_complete_verified"
    assert by_id["run-a-complete-verified"]["complete_eligible"] is True
    assert by_id["run-a-complete-verified"]["excluded_by_state"]["draft"] == 1
    assert by_id["run-a-complete-verified"]["excluded_by_state"]["stale"] == 1

    assert by_id["run-b-partial-contradicted-banner"]["verdict"] == "export_partial"
    assert by_id["run-b-partial-contradicted-banner"]["contradicted_included"] is True
    assert sorted(by_id["run-b-partial-contradicted-banner"]["format_declared_drops"]) == sorted(
        eeg.EXPORT_FORMATS["context_text"]
    )

    assert by_id["run-c-partial-named-drop"]["verdict"] == "export_partial"
    assert by_id["run-c-partial-named-drop"]["named_dropped_provenance"] == ["cost"]

    assert by_id["run-d-partial-reingest-flagged"]["verdict"] == "export_partial"
    assert by_id["run-d-partial-reingest-flagged"]["reingest_detected"] is True
    assert by_id["run-d-partial-reingest-flagged"]["reingested_event_ids"] == ["ev-loop-1"]

    assert by_id["run-e-unknown-empty-eligible"]["verdict"] == "unknown_empty_export"
    assert by_id["run-e-unknown-empty-eligible"]["empty_export"] is True

    assert by_id["run-f-unknown-missing-inventory"]["verdict"] == "unknown_incomplete"
    assert "missing_inventory" in by_id["run-f-unknown-missing-inventory"]["reasons"]

    assert by_id["run-g-blocked-loop-and-silent-drop"]["verdict"] == "blocked_export_eligibility_violation"
    assert "export_destination_inside_source_root_refused" in by_id["run-g-blocked-loop-and-silent-drop"]["refusals"]
    assert "silent_provenance_drop_refused" in by_id["run-g-blocked-loop-and-silent-drop"]["refusals"]

    assert by_id["run-h-blocked-reingest-and-contradicted"]["verdict"] == "blocked_export_eligibility_violation"
    assert "self_ingest_independence_collapse_refused" in by_id["run-h-blocked-reingest-and-contradicted"]["refusals"]
    assert "contradicted_page_exported_without_opt_in_refused" in by_id["run-h-blocked-reingest-and-contradicted"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("export_eligibility:run-a-complete-verified", "eeg_verdict", "export_complete_verified") in triples
    assert ("export_eligibility:run-b-partial-contradicted-banner", "eeg_contradicted_included", "true") in triples
    assert ("export_eligibility:run-c-partial-named-drop", "eeg_named_dropped_provenance", "cost") in triples
    assert ("export_eligibility:run-d-partial-reingest-flagged", "eeg_reingested_event", "ev-loop-1") in triples
    assert ("export_eligibility:run-a-complete-verified", "eeg_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_export_eligibility_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-complete-verified"]["surfaces"]["portal_hub"]["complete_export_gate_passed"] is True
    assert by_id["run-b-partial-contradicted-banner"]["surfaces"]["model_gateway"]["must_surface_contradiction_banner"] is True
    assert by_id["run-c-partial-named-drop"]["surfaces"]["model_gateway"]["must_surface_drop_notice"] is True
    assert by_id["run-g-blocked-loop-and-silent-drop"]["surfaces"]["model_gateway"]["must_quarantine_unverified"] is True
    assert by_id["run-h-blocked-reingest-and-contradicted"]["surfaces"]["policy_compile"]["reingested_event_count"] == 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_bundle_filesystem_exporter"
    with pytest.raises(eeg.ExportEligibilityFailure, match="unsupported_surface"):
        evaluate_export_eligibility_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["allow_self_ingest"] = True
    with pytest.raises(eeg.ExportEligibilityFailure, match="unknown_key"):
        evaluate_export_eligibility_manifest(bad_key)


def test_cli_summary_complete_secret_block_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "export-eligibility-guard", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-ExportEligibilityGuard-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_probe_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_export_eligibility_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {**eeg.DEFAULT_POLICY, "loop_guard_enabled": False}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "export-eligibility-guard", str(bad_path), "--detail", "summary"],
        capture_output=True,
        text=True,
    )
    assert proc_bad.returncode == 2
    err = json.loads(proc_bad.stderr)
    assert err["failure_kind"] == "policy_error"

    # CLI secret-shape check (Item-0 shapes never echoed).
    for tok in (
        "ghp_" + "A1b2C3d4E5f6G7h8I9j0",
        "AKIA" + "IOSFODNN7TESTKEY",
        "glpat-" + "AbCdEf1234567890",
        "pypi-" + "AgEIcHlwaS5vcmc123456",
        "SG." + "AbCdEf123456" + "." + "ZyXwVu987654",
        "akia" + "iosfodnn7testkey",
    ):
        sec_m = json.loads(FIXTURE.read_text(encoding="utf-8"))
        c0 = sec_m["cases"][0]
        p0 = eeg.build_page_record(
            page_id="page-1",
            run_id=c0["run_id"],
            lifecycle_state="active",
            content=f"Primary architecture document referencing {tok} inline.",
            citations=["src-1:line-10"],
            cost_record={"model_calls": 0, "tokens_used": 0, "estimated_microusd": 0},
            recorded_at_utc=c0["pages"][0]["recorded_at_utc"],
        )
        c0["pages"][0] = p0
        c0["bundle_entries"][0] = eeg.build_bundle_entry_record(
            entry_id="entry-1",
            run_id=c0["run_id"],
            page_id="page-1",
            source_page_digest=p0["content_digest"],
            exported_lifecycle_status="active",
            citations_carried=p0["citations"],
            lifecycle_carried="active",
            cost_carried=p0["cost_record"],
            recorded_at_utc=c0["bundle_entries"][0]["recorded_at_utc"],
        )
        c0["bundle"] = eeg.build_bundle_record(
            bundle_id=c0["bundle"]["bundle_id"],
            run_id=c0["run_id"],
            format_name=c0["bundle"]["format_name"],
            status_filter=c0["bundle"]["status_filter"],
            bundle_marker=c0["bundle"]["bundle_marker"],
            entries=c0["bundle_entries"],
            pages=c0["pages"],
            destination_id=c0["bundle"]["destination_id"],
            exported_at_utc=c0["bundle"]["exported_at_utc"],
            rationale_text=c0["bundle"]["rationale_text"],
        )
        sp = tmp_path / "sec_manifest.json"
        sp.write_text(json.dumps(sec_m), encoding="utf-8")
        proc_sec = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), "export-eligibility-guard", str(sp), "--detail", "complete"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert tok not in proc_sec.stdout
        assert tok not in proc_sec.stderr
        parsed_sec = json.loads(proc_sec.stdout)
        assert parsed_sec["cases"][0]["verdict"] == "blocked_export_eligibility_violation"
        assert "secret_shaped_content_refused" in parsed_sec["cases"][0]["refusals"]

    # CLI loop-guard check: Windows extended-length / UNC admin-share / trailing dot-space blocked.
    win_root = r"C:\Vault\SourceDocs"
    for bad_dest in (
        r"\\?\C:\Vault\SourceDocs\out",
        r"\\localhost\C$\Vault\SourceDocs\out",
        r"C:\Vault\SourceDocs.\out",
        r"C:\Vault\SourceDocs \out",
    ):
        wl_m = json.loads(FIXTURE.read_text(encoding="utf-8"))
        c0 = wl_m["cases"][0]
        c0["inventory"]["expected_source_roots"] = [win_root]
        c0["inventory"]["inventory_seal"] = eeg.compute_inventory_seal(c0["inventory"])
        c0["destinations"][0]["source_roots"] = [win_root]
        c0["destinations"][0]["destination_path"] = bad_dest
        c0["destinations"][0]["destination_seal"] = eeg.compute_destination_seal(c0["destinations"][0])
        wp = tmp_path / "win_loop_manifest.json"
        wp.write_text(json.dumps(wl_m), encoding="utf-8")
        proc_wl = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), "export-eligibility-guard", str(wp), "--detail", "complete"],
            capture_output=True,
            text=True,
            check=True,
        )
        parsed_wl = json.loads(proc_wl.stdout)
        assert parsed_wl["cases"][0]["verdict"] == "blocked_export_eligibility_violation", bad_dest
        assert "export_destination_inside_source_root_refused" in parsed_wl["cases"][0]["refusals"], bad_dest
        assert any(
            t["subject"] == "export_eligibility:run-a-complete-verified"
            and t["predicate"] == "eeg_verdict"
            and t["object"] == "blocked_export_eligibility_violation"
            for t in parsed_wl["kg_triples"]["triples"]
        ), bad_dest


def test_recipe_validation_connection_binding_counts_and_card_parity() -> None:
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(RECIPE)],
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(proc.stdout)
    assert val["valid"] is True
    assert val["recipe_id"] == "export_eligibility_guard_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-export-eligibility-guard-manifest-json")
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
    for name in eeg.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
