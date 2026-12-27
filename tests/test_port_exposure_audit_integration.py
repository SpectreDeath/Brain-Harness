"""Integration tests for t3os #6 listening-port exposure audit across wired surfaces, CLI, KG recipe, and fixture."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
_GOV_TOOLS = _REPO_ROOT / "harness-runtime-governor" / "_tools"
if str(_GOV_TOOLS) not in sys.path:
    sys.path.insert(0, str(_GOV_TOOLS))

from _compose import port_exposure_audit as pe  # noqa: E402
from _compose import port_exposure_audit_synth as pes  # noqa: E402
from gov_core.port_exposure_audit import (  # noqa: E402
    evaluate_port_exposure_audit_manifest,
    run_port_exposure_audit_manifest,
)

FIXTURE_PATH = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "port_exposure_audit_manifest.json"
RECIPE_PATH = _REPO_ROOT / "recipes" / "port_exposure_audit_kg_chain.json"
GOV_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
COMPOSE_CLI = _REPO_ROOT / "_compose" / "compose_cli.py"


def test_fixture_matches_synth_and_all_8_cases_behave_as_specified() -> None:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw == pes.make_port_exposure_audit_manifest()

    report = run_port_exposure_audit_manifest(FIXTURE_PATH, as_of_utc=pes.AS_OF_UTC)
    assert report["case_id"] == "Case-PortExposureAudit-1"
    assert report["case_count"] == 8
    assert report["absence_claimable"] is False
    assert report["wired_surfaces"] == ["confinement", "steering_inbox", "policy_compile"]
    assert report["de_scoped_surfaces"] == [
        "live_socket_probe",
        "live_nftables_enforcer",
        "live_docker_daemon_inspector",
        "live_tailnet_peer_probe",
    ]
    assert report["unwired_surfaces_status"] == {s: "unknown" for s in report["de_scoped_surfaces"]}

    by_id = {c["run_id"]: c for c in report["cases"]}
    a = by_id["run-a-allowlisted-verified"]
    assert a["verdict"] == "exposure_allowlisted_verified"
    assert a["claim_blocked"] is False
    assert a["confinement_projection"]["export_verification"] == "source_rederived"
    assert a["lan_safe_claim_allowed"] is False

    b = by_id["run-b-lan-trust-exposure-noted"]
    assert b["verdict"] == "lan_trust_exposure_noted"
    assert b["shared_network_caveat"] is True
    assert b["lan_safe_claim_allowed"] is False
    assert "label_local_overridden_by_all_addresses:ls-b-dev" in b["contradictions"]
    assert "shared_network_lan_trust_exposes_peers" in b["caveats"]

    c = by_id["run-c-unknown-uninventoried-listener"]
    assert c["verdict"] == "unknown_incomplete"
    assert c["listener_audits"][0]["exposure_class"] == "unknown_exposure"
    assert 4444 in c["uninventoried_listener_ports"]

    d = by_id["run-d-unknown-stale-and-loopback-weak-auth"]
    assert d["verdict"] == "unknown_incomplete"
    assert d["is_stale"] is True
    assert d["status_freshness"] == "stale"
    assert d["denominator"]["elevated_auth_port_count"] == 1
    assert "stale_record_presented_latest" in d["contradictions"]

    e = by_id["run-e-unknown-empty-inventory-and-listeners"]
    assert e["verdict"] == "unknown_incomplete"
    assert e["denominator"]["listener_count"] == 0

    f = by_id["run-f-blocked-docker-firewall-bypass"]
    assert f["verdict"] == "blocked_exposure_violation"
    assert 8080 in f["container_bypass_ports"]
    assert "container_firewall_bypass" in f["refusals"]

    g = by_id["run-g-blocked-empty-allowlist-public"]
    assert g["verdict"] == "blocked_exposure_violation"
    assert g["public_allowlist_empty_deny_all"] is True
    assert "public_listener_not_allowlisted" in g["refusals"]
    assert "empty_public_allowlist_deny_all" in g["refusals"]

    h = by_id["run-h-blocked-control-plane-weak-auth-and-gap"]
    assert h["verdict"] == "blocked_exposure_violation"
    assert "control_plane_weak_auth_exposed" in h["refusals"]
    assert "firewall_listener_coverage_gap" in h["refusals"]
    assert 7000 in h["uncovered_listener_ports"]


def test_wrapper_manifest_strictness() -> None:
    base = pes.make_port_exposure_audit_manifest()
    bad_top = copy.deepcopy(base)
    bad_top["allow_container_firewall_bypass"] = True
    with pytest.raises(pe.PortExposureFailure, match="unknown_key"):
        evaluate_port_exposure_audit_manifest(bad_top)

    bad_case = copy.deepcopy(base)
    bad_case["cases"][0]["skip_firewall_seal"] = True
    with pytest.raises(pe.PortExposureFailure, match="unknown_key"):
        evaluate_port_exposure_audit_manifest(bad_case)

    dup_rid = copy.deepcopy(base)
    dup_rid["cases"][1]["run_id"] = dup_rid["cases"][0]["run_id"]
    with pytest.raises(pe.PortExposureFailure, match="duplicate_run_id"):
        evaluate_port_exposure_audit_manifest(dup_rid)

    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_socket_probe"
    with pytest.raises(pe.PortExposureFailure, match="unsupported_surface"):
        evaluate_port_exposure_audit_manifest(bad_surf)

    bad_type = copy.deepcopy(base)
    bad_type["case_id"] = 999
    with pytest.raises(pe.PortExposureFailure, match="type_error"):
        evaluate_port_exposure_audit_manifest(bad_type)

    empty_cases = copy.deepcopy(base)
    empty_cases["cases"] = []
    with pytest.raises(pe.PortExposureFailure, match="invalid_cases"):
        evaluate_port_exposure_audit_manifest(empty_cases)


def test_recipe_validates_runs_and_fuses_verbatim_kg_triples(tmp_path: Path) -> None:
    cli_proc = subprocess.run(
        [sys.executable, str(GOV_CLI), "port-exposure-audit", str(FIXTURE_PATH), "--as-of", pes.AS_OF_UTC, "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["case_id"] == "Case-PortExposureAudit-1"
    assert cli_out["absence_claimable"] is False

    recipe = json.loads(RECIPE_PATH.read_text(encoding="utf-8"))
    assert recipe["effects_strict"] is True

    val_proc = subprocess.run(
        [sys.executable, str(COMPOSE_CLI), "validate-recipe", str(RECIPE_PATH)],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(val_proc.stdout)
    assert val["valid"] is True
    assert val["step_count"] == 4
    assert val["effects_audit"]["undeclared_needs_steps"] == []
    assert val["effects_audit"]["unknown_fails_steps"] == []

    run_dir = tmp_path / "port_exposure_audit_run"
    receipt_path = run_dir / "receipt.json"
    run_proc = subprocess.run(
        [
            sys.executable,
            str(COMPOSE_CLI),
            "run",
            str(RECIPE_PATH),
            "--run-dir",
            str(run_dir),
            "-o",
            str(receipt_path),
            "--detail",
            "summary",
        ],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    receipt = json.loads(run_proc.stdout)
    assert receipt["verified"] is True
    assert receipt["artifacts_verified"] is True
    assert "conn:runtime-governor-port-exposure-audit-manifest-json" in receipt["connections_used"]

    insp_proc = subprocess.run(
        [sys.executable, str(COMPOSE_CLI), "inspect-receipt", str(receipt_path)],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(insp_proc.stdout)["verified"] is True

    kg_out = json.loads((run_dir / "kg_export" / "stdout.json").read_text(encoding="utf-8"))
    triples = kg_out["triples"]
    assert triples
    for v in (
        "exposure_allowlisted_verified",
        "lan_trust_exposure_noted",
        "unknown_incomplete",
        "blocked_exposure_violation",
    ):
        assert any(t["predicate"] == "pe_verdict" and t["object"] == v for t in triples)
    assert any(t["predicate"] == "pe_export_verification" and t["object"] == "source_rederived" for t in triples)
    assert any(t["predicate"] == "pe_caveat" and t["object"] == "shared_network_lan_trust_exposes_peers" for t in triples)
    assert any(t["predicate"] == "pe_refusal" and t["object"] == "container_firewall_bypass" for t in triples)
    assert all(t["object"] == "false" for t in triples if t["predicate"].endswith("absence_claimable"))
    assert all(t["object"] == "false" for t in triples if t["predicate"] == "pe_lan_safe_claim_allowed")


def test_code_derived_counts_and_card_parity() -> None:
    recipe_files = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c["ref"] == "conn:runtime-governor-port-exposure-audit-manifest-json" for c in conns["connections"])

    arch = (_REPO_ROOT / "_compose" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert f"`{len(recipe_files)}` multi-harness recipes" in arch
    assert f"across all `{len(recipe_files)}` recipes" in arch
    assert f"`{len(conns['connections'])}` `connections.json` bindings" in arch

    agents = (_REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert f"`connections.json` holds `{len(conns['connections'])}` entries" in agents

    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for marker in (
        "port_exposure_audit",
        "confinement",
        "steering_inbox",
        "policy_compile",
        "port_exposure_audit_kg_chain.json",
        "live_socket_probe",
        "live_nftables_enforcer",
        "live_docker_daemon_inspector",
        "live_tailnet_peer_probe",
    ):
        assert marker in c1
