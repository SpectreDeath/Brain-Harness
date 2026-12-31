"""Integration tests for Trend3 #8 tiny-specialist table extractor verifier."""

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

from _compose import tiny_specialist_extractor as tse  # noqa: E402
from portal_core.tiny_specialist_extractor import evaluate_tse_manifest  # noqa: E402

_FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "tiny_specialist_extractor_manifest.json"
_RECIPE = _REPO_ROOT / "recipes" / "tiny_specialist_extractor_kg_chain.json"
_CARD_SRC = _REPO_ROOT / "harness-portal-hub" / "CARD.md"
_CARD_MIRROR = _REPO_ROOT / "cards" / "harness-portal-hub.md"


def test_fixture_honest_verdicts_and_kg_absence_claimable_false() -> None:
    raw = _FIXTURE.read_bytes()
    assert b"\r\n" not in raw, "Fixture must be LF-terminated"
    manifest = json.loads(raw.decode("utf-8"))
    rep = evaluate_tse_manifest(manifest)

    assert rep["case_count"] == 6
    assert rep["verdict_counts"] == {
        "blocked": 2,
        "extracted_verified": 1,
        "mixed_extraction": 1,
        "partial": 1,
        "unknown": 1,
    }
    assert rep["absence_claimable"] is False
    assert rep["offline_records_only"] is True
    assert rep["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert rep["de_scoped_surfaces"] == [
        "live_document_fetcher",
        "live_ocr_engine",
        "live_llm_extractor_api",
        "live_shell_runner",
    ]
    assert rep["unwired_surfaces_status"] == {s: "unknown" for s in rep["de_scoped_surfaces"]}

    by_id = {c["extraction_run_id"]: c for c in rep["cases"]}
    assert by_id["case-a-extracted-verified"]["verdict"] == tse.VERDICT_EXTRACTED
    assert by_id["case-b-mixed-extraction"]["verdict"] == tse.VERDICT_MIXED
    assert by_id["case-b-mixed-extraction"]["derived_mode"] == "mixed"
    assert by_id["case-c-partial-missing-provenance"]["verdict"] == tse.VERDICT_PARTIAL
    assert by_id["case-d-unknown-empty-unclassified"]["verdict"] == tse.VERDICT_UNKNOWN
    assert by_id["case-e-blocked-duplicate-header-overwrite"]["verdict"] == tse.VERDICT_BLOCKED
    assert by_id["case-f-blocked-invented-coordinate"]["verdict"] == tse.VERDICT_BLOCKED

    proj_by_id = {p["extraction_run_id"]: p for p in rep["projections"]}
    assert proj_by_id["case-a-extracted-verified"]["policy_compile"]["policy_gate_pass"] is True
    assert proj_by_id["case-b-mixed-extraction"]["policy_compile"]["policy_gate_pass"] is False
    assert proj_by_id["case-b-mixed-extraction"]["model_gateway"]["accounting_llm_fallback"] == 1
    assert proj_by_id["case-c-partial-missing-provenance"]["policy_compile"]["policy_gate_pass"] is False

    kg = rep["kg_triples"]
    assert kg["port"] == "kg_triples/1"
    assert kg["verification_mode"] == "source_rederived"
    assert kg["source_binding_verified"] is True
    assert kg["absence_claimable"] is False
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["triple_count"] > 0
    assert all(
        not (t["predicate"] == "tse:absence_claimable" and t["object"] != "false")
        for t in kg["triples"]
    )


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(_PORTAL_CLI), "tiny-specialist-extractor", str(_FIXTURE), "--detail", "summary"],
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
        [sys.executable, str(_PORTAL_CLI), "tiny-specialist-extractor", str(_FIXTURE), "--detail", "complete"],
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
        [sys.executable, str(_PORTAL_CLI), "tiny-specialist-extractor", str(bad)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_bad.returncode == 2


def test_card_copies_identical_and_descoped_surfaces_documented() -> None:
    src = _CARD_SRC.read_text(encoding="utf-8")
    mirror = _CARD_MIRROR.read_text(encoding="utf-8")
    assert src == mirror
    assert "tiny_specialist_extractor" in src
    for ds in tse.DE_SCOPED_SURFACES:
        assert ds in src


def test_recipe_valid_and_derived_counts() -> None:
    doc = json.loads(_RECIPE.read_text(encoding="utf-8"))
    assert doc["recipe_id"] == "tiny_specialist_extractor_kg_chain"
    assert doc["effects_strict"] is True
    assert doc["meta"]["last_receipt_id"].startswith("compb:")
    assert doc["meta"]["last_receipt_id"] != "compb:" + "0" * 64
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert any(c.get("ref") == "conn:portal-hub-tiny-specialist-extractor-manifest-json" for c in conns["connections"])
