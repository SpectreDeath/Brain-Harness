"""Tests for pure-stdlib uiux_core pipeline, CLI subcommands, tamper detection, and purity."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from uiux_core import TargetFailure, run_pipeline, verify_bundle  # noqa: E402

CLI = HARNESS_ROOT / ".agents" / "skills" / "ui-ux-pattern-architect" / "scripts" / "ui_ux_cli.py"


def test_uiux_core_and_cli_are_pure_stdlib() -> None:
    stdlib = sys.stdlib_module_names
    files = list((TOOLS_DIR / "uiux_core").rglob("*.py")) + [CLI]
    for py_file in files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top in stdlib or top == "uiux_core", f"{py_file.name} imports non-stdlib {top!r}"
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                top = node.module.split(".")[0]
                assert top in stdlib or top in ("uiux_core", "__future__"), f"{py_file.name} imports non-stdlib {top!r}"


def test_pipeline_and_bundle_tamper_detection() -> None:
    report = run_pipeline(HARNESS_ROOT / "fixtures" / "default_manifest.json", detail="complete")
    assert report["schema"] == "uiux_core.pipeline_report/1"
    assert report["bundle_id"].startswith("uiuxb:")
    assert report["envelope_count"] == 3
    assert report["triple_count"] >= 20
    assert verify_bundle(report["bundle"])["valid"] is True
    assert report["kg_triples"]["schema"] == "uiux_core.kg_triples/1"

    tampered = json.loads(json.dumps(report["bundle"]))
    tampered["envelopes"][1]["facets"]["a11y_gates"]["data"]["total_violations"] = 99
    with pytest.raises(TargetFailure) as exc:
        verify_bundle(tampered)
    assert exc.value.failure_kind == "integrity"


def test_cli_commands_and_failing_a11y_gate(tmp_path: Path) -> None:
    p_list = subprocess.run([sys.executable, str(CLI), "list-patterns"], cwd=str(HARNESS_ROOT), capture_output=True, text=True, check=False)
    assert p_list.returncode == 0, p_list.stderr
    assert json.loads(p_list.stdout)["match_count"] == 12

    p_look = subprocess.run([sys.executable, str(CLI), "lookup-pattern", "dialog"], cwd=str(HARNESS_ROOT), capture_output=True, text=True, check=False)
    assert p_look.returncode == 0, p_look.stderr
    assert json.loads(p_look.stdout)["pattern"]["id"] == "dialog"

    p_pass = subprocess.run(
        [sys.executable, str(CLI), "check-a11y", "fixtures/a11y_pass_sample.json", "--gate"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_pass.returncode == 0, p_pass.stderr

    # Strict 44px gate must exit 1 on 28x28px target
    p_fail = subprocess.run(
        [sys.executable, str(CLI), "check-a11y", "fixtures/a11y_pass_sample.json", "--strict", "--gate"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_fail.returncode == 1
    assert json.loads(p_fail.stdout)["facets"]["a11y_gates"]["data"]["gate_passed"] is False

    # Run pipeline, inspect bundle, and export KG triples
    p_run = subprocess.run(
        [sys.executable, str(CLI), "run-pipeline", "fixtures/default_manifest.json", "--detail", "complete"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_run.returncode == 0, p_run.stderr
    rep_file = tmp_path / "report.json"
    rep_file.write_text(p_run.stdout, encoding="utf-8")

    p_ins = subprocess.run([sys.executable, str(CLI), "inspect-bundle", str(rep_file)], cwd=str(HARNESS_ROOT), capture_output=True, text=True, check=False)
    assert p_ins.returncode == 0, p_ins.stderr
    assert json.loads(p_ins.stdout)["valid"] is True

    p_kg = subprocess.run([sys.executable, str(CLI), "kg-export", str(rep_file)], cwd=str(HARNESS_ROOT), capture_output=True, text=True, check=False)
    assert p_kg.returncode == 0, p_kg.stderr
    assert json.loads(p_kg.stdout)["schema"] == "uiux_core.kg_triples/1"

    # Empty manifest rejected cleanly
    empty_file = tmp_path / "empty.json"
    empty_file.write_text("{}", encoding="utf-8")
    p_empty = subprocess.run([sys.executable, str(CLI), "run-pipeline", str(empty_file)], cwd=str(HARNESS_ROOT), capture_output=True, text=True, check=False)
    assert p_empty.returncode == 2

    # Empty a11y spec must fail closed under --gate (exit 1, gate_passed=False)
    p_a11y_empty = subprocess.run(
        [sys.executable, str(CLI), "check-a11y", str(empty_file), "--gate"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_a11y_empty.returncode == 1
    assert json.loads(p_a11y_empty.stdout)["facets"]["a11y_gates"]["data"]["gate_passed"] is False
