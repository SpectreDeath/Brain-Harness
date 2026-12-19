# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for verbatim quote audits, trajectory OKF & dual-file KI staging."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from distill_core import (
    Budgets,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    export_knowledge_graph_triples,
    guarded,
    harvest_trajectory_okf,
    inspect_distill_bundle,
    run_distill_pipeline,
    stage_dual_ki_bundle,
    verify_verbatim_quotes,
)
from distill_core.io_guard import bounded_read_json


@click.group(help="Repo distiller: verbatim quote isnad, trajectory OKF & dual KI staging.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("verify-quotes")
@click.argument("raw_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--quotes-json", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=True)
@guarded
def cmd_verify_quotes(raw_dir: Path, quotes_json: Path) -> None:
    """Verify exact character offsets for cited repo quotes under raw_dir."""
    b = Budgets()
    quotes = bounded_read_json(quotes_json, b.max_bytes, operation="verify_quotes")
    emit_json(verify_verbatim_quotes(raw_dir, quotes, budgets=b, source_label=str(raw_dir)))


@cli.command("harvest-trajectory")
@click.argument("trajectory_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_harvest_trajectory(trajectory_json: Path) -> None:
    """Extract failing->recovered motifs via overlapping k-step trajectory indexing."""
    b = Budgets()
    events = bounded_read_json(trajectory_json, b.max_bytes, operation="harvest_trajectory")
    emit_json(harvest_trajectory_okf(events, budgets=b, source_label=str(trajectory_json)))


@cli.command("stage-ki")
@click.argument("ki_spec_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--verified", is_flag=True, default=False, help="Explicitly assert that cited sources have been verified (defaults to PENDING_REVIEW).")
@guarded
def cmd_stage_ki(ki_spec_json: Path, verified: bool) -> None:
    """Stage dual-file KI (.md narrative + .meta.json) payload in memory for human review."""
    spec = bounded_read_json(ki_spec_json, Budgets().max_bytes, operation="stage_ki")
    emit_json(stage_dual_ki_bundle(spec, isnad_verified=verified, source_label=str(ki_spec_json)))


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_inspect_bundle(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_distill_bundle(bundle, verify=True))


@cli.command("kg-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_kg_export(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="kg_export")
    emit_json(export_knowledge_graph_triples(bundle))


@cli.command("run-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest: Path, detail: str, output: Path | None) -> None:
    """Run the end-to-end repository and trajectory distillation pipeline."""
    report = run_distill_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
