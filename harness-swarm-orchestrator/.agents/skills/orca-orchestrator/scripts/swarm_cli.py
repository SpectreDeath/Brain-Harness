# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for Orca turn scheduling, Borda/Condorcet voting & ANN textual backprop."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from swarm_core import (
    Budgets,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    evaluate_independence_weighted_consensus,
    evaluate_swarm_consensus,
    export_knowledge_graph_triples,
    guarded,
    inspect_swarm_bundle,
    run_swarm_pipeline,
    run_textual_backprop,
    schedule_orca_turns,
)
from swarm_core.io_guard import bounded_read_json


@click.group(help="Swarm orchestrator: Orca turn leases, social-choice voting & ANN textual backprop.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("schedule-turns")
@click.argument("tasks_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--max-hop-depth", type=int, default=4, show_default=True)
@guarded
def cmd_schedule_turns(tasks_json: Path, max_hop_depth: int) -> None:
    """Verify multi-bot turn leases, hop-depth bounds & Orca FIFO thread settlement."""
    data = bounded_read_json(tasks_json, Budgets().max_bytes, operation="schedule_turns")
    tasks = data["tasks"] if isinstance(data, dict) else data
    emit_json(schedule_orca_turns(tasks, max_hop_depth=max_hop_depth, budgets=Budgets()))


@cli.command("vote-consensus")
@click.argument("ballots_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_vote_consensus(ballots_json: Path) -> None:
    """Compute Borda, Condorcet & Plurality winners from ranked swarm ballots."""
    data = bounded_read_json(ballots_json, Budgets().max_bytes, operation="vote_consensus")
    emit_json(evaluate_swarm_consensus(data["ballots"], weights=data.get("weights"), source_label=str(ballots_json)))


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


@cli.command("vote-independent")
@click.argument("ballots_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_vote_independent(ballots_json: Path) -> None:
    """Collapse correlated same-provider model voters into one effective voice before Borda/Condorcet voting."""
    data = bounded_read_json(ballots_json, Budgets().max_bytes, operation="vote_independent")
    env = evaluate_independence_weighted_consensus(
        data["ballots"],
        data["voters"],
        collapse_same_provider=_strict_bool(data.get("collapse_same_provider"), default=True),
        source_label=str(ballots_json),
    )
    emit_json(env)


@cli.command("backprop-dag")
@click.argument("dag_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_backprop_dag(dag_json: Path) -> None:
    """Propagate textual failure gradients backwards across an agent DAG with momentum."""
    dag = bounded_read_json(dag_json, Budgets().max_bytes, operation="backprop_dag")
    edges = [(str(e[0]), str(e[1])) for e in (dag.get("edges") or [])]
    emit_json(run_textual_backprop(dag["nodes"], edges, dag.get("terminal_losses") or {}, momentum=float(dag.get("momentum", 0.7)), source_label=str(dag_json)))


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_inspect_bundle(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_swarm_bundle(bundle, verify=True))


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
    """Run the end-to-end swarm orchestration pipeline."""
    report = run_swarm_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
