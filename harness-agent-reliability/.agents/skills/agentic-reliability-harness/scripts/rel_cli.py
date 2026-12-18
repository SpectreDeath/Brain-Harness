# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for UQ calibration, 3-layer uncertainty interception & 5-level reliability gates."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from rel_core import (
    Budgets,
    audit_uncertainty_3layer,
    compute_calibration_report,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    evaluate_aa_keep_gate,
    export_knowledge_graph_triples,
    guarded,
    inspect_rel_bundle,
    paired_t_test_regression,
    classify_failure_retry,
    audit_retry_trace,
    run_rel_pipeline,
    verify_independence_and_status,
)
from rel_core.io_guard import bounded_read_json


@click.group(help="Agent reliability evaluation, ECE/Brier calibration, ASPEST bands & paired t-tests.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("calibrate")
@click.argument("calibration_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_calibrate(calibration_json: Path, output: Path | None) -> None:
    """Compute ECE, Brier decomposition & selectivity curve from probabilities and labels."""
    data = bounded_read_json(calibration_json, Budgets().max_bytes, operation="calibrate")
    emit_json(compute_calibration_report(data["probabilities"], data["labels"], source_label=str(calibration_json)), output)


@cli.command("audit-uncertainty")
@click.argument("uncertainty_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_audit_uncertainty(uncertainty_json: Path, output: Path | None) -> None:
    """Run 3-layer logit/semantic/hedge uncertainty interception."""
    data = bounded_read_json(uncertainty_json, Budgets().max_bytes, operation="audit_uncertainty")
    emit_json(audit_uncertainty_3layer(top_probs=data["top_probs"], rollout_answers=data["rollout_answers"], response_text=str(data.get("response_text") or ""), source_label=str(uncertainty_json)), output)


@cli.command("paired-ttest")
@click.argument("regression_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_paired_ttest(regression_json: Path, output: Path | None) -> None:
    """Run paired t-test regression gating between baseline and candidate golden scores."""
    data = bounded_read_json(regression_json, Budgets().max_bytes, operation="paired_ttest")
    emit_json(paired_t_test_regression(data["baseline"], data["candidate"], source_label=str(regression_json)), output)


def _strict_bool(value: object, *, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off"):
            return False
    raise ValueError(f"Expected boolean, got {value!r}")


@cli.command("aa-keep-gate")
@click.argument("keep_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_aa_keep_gate(keep_json: Path, output: Path | None) -> None:
    """Gate candidate promotion using an A/A-calibrated noise floor, unanimity, and fresh confirmation."""
    data = bounded_read_json(keep_json, Budgets().max_bytes, operation="aa_keep_gate")
    env = evaluate_aa_keep_gate(
        aa_deltas=data.get("aa_deltas") or (),
        aa_ratios=data.get("aa_ratios") or (),
        discovery_gains=data.get("discovery_gains") or (),
        confirmation_gains=data.get("confirmation_gains") or (),
        candidate_aa_deltas=data.get("candidate_aa_deltas") or (),
        candidate_aa_ratios=data.get("candidate_aa_ratios") or (),
        cold_compile_seconds=data.get("cold_compile_seconds"),
        max_cold_compile_seconds=data.get("max_cold_compile_seconds"),
        min_floor=float(data.get("min_floor", 0.0)),
        min_runs=int(data.get("min_runs", 3)),
        require_unanimous=_strict_bool(data.get("require_unanimous"), default=True),
        stability_limit=data.get("stability_limit"),
        source_label=str(keep_json),
    )
    emit_json(env, output)


@cli.command("audit-independence")
@click.argument("audit_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_audit_independence(audit_json: Path, output: Path | None) -> None:
    """Audit verifier independence classes, provider correlation, artifact digests & result confirmation status."""
    data = bounded_read_json(audit_json, Budgets().max_bytes, operation="audit_independence")
    env = verify_independence_and_status(
        data["target_record"],
        data.get("verifications") or (),
        participants=data.get("participants"),
        source_label=str(audit_json),
    )
    emit_json(env, output)


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_inspect_bundle(bundle_file: Path, output: Path | None) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_rel_bundle(bundle, verify=True), output)


@cli.command("kg-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_kg_export(bundle_file: Path, output: Path | None) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="kg_export")
    emit_json(export_knowledge_graph_triples(bundle), output)


@cli.command("run-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest: Path, detail: str, output: Path | None) -> None:
    """Run the end-to-end reliability, calibration & uncertainty pipeline."""
    report = run_rel_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("classify-retry")
@click.argument("spec_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_classify_retry(spec_json: Path) -> None:
    """Classify error/refusal retry eligibility and enforce fail-closed safety refusal rules."""
    data = bounded_read_json(spec_json, Budgets().max_bytes, operation="classify_retry")
    if isinstance(data, dict) and "events" in data:
        emit_json(audit_retry_trace(data["events"], max_retries=int(data.get("max_retries", 5)), source_label=str(spec_json)))
    else:
        emit_json(
            classify_failure_retry(
                data.get("error_code"),
                http_status=data.get("http_status"),
                is_safety_refusal=_strict_bool(data.get("is_safety_refusal"), default=False),
                attempt=int(data.get("attempt", 1)),
                max_retries=int(data.get("max_retries", 5)),
                source_label=str(spec_json),
            )
        )


if __name__ == "__main__":
    cli()
