"""Integration tests for Trend3 #7 sealed-test model-edit gate + restore proof."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
_PORTAL_TOOLS = _REPO_ROOT / "harness-portal-hub" / "_tools"
_PORTAL_CLI = (
    _REPO_ROOT
    / "harness-portal-hub"
    / ".agents"
    / "skills"
    / "agora-mcp-workbench-architect"
    / "scripts"
    / "portal_cli.py"
)
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
if str(_PORTAL_TOOLS) not in sys.path:
    sys.path.insert(0, str(_PORTAL_TOOLS))

from _compose import sealed_model_edit_gate as smeg  # noqa: E402
from portal_core.sealed_model_edit_gate import evaluate_smeg_manifest  # noqa: E402

_FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "sealed_model_edit_gate_manifest.json"
_RECIPE = _REPO_ROOT / "recipes" / "sealed_model_edit_gate_kg_chain.json"
_CARD_SRC = _REPO_ROOT / "harness-portal-hub" / "CARD.md"
_CARD_MIRROR = _REPO_ROOT / "cards" / "harness-portal-hub.md"


def test_fixture_honest_verdicts_and_kg_absence_claimable_false() -> None:
    raw = _FIXTURE.read_bytes()
    assert b"\r\n" not in raw, "Fixture must be LF-terminated"
    manifest = json.loads(raw.decode("utf-8"))
    rep = evaluate_smeg_manifest(manifest)

    assert rep["case_count"] == 6
    assert rep["verdict_counts"] == {
        "blocked": 3,
        "partial": 1,
        "promoted_verified": 1,
        "unknown": 1,
    }
    assert rep["absence_claimable"] is False
    assert rep["offline_records_only"] is True
    assert rep["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert rep["de_scoped_surfaces"] == [
        "live_weight_patcher",
        "live_model_runtime",
        "live_process_memory",
        "live_network_download",
    ]
    assert rep["unwired_surfaces_status"] == {s: "unknown" for s in rep["de_scoped_surfaces"]}

    by_id = {c["gate_run_id"]: c for c in rep["cases"]}
    assert by_id["case-a-promoted-verified"]["verdict"] == smeg.VERDICT_PROMOTED
    assert by_id["case-b-partial-restore-unproven"]["verdict"] == smeg.VERDICT_PARTIAL
    assert by_id["case-c-unknown-missing-control-custody"]["verdict"] == smeg.VERDICT_UNKNOWN
    assert by_id["case-d-blocked-sealed-leakage"]["verdict"] == smeg.VERDICT_BLOCKED
    assert by_id["case-e-blocked-control-passes"]["verdict"] == smeg.VERDICT_BLOCKED
    assert by_id["case-f-blocked-self-grade"]["verdict"] == smeg.VERDICT_BLOCKED

    proj_by_id = {p["gate_run_id"]: p for p in rep["projections"]}
    assert proj_by_id["case-a-promoted-verified"]["policy_compile"]["policy_gate_pass"] is True
    assert proj_by_id["case-b-partial-restore-unproven"]["policy_compile"]["policy_gate_pass"] is False
    assert proj_by_id["case-d-blocked-sealed-leakage"]["model_gateway"]["sealed_leaked"] == 1
    assert proj_by_id["case-e-blocked-control-passes"]["model_gateway"]["controls_passed"] == 1
    assert proj_by_id["case-f-blocked-self-grade"]["model_gateway"]["self_grade_rejected"] == 1

    kg = rep["kg_triples"]
    assert kg["port"] == "kg_triples/1"
    assert kg["verification_mode"] == "source_rederived"
    assert kg["source_binding_verified"] is True
    assert kg["absence_claimable"] is False
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["triple_count"] > 0
    assert all(
        not (t["predicate"] == "smeg:absence_claimable" and t["object"] != "false")
        for t in kg["triples"]
    )


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(_PORTAL_CLI), "sealed-model-edit-gate", str(_FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["case_count"] == 6
    assert "kg_triples" not in data
    assert data["absence_claimable"] is False

    proc_full = subprocess.run(
        [sys.executable, str(_PORTAL_CLI), "sealed-model-edit-gate", str(_FIXTURE), "--detail", "complete"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_full.returncode == 0, proc_full.stderr
    full = json.loads(proc_full.stdout)
    assert full["kg_triples"]["verification_mode"] == "source_rederived"

    bad = tmp_path / "bad.json"
    bad.write_text('{"schema": "wrong/1"}\n', encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(_PORTAL_CLI), "sealed-model-edit-gate", str(bad)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_bad.returncode == 2


def test_card_copies_identical_and_descoped_surfaces_documented() -> None:
    src = _CARD_SRC.read_text(encoding="utf-8")
    mirror = _CARD_MIRROR.read_text(encoding="utf-8")
    assert src == mirror
    assert "sealed_model_edit_gate" in src
    for ds in smeg.DE_SCOPED_SURFACES:
        assert ds in src


def test_recipe_valid_and_derived_counts() -> None:
    doc = json.loads(_RECIPE.read_text(encoding="utf-8"))
    assert doc["recipe_id"] == "sealed_model_edit_gate_kg_chain"
    assert doc["effects_strict"] is True
    assert doc["meta"]["last_receipt_id"].startswith("compb:")
    assert doc["meta"]["last_receipt_id"] != "compb:" + "0" * 64
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c.get("ref") == "conn:portal-hub-sealed-model-edit-gate-manifest-json" for c in conns["connections"])
