# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for AGENTS.md/skill budget auditing, SmartCrusher compression & repomap pruning."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from ctx_core import (
    Budgets,
    audit_context_budgets,
    compress_tool_observation,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    export_knowledge_graph_triples,
    guarded,
    inspect_ctx_bundle,
    run_ctx_pipeline,
)
from ctx_core.io_guard import bounded_read_json, bounded_read_text


@click.group(help="Context economizer: AGENTS.md/skill line budgets, SmartCrusher & repomap pruning.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("audit-budgets")
@click.argument("harness_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@guarded
def cmd_audit_budgets(harness_dir: Path) -> None:
    """Audit AGENTS.md line cap, Rule 44 skill description budgets & markdown links."""
    emit_json(audit_context_budgets(harness_dir, budgets=Budgets()))


@cli.command("compress")
@click.argument("log_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--max-lines", type=int, default=20, show_default=True)
@guarded
def cmd_compress(log_file: Path, max_lines: int) -> None:
    """Compress a verbose tool log deterministically using SmartCrusher."""
    txt = bounded_read_text(log_file, Budgets().max_bytes, operation="compress")
    emit_json(compress_tool_observation(txt, max_lines=max_lines, source_label=str(log_file)))


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_inspect_bundle(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_ctx_bundle(bundle, verify=True))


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
    """Run the end-to-end context-economizer pipeline."""
    report = run_ctx_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
