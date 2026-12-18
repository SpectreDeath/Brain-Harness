"""Tests for per-harness microkernels, Rule-37 cards parity, landscape KG, snap memory & ontology dogfooding."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import subprocess
import sys

from click.testing import CliRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose import compose_cli  # noqa: E402
from _compose.cards import verify_card_parity  # noqa: E402
from _compose.decision_engine import DecisionConfig, compare_strategies_on_query, decide_landscape  # noqa: E402
from _compose.landscape_kg import compile_landscape_graph, render_landscape_cypher, render_landscape_dialog  # noqa: E402
from _compose.microkernel import (  # noqa: E402
    build_execution_guidance,
    evaluate_action_gate,
    load_all_microkernels,
)
from _compose.snap_memory import ebbinghaus_retention, load_snap_memory, record_episode, score_chain_memory  # noqa: E402


def test_compose_modules_pure_stdlib_ast() -> None:
    forbidden = {"harness", "requests", "httpx", "aiohttp", "bs4", "yaml", "ctypes", "pickle"}
    compose_dir = REPO_ROOT / "_compose"
    for py in sorted(compose_dir.glob("*.py")):
        src = py.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(py))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                raise AssertionError(f"Bare except in {py.name}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec"):
                raise AssertionError(f"eval/exec call in {py.name}")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top not in forbidden, f"{py.name} imports forbidden {top}"
            if isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden, f"{py.name} imports forbidden {node.module}"


def test_microkernels_action_gates_and_rule43_guidance() -> None:
    mks = load_all_microkernels(REPO_ROOT)
    assert len(mks) == 28

    osint_mk = mks["harness-osint"]
    # Boundary delegation gate refuses binary disassembly and delegates cleanly
    gate_re = evaluate_action_gate(osint_mk, prompt_text="disassemble ELF binary with yara", requested_capabilities=["binary_disassembly"])
    assert gate_re.is_blocked is True
    assert "harness-reverse-engineering" in gate_re.delegation_targets

    # Boundary confinement blocks Brain Harness or .env write paths
    gate_env = evaluate_action_gate(osint_mk, target_path="../Brain Harness/src/harness/kernel/runtime.py")
    assert gate_env.is_blocked is True

    # Valid OSINT request passes gate and renders Rule-43 guidance
    gate_ok = evaluate_action_gate(osint_mk, prompt_text="run rdap lookup and attach virustotal report to case")
    assert gate_ok.is_blocked is False
    guidance = build_execution_guidance(osint_mk, intent="passive osint domain audit")
    assert guidance.should_inject is True
    block = guidance.format_system_prompt_block()
    assert "harness-osint" in block and "Task Loop Stages:" in block


def test_rule37_cards_parity_and_landscape_freshness() -> None:
    parity = verify_card_parity(REPO_ROOT)
    assert parity["verified_count"] == 28

    cards_dir = REPO_ROOT / "cards"
    assert (cards_dir / "_index.md").is_file()
    for hname in sorted(load_all_microkernels(REPO_ROOT)):
        card_txt = (cards_dir / f"{hname}.md").read_text(encoding="utf-8")
        for required_marker in (f"SKILL: {hname}", "## Stage Progression Table", "## Agent CLI & Tool Surface", "## Snap-Together Protocol", "## Anti-Patterns", "## Mandatory Invariants Checklist"):
            assert required_marker in card_txt, f"{hname} CARD.md missing {required_marker!r}"

    live_graph = compile_landscape_graph(REPO_ROOT)
    checked_graph = json.loads((cards_dir / "landscape_graph.json").read_text(encoding="utf-8"))
    assert live_graph["landscape_sha256"] == checked_graph["landscape_sha256"]
    assert live_graph["triple_count"] >= 500
    assert (cards_dir / "landscape.dialog").read_text(encoding="utf-8") == render_landscape_dialog(live_graph)
    assert (cards_dir / "landscape_graph.cypher").read_text(encoding="utf-8") == render_landscape_cypher(live_graph)


def test_ontology_spider_dogfoods_landscape_dialog_and_triples() -> None:
    # Execute harness-ontology-spider query-dialog in a clean isolated process to avoid polluting sys.path
    ont_cli = REPO_ROOT / "harness-ontology-spider" / ".agents" / "skills" / "ontology-spider" / "scripts" / "ont_cli.py"
    graph_file = REPO_ROOT / "cards" / "landscape_graph.json"
    dialog_file = REPO_ROOT / "cards" / "landscape.dialog"

    proc_json = subprocess.run(
        [sys.executable, str(ont_cli), "query-dialog", str(graph_file)],
        cwd=REPO_ROOT / "harness-ontology-spider",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert proc_json.returncode == 0, proc_json.stderr
    payload = json.loads(proc_json.stdout)
    assert payload["facets"]["dialog_reasoning"]["data"]["fact_count"] >= 500

    proc_dlg = subprocess.run(
        [sys.executable, str(ont_cli), "query-dialog", str(dialog_file), "--start", "harness_osint", "--target", "harness_ontology_spider"],
        cwd=REPO_ROOT / "harness-ontology-spider",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert proc_dlg.returncode == 0, proc_dlg.stderr
    dlg_data = json.loads(proc_dlg.stdout)["facets"]["dialog_reasoning"]["data"]
    assert dlg_data["shortest_path"] and len(dlg_data["shortest_path"]) >= 1


def test_snap_memory_ebbinghaus_decay_and_cli_surface(tmp_path: Path) -> None:
    assert ebbinghaus_retention(0.0, stability_days=14.0) == 1.0
    assert ebbinghaus_retention(28.0, stability_days=14.0) < ebbinghaus_retention(1.0, stability_days=14.0)

    mem_path = tmp_path / "snap_memory.json"
    record_episode(
        mem_path,
        query="custom virustotal osint case archive audit",
        harness_chain=["harness-osint", "harness-knowledge-graph"],
        ports_used=["kg_triples/1"],
        tags=["virustotal", "osint"],
        outcome="ok",
        receipt_id="compb:" + "1" * 64,
        timestamp_utc="2026-12-05T00:00:00Z",
    )
    mem = load_snap_memory(mem_path)
    scored = score_chain_memory(
        mem,
        "virustotal osint case archive",
        ["harness-osint", "harness-knowledge-graph"],
        now_utc="2026-12-06T00:00:00Z",
    )
    assert scored["memory_score"] > 0.0

    runner = CliRunner()
    assert runner.invoke(compose_cli.cli, ["microkernel-check"]).exit_code == 0
    assert runner.invoke(compose_cli.cli, ["build-cards", "--verify"]).exit_code == 0

    dec_res = runner.invoke(compose_cli.cli, ["decide", "audit k8s rbac and ingest sarif into security forensics", "--emit-recipe"])
    assert dec_res.exit_code == 0, dec_res.output
    dec_json = json.loads(dec_res.output)
    assert dec_json["recipe_valid"] is True

    elec_res = runner.invoke(compose_cli.cli, ["decide", "check MOSFET gate drive at 3.3V, simulate RC lowpass Bode plot, and audit PCB DFM", "--emit-recipe"])
    assert elec_res.exit_code == 0, elec_res.output
    elec_json = json.loads(elec_res.output)
    assert elec_json["recipe_valid"] is True
    assert "harness-electronics-lab" in elec_json["selected_harnesses"]

    # Verify updated taxonomy routes data typing + AST type hygiene accurately and auto-wires converging KG fuse
    type_dec = decide_landscape(
        REPO_ROOT,
        "infer-schema dataset contract drift and check Python AST type hygiene audit-types",
        config=DecisionConfig(emit_recipe=True),
    )
    assert type_dec["recipe_valid"] is True
    assert "harness-data-lakehouse" in type_dec["selected_harnesses"]
    assert "harness-kernel-plugin-dev" in type_dec["selected_harnesses"]
    assert any(st.get("inputs") for st in type_dec["recipe"]["steps"])

    comp = compare_strategies_on_query(REPO_ROOT, "run osint recon exif gps geojson export into geospatial gis crs check")
    assert comp["comparison"]["onto_graph_memory"]["estimated_tokens"] < comp["comparison"]["md_grep"]["estimated_tokens"]

    # Verify common-sink convergence bridging connects peer producers through harness-knowledge-graph
    conv_dec = decide_landscape(
        REPO_ROOT,
        "audit gradio blocks and mlops backprop survival cohort",
        config=DecisionConfig(emit_recipe=True),
    )
    assert conv_dec["recipe_valid"] is True
    assert "harness-interface-studio" in conv_dec["selected_harnesses"]
    assert "harness-ml-ops" in conv_dec["selected_harnesses"]
    assert "harness-knowledge-graph" in conv_dec["bridge_harnesses"]
    assert any(edge["to"] == "harness-knowledge-graph" for edge in conv_dec["snap_chain"])

    # Also test Rule 55 explicit refusal when prompt has no valid tokens
    try:
        decide_landscape(REPO_ROOT, "and the for", config=DecisionConfig())
        raise AssertionError("Expected ComposeFailure for stopword-only query")
    except Exception as exc:
        assert "at least one meaningful search token" in str(exc)
