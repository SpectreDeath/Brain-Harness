"""Tests for pure-stdlib _tools/kpd_core and kpd_cli.py."""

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

from kpd_core import (
    TargetFailure,
    audit_ast_manifest_mirror,
    audit_ioc_seam_dag,
    audit_kernel_driver_facet,
    audit_python_architecture,
    inspect_kpd_bundle,
    run_kpd_pipeline,
    scan_shift_left_text,
)


def test_ioc_dag_cycle_and_mirror_drift() -> None:
    cyclic = audit_ioc_seam_dag([
        {"name": "a", "provides": ["sa"], "requires": ["sb"]},
        {"name": "b", "provides": ["sb"], "requires": ["sa"]},
        {"name": "c", "provides": [], "requires": ["missing_svc"]},
    ])
    d = cyclic["facets"]["ioc_seam_dag"]["data"]
    assert d["valid"] is False
    assert set(d["cyclic_nodes"]) == {"a", "b"}
    assert len(d["dangling_requirements"]) == 1

    drift = audit_ast_manifest_mirror("def foo():\n    pass\n", ["foo", "bar_missing"])
    assert drift["facets"]["ast_mirror"]["data"]["in_sync"] is False
    assert drift["facets"]["ast_mirror"]["data"]["missing_in_code"] == ["bar_missing"]


def test_dataclass_rule12_and_shift_left_gate() -> None:
    bad_dc = audit_python_architecture(
        "from dataclasses import dataclass\nfrom os import *\n@dataclass\nclass Bad:\n    x: int\n"
    )
    rules = {v["rule_id"] for v in bad_dc["facets"]["dataclass_audit"]["data"]["violations"]}
    assert {"RULE12-SLOTS", "RULE12-FROZEN", "RULE57-WILDCARD"}.issubset(rules)

    sl = scan_shift_left_text("x = eval(y)  # noqa\n")
    s_data = sl["facets"]["shift_left_gate"]["data"]
    assert s_data["passed"] is False
    assert {f["rule_id"] for f in s_data["findings"]} == {"KPD-SAST-001", "KPD-SUP-001"}


def test_kernel_driver_policy_and_pipeline_cli() -> None:
    drv = audit_kernel_driver_facet({
        "driver_kind": "linux_ko",
        "modinfo": {"license": "Proprietary"},
        "ksymtab_gpl": ["usb_register_driver"],
    })
    assert drv["facets"]["kernel_driver_policy"]["data"]["warning_count"] == 1

    report = run_kpd_pipeline(HARNESS_ROOT / "fixtures" / "kpd_manifest.json")
    assert report["case_id"] == "KPD-DEMO-001"
    assert report["dag_summary"]["valid"] is True
    assert report["mirror_summary"]["in_sync"] is True
    assert report["arch_violations"] == 0
    assert report["shift_left_findings"] == 0
    assert report["kg_triples"]["schema"] == "kpd_core.kg_triples/1"

    info = inspect_kpd_bundle(report["bundle"], verify=True)
    assert info["envelope_count"] == 5

    report["bundle"]["envelopes"][0]["artifact"]["path"] = "tampered"
    with pytest.raises(TargetFailure):
        inspect_kpd_bundle(report["bundle"], verify=True)

    cli = HARNESS_ROOT / ".agents" / "skills" / "plugin-seam-and-mirror-auditor" / "scripts" / "kpd_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", str(HARNESS_ROOT / "fixtures" / "kpd_manifest.json"), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["case_id"] == "KPD-DEMO-001"
