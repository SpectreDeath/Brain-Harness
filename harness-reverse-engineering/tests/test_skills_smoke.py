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


def test_no_nonexistent_disassembler_decompiler_or_rol_cli_claims() -> None:
    """Negative test: core manifests, docs, and skills must not claim nonexistent tools/CLIs."""
    forbidden_tokens = (
        "binary_disassembly",
        "rol_reconstruction_proofs",
        "batch_decompile",
        "jadx_decompile",
        "rea_toolkit_engine.py",
        "harness rea inspect",
        "harness rol ingest",
        "harness facet compare",
        "rol_engine.py verify",
        "rol_engine.py ingest",
        "facet_engine.py verify",
        "facet_engine.py compare",
        "rol_bundle",
    )
    checked_files = [
        HARNESS_ROOT / "CARD.md",
        HARNESS_ROOT / "microkernel.json",
        HARNESS_ROOT / "README.md",
        HARNESS_ROOT / "dock.yaml",
        HARNESS_ROOT / "_shared" / "voice.md",
        HARNESS_ROOT / "docs" / "ARCHITECTURE.md",
        HARNESS_ROOT / "docs" / "USE_CASES.md",
        HARNESS_ROOT / "stages" / "01_research" / "CONTEXT.md",
        HARNESS_ROOT / "stages" / "02_draft" / "CONTEXT.md",
        SKILLS_DIR / "rea-reverse-engineering" / "SKILL.md",
        SKILLS_DIR / "rea-reverse-engineering" / "references" / "routing-matrix.md",
        SKILLS_DIR / "reconstruction-obligation-ledger" / "SKILL.md",
        SKILLS_DIR / "reconstruction-obligation-ledger" / "CARD.md",
        SKILLS_DIR / "differential-facet-verifier" / "SKILL.md",
    ]
    for path in checked_files:
        text = path.read_text(encoding="utf-8")
        for token in forbidden_tokens:
            assert token not in text, f"{path.relative_to(HARNESS_ROOT)} still claims nonexistent {token!r}"
