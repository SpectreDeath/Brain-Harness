"""Tests for pure-stdlib _tools/rel_core and rel_cli.py."""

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

from rel_core import (
    TargetFailure,
    audit_uncertainty_3layer,
    compute_calibration_report,
    evaluate_5level_reliability,
    evaluate_confidence_band,
    inspect_rel_bundle,
    paired_t_test_regression,
    run_rel_pipeline,
)


def test_calibration_ece_brier_and_aspest_band() -> None:
    assert evaluate_confidence_band(0.42)["action"] == "ABSTAIN"
    assert evaluate_confidence_band(0.65)["action"] == "ESCALATE_HUMAN"
    assert evaluate_confidence_band(0.91)["action"] == "ACCEPT"

    cal = json.loads((HARNESS_ROOT / "fixtures" / "calibration.json").read_text(encoding="utf-8"))
    env = compute_calibration_report(cal["probabilities"], cal["labels"])
    m = env["facets"]["calibration_metrics"]["data"]
    assert m["accuracy"] == 1.0
    assert m["ece"] < 0.25
    assert m["brier_score"] < 0.1


def test_uncertainty_3layer_and_overconfidence_interception() -> None:
    u = audit_uncertainty_3layer(
        top_probs=[0.55, 0.45],
        rollout_answers=["yes", "no", "maybe"],
        response_text="This is 100% guaranteed to work.",
    )
    d = u["facets"]["uncertainty_interception"]["data"]
    assert d["overconfidence_mismatch"] is True
    assert d["intercepted"] is True
    assert d["band_decision"]["action"] == "ABSTAIN"


def test_paired_ttest_and_5level_gate() -> None:
    reg = paired_t_test_regression([0.85, 0.87, 0.86, 0.88], [0.60, 0.61, 0.59, 0.62])
    assert reg["facets"]["paired_regression"]["data"]["verdict"] == "REGRESSION"

    blk = evaluate_5level_reliability({"levels": {"L1_structural": 0.9, "L2_contract": 0.4}})
    assert blk["facets"]["reliability_gate"]["data"]["release_gate"] == "BLOCK"


def test_bundle_tamper_and_pipeline_cli() -> None:
    report = run_rel_pipeline(HARNESS_ROOT / "fixtures" / "rel_manifest.json")
    assert report["case_id"] == "REL-DEMO-001"
    assert report["gate_summary"]["release_gate"] == "PASS"
    assert report["regression_summary"]["verdict"] == "UPLIFT"
    assert report["kg_triples"]["schema"] == "rel_core.kg_triples/1"

    info = inspect_rel_bundle(report["bundle"], verify=True)
    assert info["envelope_count"] == 4

    report["bundle"]["envelopes"][0]["artifact"]["path"] = "tampered"
    with pytest.raises(TargetFailure):
        inspect_rel_bundle(report["bundle"], verify=True)

    cli = HARNESS_ROOT / ".agents" / "skills" / "agentic-reliability-harness" / "scripts" / "rel_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", str(HARNESS_ROOT / "fixtures" / "rel_manifest.json"), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["case_id"] == "REL-DEMO-001"
