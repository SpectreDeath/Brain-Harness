# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for harness-ml-ops delegating to pure-stdlib mlops_core."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

import click

_TOOLS_DIR = Path(__file__).resolve().parents[4] / "_tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from mlops_core.dataset_compute import assess_compute_budget, plan_dataset_splits  # noqa: E402
from mlops_core.deepselect import assess_deepselect_topk  # noqa: E402
from mlops_core.inference_serving import assess_kv_pool_and_moe_offload, evaluate_speculative_governor  # noqa: E402
from mlops_core.io_guard import TargetFailure, bounded_read_json  # noqa: E402
from mlops_core.neural_calc import evaluate_mlp_backprop  # noqa: E402
from mlops_core.pipeline import export_kg_triples, run_pipeline, verify_bundle  # noqa: E402
from mlops_core.survival import evaluate_survival_cohort  # noqa: E402


def _emit(payload: dict[str, Any]) -> None:
    click.echo(json.dumps(payload, indent=2, ensure_ascii=False))


def _guarded_run(fn: Any, *args: Any, **kwargs: Any) -> None:
    try:
        _emit(fn(*args, **kwargs))
    except (TargetFailure, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "failure_kind", "input")}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@click.group(help="ML Ops CLI: MLP backprop/grad checks, DeepSelect TopK bounds, survival curves, dataset shards & VRAM sizing.")
def cli() -> None:
    pass


@cli.command("run-pipeline")
@click.argument("manifest")
@click.option("--detail", default="complete")
def cmd_run_pipeline(manifest: str, detail: str) -> None:
    """Execute end-to-end ML Ops pipeline and emit sealed mlopsb:<sha256> bundle and kg_triples/1."""
    _guarded_run(run_pipeline, manifest, detail=detail)


@cli.command("eval-mlp")
@click.argument("spec")
def cmd_eval_mlp(spec: str) -> None:
    """Compute MLP analytical backprop and central finite-difference gradient check."""
    _guarded_run(lambda p: evaluate_mlp_backprop(bounded_read_json(p), target_path=p), spec)


@cli.command("topk-bounds")
@click.argument("spec")
def cmd_topk_bounds(spec: str) -> None:
    """Compute DeepSeek Sparse Attention (DSA) TopK harmonic bounds and dispatch plan."""
    _guarded_run(lambda p: assess_deepselect_topk(bounded_read_json(p), target_path=p), spec)


@cli.command("eval-survival")
@click.argument("cohort")
def cmd_eval_survival(cohort: str) -> None:
    """Fit Kaplan-Meier survival curves and two-group log-rank test over censored data."""
    _guarded_run(lambda p: evaluate_survival_cohort(bounded_read_json(p), target_path=p), cohort)


@cli.command("plan-dataset")
@click.argument("spec")
def cmd_plan_dataset(spec: str) -> None:
    """Plan dataset shards, deterministic hash splits, and duplicate leakage checks."""
    _guarded_run(lambda p: plan_dataset_splits(bounded_read_json(p), target_path=p), spec)


@cli.command("assess-compute")
@click.argument("spec")
def cmd_assess_compute(spec: str) -> None:
    """Estimate weights, KV cache, and optimizer VRAM footprint and route thinking tier."""
    _guarded_run(lambda p: assess_compute_budget(bounded_read_json(p), target_path=p), spec)


@cli.command("spec-governor")
@click.argument("spec")
def cmd_spec_governor(spec: str) -> None:
    """Evaluate adaptive speculative decoding cost/acceptance governor and optimal verify length."""
    _guarded_run(lambda p: evaluate_speculative_governor(bounded_read_json(p), target_path=p), spec)


@cli.command("kv-offload")
@click.argument("spec")
def cmd_kv_offload(spec: str) -> None:
    """Size worst-case per-rank pinned host KV pools and check MoE expert-union offload breakevens."""
    _guarded_run(lambda p: assess_kv_pool_and_moe_offload(bounded_read_json(p), target_path=p), spec)


@cli.command("inspect-bundle")
@click.argument("bundle")
def cmd_inspect_bundle(bundle: str) -> None:
    """Verify mlopsb:<sha256> bundle integrity across sealed envelopes."""
    _guarded_run(lambda p: verify_bundle((lambda r: r.get("bundle", r))(bounded_read_json(p))), bundle)


@cli.command("kg-export")
@click.argument("bundle")
def cmd_kg_export(bundle: str) -> None:
    """Project verified ML Ops bundle into mlops_core.kg_triples/1."""
    _guarded_run(lambda p: export_kg_triples((lambda r: r.get("bundle", r))(bounded_read_json(p))), bundle)


if __name__ == "__main__":
    cli()
