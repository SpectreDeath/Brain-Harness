"""Tests for dead-end DAG rejection in validate_recipe and 6-step re_security_kg_chain wiring."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose.catalog import build_catalog  # noqa: E402
from _compose.dag_runner import validate_recipe  # noqa: E402
from _compose.io_guard import ComposeFailure  # noqa: E402


def test_re_security_kg_chain_is_6_steps_and_fuses_both_kg_exports() -> None:
    recipe_dict = json.loads((REPO_ROOT / "recipes" / "re_security_kg_chain.json").read_text(encoding="utf-8"))
    catalog_dict = build_catalog(REPO_ROOT)
    validation = validate_recipe(recipe_dict, catalog_dict)
    assert validation["valid"] is True
    assert validation["step_count"] == 6
    assert validation["terminal_steps"] == ["kg_fuse"]
    edge_pairs = {(e["from_step"], e["to_step"]) for e in validation["edges"]}
    assert ("sec_ingest_re", "sec_kg") in edge_pairs
    assert ("sec_kg", "kg_fuse") in edge_pairs
    assert ("re_kg", "kg_fuse") in edge_pairs


def test_validate_recipe_rejects_unconsumed_dead_end_step() -> None:
    catalog_dict = build_catalog(REPO_ROOT)
    dead_end_recipe = {
        "schema": "compose_core.recipe/1",
        "recipe_id": "dead_end_probe",
        "steps": [
            {
                "id": "re_triage",
                "harness": "harness-reverse-engineering",
                "args": ["triage", "conn:reverse-engineering-sample-minimal-elf"],
                "stdout_port": "envelope/1",
            },
            {
                "id": "re_sarif",
                "harness": "harness-reverse-engineering",
                "args": ["sarif-export", "${steps.re_triage.outputs.stdout}"],
                "inputs": {"envelope": {"from": "re_triage.stdout", "port": "envelope/1"}},
                "stdout_port": "sarif/2.1.0",
            },
            {
                "id": "sec_orphan",
                "harness": "harness-security-forensics",
                "args": ["ingest-sarif", "${steps.re_sarif.outputs.stdout}"],
                "inputs": {"sarif": {"from": "re_sarif.stdout", "port": "sarif/2.1.0"}},
                "stdout_port": "envelope/1",
            },
            {
                "id": "re_kg",
                "harness": "harness-reverse-engineering",
                "args": ["kg-export", "${steps.re_triage.outputs.stdout}"],
                "inputs": {"envelope": {"from": "re_triage.stdout", "port": "envelope/1"}},
                "stdout_port": "kg_triples/1",
            },
            {
                "id": "kg_fuse",
                "harness": "harness-knowledge-graph",
                "args": ["fuse", "${steps.re_kg.outputs.stdout}"],
                "inputs": {"re_triples": {"from": "re_kg.stdout", "port": "kg_triples/1"}},
                "stdout_port": "envelope/1",
            },
        ],
    }
    with pytest.raises(ComposeFailure, match="sec_orphan"):
        validate_recipe(dead_end_recipe, catalog_dict)

    # Explicit opt-in with terminal: true on every sink is allowed for multi-output DAGs
    dead_end_recipe["steps"][2]["terminal"] = True
    dead_end_recipe["steps"][4]["terminal"] = True
    ok = validate_recipe(dead_end_recipe, catalog_dict)
    assert ok["valid"] is True
    assert set(ok["terminal_steps"]) == {"sec_orphan", "kg_fuse"}


def test_synthesized_multi_sink_recipe_marks_terminal_with_reason() -> None:
    from _compose.landscape_kg import load_workspace_snapshot
    from _compose.recipe_synth import synthesize_recipe

    snap = load_workspace_snapshot(REPO_ROOT, prefer_compiled_graph=False)
    rec = synthesize_recipe(
        [
            "harness-knowledge-graph",
            "harness-ontology-spider",
            "harness-reverse-engineering",
            "harness-security-forensics",
        ],
        snap.graph,
    )
    assert rec is not None
    validation = validate_recipe(rec, snap.catalog)
    assert validation["valid"] is True
    assert len(validation["terminal_steps"]) > 1
    by_id = {st["id"]: st for st in rec["steps"]}
    for sid in validation["terminal_steps"]:
        assert by_id[sid].get("terminal") is True
        assert isinstance(by_id[sid].get("terminal_reason"), str) and by_id[sid]["terminal_reason"].strip()

    # Hand-written unmarked multi-sink recipe derived from the same steps must still be rejected
    unmarked = {
        **rec,
        "steps": [
            {k: v for k, v in st.items() if k not in {"terminal", "terminal_reason"}}
            for st in rec["steps"]
        ],
    }
    with pytest.raises(ComposeFailure, match="Unconsumed dead-end"):
        validate_recipe(unmarked, snap.catalog)
