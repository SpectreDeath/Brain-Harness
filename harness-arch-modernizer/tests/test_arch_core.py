"""Tests for pure-stdlib _tools/arch_core and arch_cli.py."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from arch_core import (
    TargetFailure,
    analyze_python_module_metrics,
    export_mermaid_dag,
    inspect_arch_bundle,
    map_causal_dependency_dag,
    plan_monolith_decomposition,
    run_arch_pipeline,
    scan_monolith_hotspots,
)


def test_monolith_scanner_and_metrics() -> None:
    env = scan_monolith_hotspots(HARNESS_ROOT / "fixtures" / "sample_pkg", line_threshold=10)
    data = env["facets"]["monolith_hotspots"]["data"]
    assert data["scanned_files"] == 2
    assert data["hotspot_count"] >= 1

    deep = analyze_python_module_metrics("def f(x):\n  if x:\n    for i in range(x):\n      if i:\n        while i:\n          return i\n", line_threshold=200)
    assert deep["max_nesting_depth"] == 4


def test_causal_dag_blast_radius_and_cycles(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("import b\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("import a\n", encoding="utf-8")
    cyc = map_causal_dependency_dag(tmp_path)
    assert cyc["facets"]["causal_dag"]["data"]["acyclic"] is False
    assert cyc["facets"]["causal_dag"]["data"]["cycle_count"] >= 1

    pkg_dag = map_causal_dependency_dag(HARNESS_ROOT / "fixtures" / "sample_pkg")
    d = pkg_dag["facets"]["causal_dag"]["data"]
    assert d["acyclic"] is True
    assert d["edge_count"] == 1
    assert "flowchart LR" in export_mermaid_dag(pkg_dag)


def test_decomposition_planner_and_pipeline_cli() -> None:
    src = (HARNESS_ROOT / "fixtures" / "sample_pkg" / "service.py").read_text(encoding="utf-8")
    blocked = plan_monolith_decomposition(src, characterization_tests=[])
    assert blocked["facets"]["decomposition_plan"]["data"]["safe_to_refactor"] is False
    assert blocked["facets"]["decomposition_plan"]["data"]["cluster_count"] == 2

    report = run_arch_pipeline(HARNESS_ROOT / "fixtures" / "arch_manifest.json")
    assert report["case_id"] == "ARCH-DEMO-001"
    assert report["split_summary"]["safe_to_refactor"] is True
    assert report["kg_triples"]["schema"] == "arch_core.kg_triples/1"

    info = inspect_arch_bundle(report["bundle"], verify=True)
    assert info["envelope_count"] == 3

    report["bundle"]["envelopes"][0]["artifact"]["path"] = "tampered"
    with pytest.raises(TargetFailure):
        inspect_arch_bundle(report["bundle"], verify=True)

    cli = HARNESS_ROOT / ".agents" / "skills" / "architecture-deepening-workflow" / "scripts" / "arch_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", str(HARNESS_ROOT / "fixtures" / "arch_manifest.json"), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["case_id"] == "ARCH-DEMO-001"


def test_arch_subcommands_and_error_refusals(tmp_path: Path) -> None:
    # Real non-fixture package with deep nesting & large module triggers hotspots and DAG mapping cleanly
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    big_fn = "def helper():\n    return 1\n\ndef monolith(x):\n" + ("    x += 1\n" * 18) + "    return x\n"
    (pkg / "big.py").write_text(big_fn, encoding="utf-8")
    (pkg / "caller.py").write_text("import big\n\ndef entry():\n    return big.monolith(1)\n", encoding="utf-8")
    bad_py = tmp_path / "broken.py"
    bad_py.write_text("def broken(:\n", encoding="utf-8")

    with pytest.raises(TargetFailure):
        plan_monolith_decomposition(bad_py.read_text(encoding="utf-8"))

    cli = HARNESS_ROOT / ".agents" / "skills" / "architecture-deepening-workflow" / "scripts" / "arch_cli.py"
    hot = subprocess.run(
        [sys.executable, str(cli), "scan-hotspots", str(pkg), "--threshold", "10"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert hot.returncode == 0, hot.stderr
    assert json.loads(hot.stdout)["facets"]["monolith_hotspots"]["data"]["hotspot_count"] >= 1

    dag = subprocess.run(
        [sys.executable, str(cli), "map-dag", str(pkg)],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert dag.returncode == 0, dag.stderr
    assert json.loads(dag.stdout)["facets"]["causal_dag"]["data"]["acyclic"] is True

    split = subprocess.run(
        [sys.executable, str(cli), "plan-split", str(pkg / "big.py"), "--test", "tests/test_big.py"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert split.returncode == 0, split.stderr
    assert json.loads(split.stdout)["facets"]["decomposition_plan"]["data"]["safe_to_refactor"] is True
