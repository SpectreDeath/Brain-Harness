"""Offline golden-path behavioral tests for harness-self-evolution engines."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from types import ModuleType


HARNESS_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = HARNESS_ROOT / ".agents" / "skills"


def _load_script(skill: str, filename: str) -> ModuleType:
    script = SKILLS_DIR / skill / "scripts" / filename
    if str(script.parent) not in sys.path:
        sys.path.insert(0, str(script.parent))
    spec = importlib.util.spec_from_file_location(script.stem, script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[script.stem] = mod
    spec.loader.exec_module(mod)
    return mod


def test_agent_harness_architect_audit_and_bet_classification() -> None:
    aha_mod = _load_script("agent-harness-architect", "agent_harness_architect.py")
    engine = aha_mod.AgentHarnessArchitectEngine()
    bet = engine.classify_bet(bottleneck="tool_reliability", requirements=["strict_permissions"])
    assert bet.to_dict()["recommended_bet"]
    report = engine.audit(HARNESS_ROOT)
    assert report.to_dict()["five_part_audit"]["overall_score"] >= 0


def test_ai_native_harness_gates_and_drift() -> None:
    anh_mod = _load_script("ai-native-harness-engineer", "ai_native_harness.py")
    engine = anh_mod.AiNativeHarnessEngine()
    audit = engine.audit(HARNESS_ROOT)
    assert audit.to_dict()
    gates = engine.evaluate_gates(HARNESS_ROOT)
    gates_dict = gates.to_dict()
    assert "gate1_typecheck" in gates_dict and "overall_score" in gates_dict
    drift = engine.calculate_code_to_doc_drift(HARNESS_ROOT)
    assert "items" in drift.to_dict()


def test_harness_compass_validation_and_r3_merge() -> None:
    hc_mod = _load_script("harness-compass", "harness_compass_engine.py")
    engine = hc_mod.HarnessCompassEngine()
    edit = hc_mod.HarnessEdit(
        id="edit-1",
        surface=hc_mod.ComponentSurface.TOOL_IMPL,
        description="Add explicit boundary guard for relative links",
        target_file=".agents/skills/sample/scripts/guard.py",
        content="def guard() -> bool:\n    return True\n",
        action_type="modify",
        is_advisory=False,
        is_code_executable=True,
    )
    gate_res = engine.evaluate_edit(edit)
    assert gate_res.passed is True

    manifest = engine.merge(
        winner_name="structural",
        winner_score=0.92,
        winner_edits=[edit],
        loser_name="guidance",
        loser_score=0.75,
        loser_edits=[],
    )
    assert manifest.base_winner == "structural"
