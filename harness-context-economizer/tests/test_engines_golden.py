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
    ast_mod = _load_script("repo-doc-synchronizer", "doc_ast_inspector.py")
    inspected = ast_mod.inspect_module_ast(Path(__file__).resolve())
    assert inspected is not None


def test_headroom_salvage_and_token_economizer() -> None:
    hr_mod = _load_script("headroom-context-optimizer", "headroom_runner.py")
    salvaged = hr_mod.local_string_salvage('{"ok": true, "items": [1, 2, 3]}')
    assert "ok" in salvaged
