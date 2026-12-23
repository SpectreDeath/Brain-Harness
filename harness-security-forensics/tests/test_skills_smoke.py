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
    assert scripts, "Expected skill scripts under SKILLS_DIR"
    for script in scripts:
        ast.parse(script.read_text(encoding="utf-8"), filename=str(script))


def test_skill_scripts_cli_or_import_smoke() -> None:
    for script in _discover_skill_scripts():
        source = script.read_text(encoding="utf-8", errors="replace")
        has_cli_framework = any(tok in source for tok in ("argparse", "click", "typer"))
        if "__main__" in source and has_cli_framework:
            proc = subprocess.run([sys.executable, str(script), "--help"], cwd=str(script.parent), capture_output=True, text=True, timeout=30)
            assert proc.returncode == 0, f"{script.relative_to(HARNESS_ROOT)} --help failed: {proc.stderr or proc.stdout}"
        elif "__main__" in source and "sys.argv" not in source:
            proc = subprocess.run([sys.executable, str(script)], cwd=str(script.parent), capture_output=True, text=True, timeout=30)
            assert proc.returncode == 0, f"{script.relative_to(HARNESS_ROOT)} failed: {proc.stderr or proc.stdout}"
        elif (script.parent / "__init__.py").is_file() and (
            script.stem == "__init__" or "from ." in source or "import ." in source
        ):
            pkg_parent = str(script.parent.parent)
            mod_name = "scripts" if script.stem == "__init__" else f"scripts.{script.stem}"
            code = f"import importlib, sys; sys.path.insert(0, {pkg_parent!r}); importlib.import_module({mod_name!r})"
            proc = subprocess.run([sys.executable, "-c", code], cwd=str(script.parent.parent), capture_output=True, text=True, timeout=30)
            assert proc.returncode == 0, f"{script.relative_to(HARNESS_ROOT)} import failed: {proc.stderr}"
        else:
            code = (
                "import importlib.util, sys; "
                f"sys.path.insert(0, {str(script.parent)!r}); "
                f"spec = importlib.util.spec_from_file_location('smoke_mod', {str(script)!r}); "
                "mod = importlib.util.module_from_spec(spec); "
                "sys.modules['smoke_mod'] = mod; "
                "spec.loader.exec_module(mod)"
            )
            proc = subprocess.run([sys.executable, "-c", code], cwd=str(script.parent), capture_output=True, text=True, timeout=30)
            assert proc.returncode == 0, f"{script.relative_to(HARNESS_ROOT)} import failed: {proc.stderr}"


def test_no_nonexistent_mantis_cli_and_prose_only_skills_marked() -> None:
    """Negative test: block nonexistent mantis/rea/facet CLI claims and require prose-only disclosure."""
    forbidden_mantis = (
        "10-Stage Autonomous Review Lifecycle",
        "10-Stage Mantis Review Pipeline",
        "harness mantis",
        "history-scan",
        "dir-summary",
        "plan-review",
        "critic-filter",
        "chain-exploits",
        "calibrate-risk",
        "mantis-review-<report_id>.html",
    )
    for rel in ("mantis-security-review/SKILL.md", "mantis-security-review/CARD.md"):
        text = (SKILLS_DIR / rel).read_text(encoding="utf-8")
        for token in forbidden_mantis:
            assert token not in text, f"{rel} still claims nonexistent {token!r}"

    forbidden_cli = ("harness mantis", "harness facet", "harness rea")
    for skill_dir in sorted(p for p in SKILLS_DIR.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()):
        skill_text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        for token in forbidden_cli:
            assert token not in skill_text, f"{skill_dir.name}/SKILL.md still claims nonexistent {token!r}"
        scripts = list((skill_dir / "scripts").glob("*.py")) if (skill_dir / "scripts").is_dir() else []
        if not scripts:
            assert "prose-only" in skill_text.lower(), (
                f"Prose-only skill {skill_dir.name}/SKILL.md must explicitly declare prose-only status"
            )
