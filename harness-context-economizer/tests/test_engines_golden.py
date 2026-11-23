"""Offline golden-path behavioral tests for harness-context-economizer engines."""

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


def test_context_governance_driver_and_ast_inspector() -> None:
    cgd_mod = _load_script("codebase-context-governor", "context_governance_driver.py")
    driver = cgd_mod.ContextGovernanceDriver(HARNESS_ROOT)
    stage_res, smells = driver.audit_smells(HARNESS_ROOT / "AGENTS.md")
    assert stage_res.passed is True
    assert smells == []

    tier_res, tier = driver.assess_compute_tier(0.25)
    assert tier_res.passed is True and tier

    ast_mod = _load_script("repo-doc-synchronizer", "doc_ast_inspector.py")
    inspected = ast_mod.inspect_module_ast(Path(__file__).resolve())
    assert inspected is not None


def test_headroom_salvage_and_token_economizer() -> None:
    hr_mod = _load_script("headroom-context-optimizer", "headroom_runner.py")
    salvaged = hr_mod.local_string_salvage('{"ok": true, "items": [1, 2, 3]}')
    assert "ok" in salvaged

    te_mod = _load_script("token-economizer", "token_economizer_engine.py")
    engine = te_mod.TokenEconomizerEngine()
    fact = engine.record_micro_skill_observation("check_links", success=True, assertion="Verify links cleanly")
    assert fact.key == "check_links"

    prune = engine.evaluate_tool_pruning(
        loaded_tools=["read_file", "unused_tool"],
        session_tool_history=[{"read_file": 3}, {"read_file": 2}, {"read_file": 1}],
        inapplicable_tools=["unused_tool"],
    )
    assert "unused_tool" in prune.pruned_tools

    guard = engine.evaluate_turn_guard([{"turn": 1}, {"turn": 2}], envelope_turn_p90=20)
    assert guard.action == "continue"
