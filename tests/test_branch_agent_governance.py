"""Branch-scope verification tests for recipe/agent-governance (6-harness slice)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
COMPOSE_CLI = ROOT / "_compose" / "compose_cli.py"
RECIPE_PATH = ROOT / "recipes" / "agent_governance_eval_loop.json"

OWNED_HARNESSES = {
    "harness-agent-reliability",
    "harness-runtime-governor",
    "harness-context-economizer",
    "harness-self-evolution",
    "harness-swarm-orchestrator",
}
PINNED_CORE = {"harness-knowledge-graph"}
ALLOWED_HARNESSES = OWNED_HARNESSES | PINNED_CORE


def test_branch_layout_and_pinned_core() -> None:
    harnesses = {p.name for p in ROOT.iterdir() if p.is_dir() and p.name.startswith("harness-")}
    assert harnesses == ALLOWED_HARNESSES
    assert not (ROOT / "harness-ontology-spider").exists()
    recipes = sorted(p.name for p in (ROOT / "recipes").glob("*.json"))
    assert recipes == ["agent_governance_eval_loop.json"]
    assert not (ROOT / "cards" / "benchmarks").exists()

    pin = json.loads((ROOT / "pinned_core.json").read_text(encoding="utf-8"))
    assert pin["branch"] == "recipe/agent-governance"
    assert pin["pinned_core_branch"] == "spawned-harnesses"
    assert pin["pinned_core_commit"] == "6fb1bf8ba63d666bddd8c67daf982b264feeb8e8"
    assert set(pin["pinned_harnesses"]) == PINNED_CORE
    assert set(pin["owned_harnesses"]) == OWNED_HARNESSES


def test_catalog_connections_and_snap_memory_scoped_to_slice() -> None:
    cat = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
    assert cat["harness_count"] == 6
    assert {h["harness"] for h in cat["harnesses"]} == ALLOWED_HARNESSES

    conns = json.loads((ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["root_count"] == 0
    assert conns["connection_count"] == 5
    assert {c["name"] for c in conns["connections"]} == {
        "agent-reliability-rel-manifest-json",
        "runtime-governor-gov-manifest-json",
        "context-economizer-ctx-manifest-json",
        "self-evolution-evo-manifest-json",
        "swarm-orchestrator-swarm-manifest-json",
    }

    mem = json.loads((ROOT / "cards" / "snap_memory.json").read_text(encoding="utf-8"))
    assert len(mem.get("episodes") or []) == 1
    for ep in mem.get("episodes") or []:
        chain = ep.get("harness_chain") or []
        assert chain and all(h in ALLOWED_HARNESSES for h in chain)


def test_agents_md_branch_scoped_and_no_deleted_recipes() -> None:
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "recipe/agent-governance" in agents
    assert "6fb1bf8ba63d666bddd8c67daf982b264feeb8e8" in agents
    for deleted in (
        "cloud_security_kg_chain.json",
        "re_security_kg_chain.json",
        "osint_stylometry_kg_chain.json",
        "fleet_self_audit_mission.json",
        "conversation_reflection_ontology_loop.json",
        "electronics_hardware_ont_chain.json",
    ):
        assert deleted not in agents


def test_agent_governance_recipe_runs_and_receipt_verifies(tmp_path: Path) -> None:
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
    assert json.loads(p_val.stdout)["step_count"] == 6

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
    assert ins["step_count"] == 6
    assert set(ins["connections_used"]) == {
        "conn:agent-reliability-rel-manifest-json",
        "conn:runtime-governor-gov-manifest-json",
        "conn:context-economizer-ctx-manifest-json",
        "conn:self-evolution-evo-manifest-json",
        "conn:swarm-orchestrator-swarm-manifest-json",
    }
