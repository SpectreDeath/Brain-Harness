"""Branch-scope verification tests for recipe/code-arch (5-harness slice)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
COMPOSE_CLI = ROOT / "_compose" / "compose_cli.py"
RECIPE_PATH = ROOT / "recipes" / "code_arch_kpd_docs_chain.json"

OWNED_HARNESSES = {
    "harness-arch-modernizer",
    "harness-kernel-plugin-dev",
    "harness-docs-architect",
}
PINNED_CORE = {"harness-knowledge-graph", "harness-ontology-spider"}
ALLOWED_HARNESSES = OWNED_HARNESSES | PINNED_CORE
REQUIRED_CONNECTIONS = {
    "conn:arch-modernizer-arch-manifest-json",
    "conn:kernel-plugin-dev-kpd-manifest-json",
    "conn:docs-architect-doc-manifest-json",
}


def test_branch_layout_and_pinned_core() -> None:
    harnesses = {p.name for p in ROOT.iterdir() if p.is_dir() and p.name.startswith("harness-")}
    assert harnesses == ALLOWED_HARNESSES
    recipes = sorted(p.name for p in (ROOT / "recipes").glob("*.json"))
    assert recipes == ["code_arch_kpd_docs_chain.json"]
    assert not (ROOT / "cards" / "benchmarks").exists()

    pin = json.loads((ROOT / "pinned_core.json").read_text(encoding="utf-8"))
    assert pin["branch"] == "recipe/code-arch"
    assert pin["pinned_core_branch"] == "spawned-harnesses"
    assert pin["pinned_core_commit"] == "6fb1bf8ba63d666bddd8c67daf982b264feeb8e8"
    assert set(pin["pinned_harnesses"]) == PINNED_CORE
    assert set(pin["owned_harnesses"]) == OWNED_HARNESSES


def test_catalog_connections_and_snap_memory_scoped_to_slice() -> None:
    cat = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
    assert cat["harness_count"] == 5
    assert {h["harness"] for h in cat["harnesses"]} == ALLOWED_HARNESSES

    conns = json.loads((ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["root_count"] == 0
    assert conns["connection_count"] == 4
    assert {c["name"] for c in conns["connections"]} == {
        "arch-modernizer-arch-manifest-json",
        "kernel-plugin-dev-kpd-manifest-json",
        "docs-architect-doc-manifest-json",
        "ontology-spider-acme-mvo-ontology-json",
    }

    mem = json.loads((ROOT / "cards" / "snap_memory.json").read_text(encoding="utf-8"))
    assert len(mem.get("episodes") or []) == 2
    for ep in mem.get("episodes") or []:
        chain = ep.get("harness_chain") or []
        assert chain and all(h in ALLOWED_HARNESSES for h in chain)


def test_agents_md_branch_scoped_and_no_deleted_recipes() -> None:
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "recipe/code-arch" in agents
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


def test_code_arch_recipe_runs_and_receipt_verifies(tmp_path: Path) -> None:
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
    used = set(ins["connections_used"])
    assert REQUIRED_CONNECTIONS.issubset(used), f"missing {REQUIRED_CONNECTIONS - used} from {used}"
