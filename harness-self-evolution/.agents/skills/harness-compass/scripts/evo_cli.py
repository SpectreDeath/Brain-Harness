# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for 5-part harness diagnostics, Compass R3 & endogenous reflection."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from evo_core import (
    Budgets,
    configure_utf8_streams,
    deliver_budgeted_result,
    diagnose_harness_directory,
    emit_json,
    evaluate_compass_r3_candidates,
    export_knowledge_graph_triples,
    guarded,
    inspect_evo_bundle,
    reflect_file,
    run_evo_pipeline,
)
from evo_core.io_guard import bounded_read_json


@click.group(help="Self-evolution: 5-part/4-gate diagnostics, Compass R3 & endogenous reflection.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("diagnose-harness")
@click.argument("harness_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@guarded
def cmd_diagnose(harness_dir: Path) -> None:
    """Audit a materialized harness directory against 5-part & 4-gate invariants."""
    emit_json(diagnose_harness_directory(harness_dir))


@cli.command("eval-compass")
@click.argument("candidates_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_eval_compass(candidates_json: Path) -> None:
    """Evaluate evolutionary mutations under HarnessCompass & R3 veto gates."""
    data = bounded_read_json(candidates_json, Budgets().max_bytes, operation="eval_compass")
    cands = data["candidates"] if isinstance(data, dict) else data
    emit_json(evaluate_compass_r3_candidates(cands, source_label=str(candidates_json)))


@cli.command("reflect")
@click.argument("trajectories_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--min-recurrence", type=int, default=2, show_default=True)
@guarded
def cmd_reflect(trajectories_json: Path, min_recurrence: int) -> None:
    """Extract recurring failure motifs and stage non-auto-adopted proposal drafts."""
    emit_json(reflect_file(trajectories_json, min_recurrence=min_recurrence, budgets=Budgets()))


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_inspect_bundle(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_evo_bundle(bundle, verify=True))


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
    """Run the end-to-end self-evolution pipeline."""
    report = run_evo_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
