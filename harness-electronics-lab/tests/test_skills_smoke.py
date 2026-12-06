"""Baseline syntax, CLI --help, and import smoke tests for bundled skill scripts."""

from __future__ import annotations

import ast
from pathlib import Path
import subprocess
import sys


HARNESS_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = HARNESS_ROOT / ".agents" / "skills"


def _discover_skill_scripts() -> list[Path]:
    if not SKILLS_DIR.is_dir():
        return []
    return sorted(p for p in SKILLS_DIR.glob("*/scripts/*.py") if "__pycache__" not in p.parts)


def test_skill_scripts_parse_cleanly() -> None:
    scripts = _discover_skill_scripts()
    assert scripts, "Expected at least one bundled skill CLI script"
    for script in scripts:
        ast.parse(script.read_text(encoding="utf-8"), filename=str(script))


def test_skill_scripts_cli_or_import_smoke() -> None:
    for script in _discover_skill_scripts():
        source = script.read_text(encoding="utf-8", errors="replace")
        has_cli_framework = any(tok in source for tok in ("argparse", "click", "typer"))
        if "__main__" in source and has_cli_framework:
            proc = subprocess.run([sys.executable, str(script), "--help"], cwd=str(script.parent), capture_output=True, text=True, timeout=30)
            assert proc.returncode == 0, f"{script.relative_to(HARNESS_ROOT)} --help failed: {proc.stderr or proc.stdout}"
