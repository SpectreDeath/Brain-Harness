# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for Rule 11 monolith scanning, causal DAG mapping & decomposition planning."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from arch_core import (
    Budgets,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    export_knowledge_graph_triples,
    guarded,
    inspect_arch_bundle,
    map_causal_dependency_dag,
    plan_decomposition_file,
    run_arch_pipeline,
    scan_monolith_hotspots,
)
from arch_core.io_guard import bounded_read_json


@click.group(help="Architecture deepening: Rule 11 monolith scanner, causal DAG blast-radius & split planner.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("scan-hotspots")
@click.argument("target", type=click.Path(exists=True, path_type=Path))
@click.option("--threshold", type=int, default=200, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_scan_hotspots(target: Path, threshold: int, output: Path | None) -> None:
    """Scan Python modules for Rule 11 line-count, nesting, and shallow-module hotspots."""
    emit_json(scan_monolith_hotspots(target, line_threshold=threshold, budgets=Budgets()), output)


@cli.command("map-dag")
@click.argument("target_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_map_dag(target_dir: Path, output: Path | None) -> None:
    """Build causal module import DAG, detect cycles, and compute blast radii."""
    emit_json(map_causal_dependency_dag(target_dir, budgets=Budgets()), output)


@cli.command("plan-split")
@click.argument("python_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--test", "tests", multiple=True, help="Characterization test path guarding refactor.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_plan_split(python_file: Path, tests: tuple[str, ...], output: Path | None) -> None:
    """Propose cohesive symbol clusters for decomposing a Python monolith."""
    emit_json(plan_decomposition_file(python_file, characterization_tests=list(tests), budgets=Budgets()), output)


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_inspect_bundle(bundle_file: Path, output: Path | None) -> None:
    """Inspect and verify an arch_core.bundle/2 file."""
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_arch_bundle(bundle, verify=True), output)


@cli.command("kg-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_kg_export(bundle_file: Path, output: Path | None) -> None:
    """Export arch_core.kg_triples/1 triples for harness-knowledge-graph."""
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="kg_export")
    emit_json(export_knowledge_graph_triples(bundle), output)


@cli.command("run-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest: Path, detail: str, output: Path | None) -> None:
    """Run the end-to-end architecture modernization pipeline on a manifest."""
    report = run_arch_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
