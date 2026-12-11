"""Tests for pure-stdlib mlops_core and CLI pipeline entrypoints."""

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

from mlops_core import (  # noqa: E402
    TargetFailure,
    assess_compute_budget,
    assess_deepselect_topk,
    evaluate_mlp_backprop,
    evaluate_survival_cohort,
    plan_dataset_splits,
    run_pipeline,
    verify_bundle,
)


def test_mlops_core_has_zero_forbidden_imports() -> None:
    forbidden = ("harness", "numpy", "scipy", "pandas", "torch", "yaml", "requests")
    for py_file in (TOOLS_DIR / "mlops_core").rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in forbidden, f"{py_file.name} imports forbidden module {root}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                assert root not in forbidden, f"{py_file.name} imports from forbidden module {root}"


def test_end_to_end_pipeline_and_tamper_detection() -> None:
    report = run_pipeline(HARNESS_ROOT / "fixtures" / "default_manifest.json")
    assert report["schema"] == "mlops_core.pipeline_report/1"
    assert report["envelope_count"] == 5
    assert report["bundle_id"].startswith("mlopsb:")
    assert verify_bundle(report["bundle"])["valid"] is True
    assert report["kg_triples"]["schema"] == "mlops_core.kg_triples/1"
    assert report["kg_triples"]["triple_count"] >= 10

    tampered = json.loads(json.dumps(report["bundle"]))
    tampered["envelopes"][0]["facets"]["mlp_backprop"]["data"]["loss"] = 999.0
    with pytest.raises(TargetFailure) as exc:
        verify_bundle(tampered)
    assert exc.value.failure_kind == "integrity"


def test_domain_evaluators_math_and_validation() -> None:
    mlp = evaluate_mlp_backprop({})["facets"]["mlp_backprop"]["data"]
    assert mlp["grad_check_passed"] is True
    assert mlp["max_relative_grad_error"] < 1e-4

    topk = assess_deepselect_topk({"batch_size": 8, "vocab_size": 65536, "topk": 2048})["facets"]["deepselect_topk"]["data"]
    assert topk["cluster_size"] == 2
    assert topk["estimated_speedup_vs_baseline"] > 1.0

    surv = evaluate_survival_cohort(json.loads((HARNESS_ROOT / "fixtures" / "survival_sample.json").read_text(encoding="utf-8")))
    sdata = surv["facets"]["survival_analysis"]["data"]
    assert sdata["overall"]["censored_count"] == 3
    assert sdata["logrank"] is not None

    ds = plan_dataset_splits({"name": "dup-test", "sample_ids": ["a", "b", "a"]})["facets"]["dataset_plan"]["data"]
    assert ds["zero_leakage"] is False and ds["duplicate_leakage_ids"] == ["a"]

    cmp_data = assess_compute_budget({"params_b": 70.0, "dtype": "bf16", "gpu_vram_gb": 80.0})["facets"]["compute_budget"]["data"]
    assert cmp_data["fits_single_gpu"] is False
    assert cmp_data["min_gpus_required"] >= 2

    with pytest.raises(TargetFailure):
        evaluate_survival_cohort({"records": [{"duration": -1.0, "event": 1}]})


def test_mlops_cli_subcommands_and_error_exit() -> None:
    cli = HARNESS_ROOT / ".agents" / "skills" / "neural-network-from-scratch" / "scripts" / "mlops_cli.py"
    p_run = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", "fixtures/default_manifest.json", "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_run.returncode == 0, p_run.stderr
    assert json.loads(p_run.stdout)["bundle_id"].startswith("mlopsb:")

    p_bad = subprocess.run(
        [sys.executable, str(cli), "eval-mlp", "fixtures/does_not_exist.json"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_bad.returncode == 2
