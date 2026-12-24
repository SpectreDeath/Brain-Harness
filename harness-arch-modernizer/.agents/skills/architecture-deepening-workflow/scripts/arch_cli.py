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
    SpannercgBudgets,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    export_knowledge_graph_triples,
    guarded,
    index_code_graph,
    inspect_arch_bundle,
    map_causal_dependency_dag,
    plan_decomposition_file,
    query_code_graph,
    run_arch_pipeline,
    run_spannercg_pipeline,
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


_DEFAULT_CG_BUDGETS = SpannercgBudgets()


@cli.command("codegraph-index")
@click.argument("target_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--state-file", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Persisted CDC-lite state JSON for incremental re-indexing.")
@click.option("--max-files", type=int, default=_DEFAULT_CG_BUDGETS.max_files, show_default=True)
@click.option("--max-bytes", type=int, default=_DEFAULT_CG_BUDGETS.max_bytes, show_default=True)
@click.option("--max-edges", type=int, default=_DEFAULT_CG_BUDGETS.max_edges, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_codegraph_index(
    target_dir: Path,
    state_file: Path | None,
    max_files: int,
    max_bytes: int,
    max_edges: int,
    output: Path | None,
) -> None:
    """Index Python symbols, imports, and call edges from a declared root using static AST."""
    budgets = SpannercgBudgets(max_files=max_files, max_bytes=max_bytes, max_edges=max_edges)
    emit_json(index_code_graph(target_dir, state_path=state_file, budgets=budgets), output)


@cli.command("codegraph-query")
@click.argument("target", type=click.Path(exists=True, path_type=Path))
@click.option("--callers", type=str, default=None, help="Query static call sites invoking symbol.")
@click.option("--imports", type=str, default=None, help="Query static import edges referencing module.")
@click.option("--symbol", type=str, default=None, help="Query symbol definitions, callers, and outgoing calls.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_codegraph_query(
    target: Path,
    callers: str | None,
    imports: str | None,
    symbol: str | None,
    output: Path | None,
) -> None:
    """Query a spannercg index envelope JSON file or declared directory root."""
    if target.is_dir():
        index_env = index_code_graph(target)
    else:
        index_env = bounded_read_json(target, Budgets().max_bytes * 4, operation="codegraph_query")
    emit_json(query_code_graph(index_env, callers=callers, imports=imports, symbol=symbol), output)


@cli.command("codegraph-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_codegraph_pipeline(manifest: Path, detail: str, output: Path | None) -> None:
    """Run bounded static AST spannercg indexing and query pipeline emitting a KG-ready bundle."""
    report = run_spannercg_pipeline(manifest)
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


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
