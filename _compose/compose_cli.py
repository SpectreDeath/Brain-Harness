# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for harness discovery, task routing, and multi-harness DAG execution."""

from __future__ import annotations

from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import click

from _compose.catalog import build_catalog, route_task
from _compose.dag_runner import inspect_receipt, run_recipe, validate_recipe
from _compose.io_guard import Budgets, bounded_read_json, configure_utf8_streams, emit_json, guarded


@click.group(help="Snap together spawned harnesses via typed artifact catalogs and DAG recipes.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("build-catalog")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_build_catalog(output: Path | None) -> None:
    """Discover all spawned harnesses, merge port contracts, and emit catalog JSON."""
    emit_json(build_catalog(_REPO_ROOT), output)


@cli.command("route")
@click.argument("query")
@click.option("--top", "top_k", type=int, default=5, show_default=True)
@guarded
def cmd_route(query: str, top_k: int) -> None:
    """Recommend relevant harnesses and snap-together connections for a goal."""
    catalog = build_catalog(_REPO_ROOT)
    emit_json(route_task(query, catalog, top_k=top_k))


@cli.command("list-connections")
@click.option("--from", "from_harness", default=None)
@click.option("--to", "to_harness", default=None)
@click.option("--port", default=None)
@guarded
def cmd_list_connections(from_harness: str | None, to_harness: str | None, port: str | None) -> None:
    """List compatible typed edges across spawned harnesses."""
    catalog = build_catalog(_REPO_ROOT)
    conns = [
        c
        for c in catalog["connections"]
        if (not from_harness or c["from"] == from_harness)
        and (not to_harness or c["to"] == to_harness)
        and (not port or c["port"] == port)
    ]
    emit_json({"schema": "compose_core.connections/1", "connection_count": len(conns), "connections": conns})


@cli.command("validate-recipe")
@click.argument("recipe_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_validate_recipe(recipe_file: Path) -> None:
    """Validate step references, port types, and DAG acyclicity for a recipe."""
    catalog = build_catalog(_REPO_ROOT)
    recipe = bounded_read_json(recipe_file, Budgets().max_bytes, operation="validate_recipe")
    emit_json(validate_recipe(recipe, catalog))


@cli.command("run")
@click.argument("recipe_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--run-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--dry-run", is_flag=True, default=False)
@click.option("--detail", type=click.Choice(["summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run(recipe_file: Path, run_dir: Path | None, dry_run: bool, detail: str, output: Path | None) -> None:
    """Execute a multi-harness DAG recipe in isolated subprocesses and emit a signed receipt."""
    receipt = run_recipe(recipe_file, workspace_root=_REPO_ROOT, run_dir=run_dir, dry_run=dry_run, budgets=Budgets())
    if dry_run or detail == "complete":
        emit_json(receipt, output)
    else:
        emit_json(inspect_receipt(receipt, verify=True), output)


@cli.command("inspect-receipt")
@click.argument("receipt_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_inspect_receipt(receipt_file: Path) -> None:
    """Verify a compose_core.receipt/1 checksum."""
    receipt = bounded_read_json(receipt_file, Budgets().max_bytes, operation="inspect_receipt")
    emit_json(inspect_receipt(receipt, verify=True))


if __name__ == "__main__":
    cli()
