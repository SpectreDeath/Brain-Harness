"""Integration tests for PiRoam #7 invite-link bearer principal lifecycle and facilitator transit."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
_PORTAL_TOOLS = _REPO_ROOT / "harness-portal-hub" / "_tools"
if str(_PORTAL_TOOLS) not in sys.path:
    sys.path.insert(0, str(_PORTAL_TOOLS))

from _compose import counts_parity as cp  # noqa: E402
from _compose import invite_link_principal as ilp  # noqa: E402
from _compose.dag_runner import validate_recipe  # noqa: E402
from portal_core.invite_link_principal import evaluate_ilp_manifest  # noqa: E402

_CLI = _REPO_ROOT / "harness-portal-hub" / ".agents" / "skills" / "agora-mcp-workbench-architect" / "scripts" / "portal_cli.py"
_FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "invite_link_principal_manifest.json"
_RECIPE = _REPO_ROOT / "recipes" / "invite_link_principal_kg_chain.json"


def test_fixture_honest_verdicts_and_kg_absence_claimable_false() -> None:
    raw = _FIXTURE.read_bytes()
    assert b"\r\n" not in raw, "Fixture must be LF-terminated"
    manifest = json.loads(raw.decode("utf-8"))
    rep = evaluate_ilp_manifest(manifest)

    assert rep["case_count"] == 4
    assert rep["verdict_counts"] == {
        "blocked_invite_link_violation": 1,
        "invite_link_principal_complete_verified": 1,
        "partial_invite_link_principal": 1,
        "unknown_incomplete": 1,
    }
    by_id = {c["lifecycle_run_id"]: c for c in rep["cases"]}
    assert by_id["case-a-complete-lifecycle"]["verdict"] == "invite_link_principal_complete_verified"
    assert by_id["case-b-partial-shared-bearer"]["verdict"] == "partial_invite_link_principal"
    assert by_id["case-c-unknown-transit"]["verdict"] == "unknown_incomplete"
    assert by_id["case-d-blocked-local-claim"]["verdict"] == "blocked_invite_link_violation"

    kg = rep["kg_triples"]
    assert kg["absence_claimable"] is False
    assert kg["verification_mode"] == "source_rederived"
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["triple_count"] > 0
    assert all(t["absence_claimable"] is False for t in kg["triples"])

    for proj in rep["projections"]:
        for surf in ilp.WIRED_SURFACES:
            assert proj[surf]["absence_claimable"] is False
            assert proj[surf]["verification_mode"] == "source_rederived"


def test_wired_and_descoped_surfaces_enforced() -> None:
    assert set(ilp.WIRED_SURFACES) == {"portal_hub", "model_gateway", "policy_compile"}
    assert set(ilp.DE_SCOPED_SURFACES) == {
        "live_invite_link_issuer_server",
        "live_bearer_redemption_endpoint",
        "live_account_upgrade_oauth_flow",
        "live_facilitator_transit_relay",
    }
    for bad_surf in ilp.DE_SCOPED_SURFACES:
        with pytest.raises(ilp.InviteLinkPrincipalFailure, match="unknown_surface"):
            ilp.evaluate_invite_link_principal(lifecycle_run_id="run-descoped", surface=bad_surf)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    res_sum = subprocess.run(
        [sys.executable, str(_CLI), "invite-link-principal", str(_FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_sum.returncode == 0, res_sum.stderr
    sum_doc = json.loads(res_sum.stdout)
    assert sum_doc["case_count"] == 4
    assert "kg_triples" not in sum_doc
    assert sum_doc["absence_claimable"] is False

    res_cmp = subprocess.run(
        [sys.executable, str(_CLI), "invite-link-principal", str(_FIXTURE), "--detail", "complete"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_cmp.returncode == 0, res_cmp.stderr
    cmp_doc = json.loads(res_cmp.stdout)
    assert cmp_doc["kg_triples"]["triple_count"] == len(cmp_doc["kg_triples"]["triples"])

    # Tampered seal MUST fail with exit code 2
    bad_manifest = copy.deepcopy(json.loads(_FIXTURE.read_text(encoding="utf-8")))
    bad_manifest["cases"][0]["links"][0]["link_seal"] = "ilplnk:" + "0" * 64
    bad_p = tmp_path / "tampered.json"
    bad_p.write_text(json.dumps(bad_manifest), encoding="utf-8")
    res_bad = subprocess.run(
        [sys.executable, str(_CLI), "invite-link-principal", str(bad_p)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_bad.returncode == 2
    assert "invalid_seal" in res_bad.stderr


def test_recipe_connection_counts_landscape_and_card_parity() -> None:
    recipe = json.loads(_RECIPE.read_text(encoding="utf-8"))
    catalog = json.loads((_REPO_ROOT / "catalog.json").read_text(encoding="utf-8"))
    val = validate_recipe(recipe, catalog)
    assert val["valid"] is True
    assert recipe["meta"]["last_receipt_id"].startswith("compb:")
    assert recipe["meta"]["last_receipt_id"] != "compb:pending"

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    entry = next(x for x in conns["connections"] if x["ref"] == "conn:portal-hub-invite-link-principal-manifest-json")
    assert entry["expected_sha256"] == hashlib.sha256(_FIXTURE.read_bytes()).hexdigest()

    card_a = (_REPO_ROOT / "harness-portal-hub" / "CARD.md").read_bytes()
    card_b = (_REPO_ROOT / "cards" / "harness-portal-hub.md").read_bytes()
    assert card_a == card_b
    card_txt = card_a.decode("utf-8")
    for tok in (
        "invite-link-principal",
        "live_invite_link_issuer_server",
        "live_bearer_redemption_endpoint",
        "live_account_upgrade_oauth_flow",
        "live_facilitator_transit_relay",
        "seal_and_shape_only_not_source_rederived",
        "verdict_shape_guard",
    ):
        assert tok in card_txt

    issues = cp.check_all_count_surfaces(_REPO_ROOT)
    assert not issues, issues
