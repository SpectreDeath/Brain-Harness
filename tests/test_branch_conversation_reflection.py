"""Branch-scope verification tests for recipe/conversation-reflection (9-harness slice)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
COMPOSE_CLI = ROOT / "_compose" / "compose_cli.py"
RECIPE_PATH = ROOT / "recipes" / "conversation_reflection_ontology_loop.json"

OWNED_HARNESSES = {
    "harness-mind-artifact-miner",
    "harness-portal-hub",
    "harness-data-lakehouse",
    "harness-repo-distiller",
    "harness-memory-graph",
    "harness-self-evolution",
    "harness-data-viz",
}
PINNED_CORE = {"harness-knowledge-graph", "harness-ontology-spider"}
ALLOWED_HARNESSES = OWNED_HARNESSES | PINNED_CORE


def test_branch_layout_and_pinned_core() -> None:
    harnesses = {p.name for p in ROOT.iterdir() if p.is_dir() and p.name.startswith("harness-")}
    assert harnesses == ALLOWED_HARNESSES
    recipes = sorted(p.name for p in (ROOT / "recipes").glob("*.json"))
    assert recipes == ["conversation_reflection_ontology_loop.json"]
    assert not (ROOT / "cards" / "benchmarks").exists()

    pin = json.loads((ROOT / "pinned_core.json").read_text(encoding="utf-8"))
    assert pin["branch"] == "recipe/conversation-reflection"
    assert pin["pinned_core_branch"] == "spawned-harnesses"
    assert pin["pinned_core_commit"] == "6fb1bf8ba63d666bddd8c67daf982b264feeb8e8"
    assert set(pin["pinned_harnesses"]) == PINNED_CORE
    assert set(pin["owned_harnesses"]) == OWNED_HARNESSES


def test_catalog_connections_and_snap_memory_scoped_to_slice() -> None:
    cat = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
    assert cat["harness_count"] == 9
    assert {h["harness"] for h in cat["harnesses"]} == ALLOWED_HARNESSES

    conns = json.loads((ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["root_count"] == 0
    for item in conns["connections"]:
        rel = str(item.get("path") or "")
        if rel.startswith("harness-"):
            assert rel.split("/", 1)[0] in ALLOWED_HARNESSES

    mem = json.loads((ROOT / "cards" / "snap_memory.json").read_text(encoding="utf-8"))
    assert len(mem.get("episodes") or []) == 7
    for ep in mem.get("episodes") or []:
        chain = ep.get("harness_chain") or []
        assert chain and all(h in ALLOWED_HARNESSES for h in chain)


def test_agents_md_branch_scoped_and_no_deleted_recipes() -> None:
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "recipe/conversation-reflection" in agents
    assert "6fb1bf8ba63d666bddd8c67daf982b264feeb8e8" in agents
    for deleted in (
        "cloud_security_kg_chain.json",
        "re_security_kg_chain.json",
        "osint_stylometry_kg_chain.json",
        "fleet_self_audit_mission.json",
        "electronics_hardware_ont_chain.json",
    ):
        assert deleted not in agents


def test_conversation_reflection_recipe_runs_and_receipt_verifies(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    receipt_path = run_dir / "receipt.json"
    p_val = subprocess.run(
        [sys.executable, str(COMPOSE_CLI), "validate-recipe", str(RECIPE_PATH)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert p_val.returncode == 0, p_val.stderr
    assert json.loads(p_val.stdout)["step_count"] == 17

    p_run = subprocess.run(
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
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert p_run.returncode == 0, p_run.stderr

    p_ins = subprocess.run(
        [sys.executable, str(COMPOSE_CLI), "inspect-receipt", str(receipt_path), "--run-dir", str(run_dir)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert p_ins.returncode == 0, p_ins.stderr
    ins = json.loads(p_ins.stdout)
    assert ins["verified"] is True
    assert ins["artifacts_verified"] is True
    assert ins["step_count"] == 17
    assert "conn:mind-artifact-miner-conversations-sample" in ins["connections_used"]
