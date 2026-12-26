"""Integration tests for Trend2 #7 Item 2: portal_core seam, API-discovery interplay, CLI, KG recipe & fixture."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
_PORTAL_TOOLS = _REPO_ROOT / "harness-portal-hub" / "_tools"
if str(_PORTAL_TOOLS) not in sys.path:
    sys.path.insert(0, str(_PORTAL_TOOLS))

from portal_core import run_traffic_contract_manifest  # noqa: E402

_FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "traffic_contract_manifest.json"
_RECIPE = _REPO_ROOT / "recipes" / "traffic_contract_kg_chain.json"
_CLI = _REPO_ROOT / "harness-portal-hub" / ".agents" / "skills" / "agora-mcp-workbench-architect" / "scripts" / "portal_cli.py"


def test_fixture_cases_a_b_c_d_e_and_discovery_interplay() -> None:
    report = run_traffic_contract_manifest(_FIXTURE)
    assert report["case_id"] == "Case-TrafficContract-1"
    assert report["absence_claimable"] is False
    assert report["redaction_absence_claimable"] is False
    by_id = {c["case_id"]: c for c in report["cases"]}

    # (a) clean capture => candidate contract, replay matches, API discovery sees it
    a = by_id["case-a-clean-replay-match"]
    assert a["contract_status"] == "candidate"
    assert a["replay_status"] == "matched_offline_recorded"
    assert a["contract_status_after_replay"] == "candidate"
    assert a["discovery_endpoint_count"] == 1
    assert a["discovery_absence_claimable"] is False

    # (b) cookie/token/api_key planted in header, query, body => all held, zero leakage
    b = by_id["case-b-secret-redaction-held"]
    assert b["redaction_counts_by_class"]["cookie_header"] == 2
    assert b["redaction_counts_by_class"]["authorization_header"] == 1
    assert b["redaction_counts_by_class"]["secret_query_param"] == 1
    assert b["redaction_counts_by_class"]["secret_body_key"] == 1
    blob = json.dumps(report)
    for leak in ("placeholder_qkey_11", "placeholder_cookie_22", "placeholder_btok_33", "placeholder_sc_44", "cGxhY2Vob2xkZXI="):
        assert leak not in blob

    # (c) conflicting response shapes => variants surfaced
    c = by_id["case-c-conflicting-response-shapes"]
    assert c["conflict_endpoint_count"] == 1
    assert c["endpoints"][0]["has_shape_conflict"] is True

    # (d) replay mismatch => stays candidate with named mismatch
    d = by_id["case-d-replay-mismatch-stays-candidate"]
    assert d["replay_status"] == "mismatch"
    assert d["mismatch_count"] == 1
    assert d["mismatches"][0]["reason"] == "response_shape_mismatch"
    assert d["contract_status_after_replay"] == "candidate"

    # (e) mutating endpoint named getSummary with POST observed once => mutating + single_observation
    e = by_id["case-e-mutating-single-obs"]
    ep_e = e["endpoints"][0]
    assert ep_e["mutating_class"] == "mutating"
    assert ep_e["single_observation"] is True

    # KG export preserves candidate status & redaction counts verbatim, zero held values
    kg = report["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert report["kg_triples_count"] == kg["triple_count"]
    statuses = {t["object"] for t in kg["triples"] if t["predicate"] == "traffic_contract_status"}
    assert statuses == {"candidate"}


def test_cli_recipe_and_card_parity(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(_CLI), "traffic-contract", str(_FIXTURE), "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert out["case_id"] == "Case-TrafficContract-1"
    assert out["absence_claimable"] is False

    run_dir = tmp_path / "tc_run"
    receipt_path = run_dir / "receipt.json"
    subprocess.run(
        [
            sys.executable,
            str(_REPO_ROOT / "_compose" / "compose_cli.py"),
            "run",
            str(_RECIPE),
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
    inspect_proc = subprocess.run(
        [
            sys.executable,
            str(_REPO_ROOT / "_compose" / "compose_cli.py"),
            "inspect-receipt",
            str(receipt_path),
            "--run-dir",
            str(run_dir),
        ],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    inspected = json.loads(inspect_proc.stdout)
    assert inspected["verified"] is True
    assert inspected["recipe_id"] == "traffic_contract_kg_chain"
    assert "conn:portal-hub-traffic-contract-manifest-json" in inspected["connections_used"]

    # CARD parity & de-scope assertions
    c1 = (_REPO_ROOT / "harness-portal-hub" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-portal-hub.md").read_text(encoding="utf-8")
    assert c1 == c2
    for phrase in (
        "contract_status: \"candidate\"",
        "redaction_absence_claimable: false",
        "recipes/traffic_contract_kg_chain.json",
        "to_openapi_candidate_spec",
    ):
        assert phrase in c1
