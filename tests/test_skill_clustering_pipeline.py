"""Contract tests for cluster pipeline ordering, router affinity, and connectedness metrics."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import pytest

from harness.services.skill_clustering.engine.emergent import synthesize_cluster_capabilities
from harness.services.skill_clustering.engine.pipeline import (
    compute_pipeline_connectedness,
    order_cluster_pipeline,
)


@dataclass
class _StubSkill:
    name: str
    dependencies: list[str] = field(default_factory=list)
    disable_model_invocation: bool = False
    target: str = "Execute step."
    description: str = "Execute step."
    anti_patterns: list[object] = field(default_factory=list)
    invariants: list[object] = field(default_factory=list)


@pytest.mark.unit
def test_multi_root_dag_preserves_chain_adjacency() -> None:
    """Multi-root cluster must emit the longest connected chain before moving to other roots."""
    skills = {
        "root_a": _StubSkill("root_a"),
        "leaf_a": _StubSkill("leaf_a", dependencies=["root_a"]),
        "root_b": _StubSkill("root_b"),
        "mid_b": _StubSkill("mid_b", dependencies=["root_b"]),
        "leaf_b": _StubSkill("leaf_b", dependencies=["mid_b"]),
        "root_c": _StubSkill("root_c"),
        "root_d": _StubSkill("root_d"),
        "root_e": _StubSkill("root_e"),
    }
    members = sorted(skills.keys())
    ordered = order_cluster_pipeline(members, skills, hub_skill="root_a")

    assert ordered[:3] == ["root_b", "mid_b", "leaf_b"]
    conn = compute_pipeline_connectedness(ordered, skills)
    assert conn > 0.5, f"Expected multi-root chain connectedness > 0.5, got {conn} ({ordered})"


@pytest.mark.unit
def test_router_centered_cluster_preserves_two_hop_connectedness() -> None:
    """Stripping disable_model_invocation router hubs must retain 2-hop co-routing connectedness."""
    skills = {
        "ask_router": _StubSkill(
            "ask_router",
            dependencies=["alpha", "beta", "gamma", "delta"],
            disable_model_invocation=True,
        ),
        "alpha": _StubSkill("alpha"),
        "beta": _StubSkill("beta"),
        "gamma": _StubSkill("gamma"),
        "delta": _StubSkill("delta"),
    }
    members = list(skills.keys())
    caps = synthesize_cluster_capabilities(
        skills=skills,
        members=members,
        cluster_id="cluster_router_test",
        hub_skill="ask_router",
        primary_domain="general",
    )
    assert len(caps) == 1
    cap = caps[0]
    assert cap.invocation_mode == "autonomous"
    assert "ask_router" not in cap.recommended_pipeline
    assert cap.pipeline_connectedness > 0.5
    assert compute_pipeline_connectedness(
        cap.recommended_pipeline, skills, router_members=["ask_router"]
    ) == cap.pipeline_connectedness


@pytest.mark.unit
def test_skill_clustering_submodules_obey_rule11_line_budget() -> None:
    """Every module under src/harness/services/skill_clustering/ must remain <= 200 lines."""
    base = Path(__file__).resolve().parent.parent / "src" / "harness" / "services" / "skill_clustering"
    py_files = sorted(base.rglob("*.py"))
    assert py_files, "Expected skill_clustering python modules"
    over_limit = [
        (p.relative_to(base).as_posix(), len(p.read_text(encoding="utf-8").splitlines()))
        for p in py_files
        if len(p.read_text(encoding="utf-8").splitlines()) > 200
    ]
    assert not over_limit, f"Modules exceeding 200-line ceiling: {over_limit}"
