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
    ContentAddressedTrace,
    adopt_transcript_edit,
    audit_context_budgets,
    commit_transcript_accepted,
    compress_tool_observation,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    export_knowledge_graph_triples,
    guarded,
    inspect_ctx_bundle,
    plan_overflow_compaction,
    reconstruct_request,
    rollback_transcript_to_last_good,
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


@cli.command("trace-record")
@click.argument("request_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--trace-dir", type=click.Path(file_okay=False, path_type=Path), required=True)
@click.option("--workspace-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@guarded
def cmd_trace_record(request_json: Path, trace_dir: Path, workspace_dir: Path | None) -> None:
    """Append a content-addressed prefix-delta request record outside the workspace."""
    req = bounded_read_json(request_json, Budgets().max_bytes, operation="trace_record")
    tracer = ContentAddressedTrace(trace_dir, workspace_dir=workspace_dir)
    emit_json(tracer.record_request(req.get("body") or req, items_key=str(req.get("items_key") or "input"), turn=int(req.get("turn", 1)), cache_points=req.get("cache_points")))


@cli.command("trace-verify")
@click.argument("trace_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.argument("seq_num", type=int)
@guarded
def cmd_trace_verify(trace_dir: Path, seq_num: int) -> None:
    """Rebuild recorded request SEQ_NUM from prefix deltas and verify byte SHA-256."""
    emit_json(reconstruct_request(trace_dir, seq_num))


@cli.command("transcript-edit")
@click.argument("session_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--action", type=click.Choice(["adopt", "commit", "rollback"]), default="adopt", show_default=True)
@click.option("--spec-json", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_transcript_edit(session_dir: Path, action: str, spec_json: Path | None) -> None:
    """Manage transactional transcript self-edits and last_good rollback checkpoints."""
    spec = bounded_read_json(spec_json, Budgets().max_bytes, operation="transcript_edit") if spec_json else {}
    if action == "commit":
        emit_json(commit_transcript_accepted(session_dir, spec.get("items") or []))
    elif action == "rollback":
        emit_json(rollback_transcript_to_last_good(session_dir))
    else:
        emit_json(adopt_transcript_edit(session_dir, in_memory_items=spec.get("in_memory_items") or [], saved_len=int(spec.get("saved_len", 0)), saved_sha=str(spec.get("saved_sha") or "")))


@cli.command("compaction-plan")
@click.argument("spec_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_compaction_plan(spec_json: Path) -> None:
    """Plan overflow-only compaction (leaving model self-management intact below threshold)."""
    spec = bounded_read_json(spec_json, Budgets().max_bytes, operation="compaction_plan")
    emit_json(
        plan_overflow_compaction(
            spec.get("items") or [],
            context_window=int(spec.get("context_window", 128000)),
            reserve_tokens=int(spec.get("reserve_tokens", 16384)),
            keep_recent_tokens=int(spec.get("keep_recent_tokens", 20000)),
            auto_compact=bool(spec.get("auto_compact", False)),
            threshold_tokens=spec.get("threshold_tokens"),
            overflow_error=bool(spec.get("overflow_error", False)),
            source_label=str(spec_json),
        )
    )


if __name__ == "__main__":
    cli()
