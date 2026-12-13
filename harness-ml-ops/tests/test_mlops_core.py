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
    assess_kv_pool_and_moe_offload,
    evaluate_mlp_backprop,
    evaluate_speculative_governor,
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


def test_speculative_governor_kv_offload_and_cli(tmp_path: Path) -> None:
    # Ratio-of-sums keeps spec ON even when 0-accept steps inflate naive per-step average above plain cost (10 ms/tok)
    steps = [
        {"kind": "plain", "ms": 8.0, "tokens": 1},
        {"kind": "plain", "ms": 8.0, "tokens": 1},
        {"kind": "plain", "ms": 8.0, "tokens": 1},  # kept plain ewma = 8.0
        {"kind": "spec", "ms": 10.0, "tokens": 4, "drafted": 4, "accepted": 3},  # warmup
        {"kind": "spec", "ms": 10.0, "tokens": 4, "drafted": 4, "accepted": 3},  # warmup
        {"kind": "spec", "ms": 14.0, "tokens": 1, "drafted": 4, "accepted": 0},
        {"kind": "spec", "ms": 14.0, "tokens": 1, "drafted": 4, "accepted": 0},
        {"kind": "spec", "ms": 10.0, "tokens": 5, "drafted": 4, "accepted": 4},
        {"kind": "spec", "ms": 14.0, "tokens": 1, "drafted": 4, "accepted": 0},
        {"kind": "spec", "ms": 14.0, "tokens": 1, "drafted": 4, "accepted": 0},
        {"kind": "spec", "ms": 10.0, "tokens": 5, "drafted": 4, "accepted": 4},
    ]
    gov = evaluate_speculative_governor({
        "steps": steps,
        "prefix_accept_probs": [0.9, 0.8, 0.7, 0.3],
        "verify_costs_ms": [10.0, 10.5, 11.0, 12.0, 18.0],
    })
    gdata = gov["facets"]["speculative_governor"]["data"]
    assert gdata["speculation_enabled"] is True
    assert gdata["spec_ms_per_tok"] < gdata["plain_ms_per_tok"]
    assert gdata["naive_mean_ms_per_tok"] > gdata["plain_ms_per_tok"]
    assert gdata["optimal_verify_length"]["optimal_k"] == 3

    # Failing batch quorum (1/4 >= 0.5 < half) disables speculation
    quorum_fail = evaluate_speculative_governor({
        "steps": steps,
        "sequence_accept_emas": [0.8, 0.1, 0.2, 0.0],
    })
    assert quorum_fail["facets"]["speculative_governor"]["data"]["speculation_enabled"] is False
    assert "batch_quorum_not_met" in quorum_fail["facets"]["speculative_governor"]["data"]["reasons"]

    # HiCache 8-rank worst-case host sizing (oversized vs fitting)
    oversized = assess_kv_pool_and_moe_offload({
        "tp_ranks": 8,
        "full_gb_per_rank": 93.09,
        "swa_gb_per_rank": 66.91,
        "draft_gb_per_rank": 58.18,
        "reserve_gb": 10.0,
        "host_available_gb": 1850.0,
    })["facets"]["kv_offload_sizing"]["data"]
    assert oversized["fits_host"] is False
    assert oversized["drafting_recommended"] is False

    fitted = assess_kv_pool_and_moe_offload({
        "tp_ranks": 8,
        "full_gb_per_rank": 74.47,
        "swa_gb_per_rank": 53.53,
        "draft_gb_per_rank": 46.54,
        "reserve_gb": 10.0,
        "host_available_gb": 1850.0,
        "expert_location": "cpu",
        "distinct_experts_plain": 8,
        "distinct_experts_verify": 14,
        "measured_draft_speedup_ratio": 1.02,
    })["facets"]["kv_offload_sizing"]["data"]
    assert fitted["fits_host"] is True
    assert fitted["expert_amplification"] == 1.75
    assert fitted["drafting_recommended"] is False

    # CLI smoke for spec-governor and kv-offload
    cli = HARNESS_ROOT / ".agents" / "skills" / "neural-network-from-scratch" / "scripts" / "mlops_cli.py"
    spec_f = tmp_path / "spec.json"
    spec_f.write_text(json.dumps({"steps": steps}), encoding="utf-8")
    p1 = subprocess.run([sys.executable, str(cli), "spec-governor", str(spec_f)], cwd=str(HARNESS_ROOT), capture_output=True, text=True, check=True)
    assert json.loads(p1.stdout)["facets"]["speculative_governor"]["data"]["action"] == "SPECULATE"

    kv_f = tmp_path / "kv.json"
    kv_f.write_text(json.dumps({"tp_ranks": 8, "full_gb_per_rank": 48.48, "swa_gb_per_rank": 111.52, "draft_gb_per_rank": 30.30, "host_available_gb": 1850.0}), encoding="utf-8")
    p2 = subprocess.run([sys.executable, str(cli), "kv-offload", str(kv_f)], cwd=str(HARNESS_ROOT), capture_output=True, text=True, check=True)
    assert json.loads(p2.stdout)["facets"]["kv_offload_sizing"]["data"]["fits_host"] is True
