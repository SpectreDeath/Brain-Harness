# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for 4-axis repo audits, BrainBridge pruning & sandbox plugin checks."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from rpf_core import (
    Budgets,
    analyze_bridge_trajectory,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    export_knowledge_graph_triples,
    guarded,
    inspect_rpf_bundle,
    run_four_axis_audit,
    run_rpf_pipeline,
    validate_sandbox_plugin,
)
from rpf_core.io_guard import bounded_read_json


@click.group(help="Repo plugin forge: 4-axis audits, sandbox plugin checks & bridge pruning.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("audit-repo")
@click.argument("repo_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@guarded
def cmd_audit_repo(repo_dir: Path) -> None:
    """Run a 4-axis architectural repo audit while pruning external/test fixture subtrees."""
    emit_json(run_four_axis_audit(repo_dir, budgets=Budgets()))


@cli.command("validate-plugin")
@click.argument("plugin_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_validate_plugin(plugin_json: Path) -> None:
    """Validate HarnessPlugin ServiceKey contracts and zero-fork boundary config."""
    spec = bounded_read_json(plugin_json, Budgets().max_bytes, operation="validate_plugin")
    emit_json(validate_sandbox_plugin(spec, source_label=str(plugin_json)))


@cli.command("prune-bridge")
@click.argument("bridge_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_prune_bridge(bridge_json: Path) -> None:
    """Prune BrainBridge noise paths and extract architectural commits."""
    payload = bounded_read_json(bridge_json, Budgets().max_bytes, operation="prune_bridge")
    emit_json(analyze_bridge_trajectory(payload.get("paths") or [], commits=payload.get("commits"), source_label=str(bridge_json)))


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_inspect_bundle(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_rpf_bundle(bundle, verify=True))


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
    """Run the end-to-end 4-axis audit, plugin validation & bridge pruning pipeline."""
    report = run_rpf_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
