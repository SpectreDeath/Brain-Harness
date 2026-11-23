"""Offline golden-path behavioral tests for harness-kernel-plugin-dev engines."""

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


def test_plugin_auditor_ast_and_dag(tmp_path: Path) -> None:
    pa_mod = _load_script("plugin-seam-and-mirror-auditor", "plugin_auditor.py")
    sample = tmp_path / "sample_mod.py"
    sample.write_text('def hello(name: str) -> str:\n    return f"hi {name}"\n', encoding="utf-8")
    funcs = pa_mod.extract_ast_functions(sample)
    assert "hello" in funcs

    dag = pa_mod.audit_dag([])
    assert dag.cycles_detected == []


def test_pre_commit_security_engine_scan_and_sarif() -> None:
    sec_mod = _load_script("pre-commit-security-guard", "pre_commit_security_engine.py")
    engine = sec_mod.PreCommitSecurityGuardEngine(use_native_devskim=False, use_native_gitleaks=False)

    clean_findings = engine.scan_code("def add(a: int, b: int) -> int:\n    return a + b\n", "clean.py")
    assert clean_findings == []

    vuln_findings = engine.scan_code("import subprocess\nsubprocess.run('echo hi', shell=True)\n", "risky.py")
    assert len(vuln_findings) >= 1

    sarif = engine.export_sarif(
        sec_mod.ScanReport(
            target="risky.py",
            passed=False,
            total_files_scanned=1,
            findings=tuple(vuln_findings),
            duration_ms=1.0,
        )
    )
    assert sarif.version == "2.1.0"
    assert sec_mod.calculate_shannon_entropy("aaaa") == 0.0
