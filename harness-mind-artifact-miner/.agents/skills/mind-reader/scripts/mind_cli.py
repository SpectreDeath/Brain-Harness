# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for temp sandbox salvage, brain timeline mining & Questio gates."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from mind_core import (
    Budgets,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    evaluate_questio_gate,
    export_knowledge_graph_triples,
    guarded,
    inspect_mind_bundle,
    mine_brain_timeline,
    mine_conversations_store,
    run_mind_pipeline,
    salvage_temp_sandbox,
)
from mind_core.io_guard import bounded_read_json


@click.group(help="Mind artifact miner: temp sandbox salvage, brain timelines & Questio reflection gates.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("salvage-sandbox")
@click.argument("sandbox_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@guarded
def cmd_salvage_sandbox(sandbox_dir: Path) -> None:
    """Scan a sandbox directory read-only, indexing reusable scripts while quarantining secrets."""
    emit_json(salvage_temp_sandbox(sandbox_dir, budgets=Budgets()))


@cli.command("mine-timeline")
@click.argument("timeline_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_mine_timeline(timeline_json: Path) -> None:
    """Order IDE brain plan-revision events deterministically."""
    events = bounded_read_json(timeline_json, Budgets().max_bytes, operation="mine_timeline")
    emit_json(mine_brain_timeline(events, source_label=str(timeline_json)))


@cli.command("questio-gate")
@click.argument("questio_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_questio_gate(questio_json: Path) -> None:
    """Verify Objections, Sed Contra, Respondeo & Replies before irreversible mutations."""
    q = bounded_read_json(questio_json, Budgets().max_bytes, operation="questio_gate")
    emit_json(evaluate_questio_gate(q, source_label=str(questio_json)))


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_inspect_bundle(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_mind_bundle(bundle, verify=True))


@cli.command("kg-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_kg_export(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="kg_export")
    emit_json(export_knowledge_graph_triples(bundle))


@cli.command("mine-conversations")
@click.argument("conversations_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--max-files", type=int, default=2000, show_default=True)
@click.option("--stage-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--case-id", default="MIND-CONV-001", show_default=True)
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="complete", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_mine_conversations(
    conversations_dir: Path,
    max_files: int,
    stage_dir: Path | None,
    case_id: str,
    detail: str,
    output: Path | None,
) -> None:
    """Reflect read-only on an Antigravity conversations directory (.db SQLite WAL + .pb)."""
    report = mine_conversations_store(
        conversations_dir,
        max_files=max_files,
        stage_dir=stage_dir,
        case_id=case_id,
    )
    if detail == "summary":
        emit_json(
            {
                k: v
                for k, v in report.items()
                if k
                not in (
                    "bundle",
                    "kg_triples",
                    "conversations_records",
                    "workspaces_records",
                    "errors_records",
                    "trajectory_actions",
                    "mem_manifest",
                )
            },
            output,
        )
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("run-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest: Path, detail: str, output: Path | None) -> None:
    """Run the end-to-end mind artifact mining & Questio gate pipeline."""
    report = run_mind_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
