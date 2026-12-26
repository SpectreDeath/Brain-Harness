# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for AGENTS.md/skill budget auditing, SmartCrusher compression & repomap pruning."""

from __future__ import annotations

from pathlib import Path
import shlex
import subprocess
import sys
import tempfile

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from ctx_core import (
    Budgets,
    ContentAddressedTrace,
    adopt_transcript_edit,
    apply_output_filter_bytes,
    audit_context_budgets,
    classify_command_kind,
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
    run_residency_manifest,
    run_slot_protection_manifest,
    sha256_hex,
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


@cli.command("residency-plan")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", "as_of_utc", type=str, default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_residency_plan(manifest: Path, as_of_utc: str | None, detail: str, output: Path | None) -> None:
    """Plan measured working-set residency under hard tier budgets and emit verbatim KG triples."""
    report = run_residency_manifest(manifest, as_of_utc=as_of_utc, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(report, output)


@cli.command("slot-protect")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", "as_of_utc", type=str, default=None, help="Override UTC timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_slot_protect(manifest: Path, as_of_utc: str | None, detail: str, output: Path | None) -> None:
    """Evaluate side-request slot protection and shared-prefix batching with source-rederived KG triples."""
    report = run_slot_protection_manifest(manifest, as_of_utc=as_of_utc, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(report, output)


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


@cli.command("filter-output", context_settings={"ignore_unknown_options": True})
@click.option("--cmd", "cmd_label", type=str, default="", help="Command label when filtering stdin in pipe mode.")
@click.option("--bypass", is_flag=True, default=False, help="Emit raw unfiltered output while still recording a context receipt.")
@click.option("--receipt", "receipt_path", type=str, default=None, help="Write JSON context receipt envelope to this file.")
@click.option("--raw-dir", "raw_dir", type=str, default=None, help="Directory for saved full raw output files when elided (defaults to OS temp dir).")
@click.argument("wrapped_args", nargs=-1, type=click.UNPROCESSED)
def cmd_filter_output(
    cmd_label: str,
    bypass: bool,
    receipt_path: str | None,
    raw_dir: str | None,
    wrapped_args: tuple[str, ...],
) -> None:
    """Semantically filter terminal stdout (wrap or pipe mode) with exit-code passthrough and byte-measured receipt.

    Do NOT pipe machine JSON artifact streams (e.g., dag_runner step stdout) through this command.
    % of command output reduced is NOT % of total session/billing cost.
    """
    rec_path = Path(receipt_path) if (receipt_path and receipt_path.strip()) else None
    raw_dir_path = Path(raw_dir) if (raw_dir and raw_dir.strip()) else None
    filter_stderr_bytes = 0
    if receipt_path is not None and not (receipt_path and receipt_path.strip()):
        warn_bytes = b"[filter-output] warning: empty --receipt path ignored\n"
        sys.stderr.buffer.write(warn_bytes)
        sys.stderr.buffer.flush()
        filter_stderr_bytes += len(warn_bytes)
    if wrapped_args:
        cmd_argv = list(wrapped_args)
        cmd_spec: str | list[str] = cmd_argv
        rerun_cmd = " ".join(shlex.quote(a) for a in cmd_argv)
        try:
            proc = subprocess.run(cmd_argv, capture_output=True, shell=False)
        except FileNotFoundError:
            err_msg = f"[filter-output] command not found: {cmd_argv[0]}\n".encode("utf-8")
            sys.stderr.buffer.write(err_msg)
            sys.stderr.buffer.flush()
            filter_stderr_bytes += len(err_msg)
            if rec_path is not None:
                try:
                    _, err_rec = apply_output_filter_bytes(
                        b"",
                        cmd_spec,
                        bypass=bypass,
                        rerun_cmd=rerun_cmd,
                        exit_code=127,
                        stderr_bytes=filter_stderr_bytes,
                        fallback_override="command_not_found",
                    )
                    emit_json(err_rec, rec_path)
                except Exception as exc:
                    sys.stderr.write(f"[filter-output] warning: failed to write receipt {rec_path}: {exc}\n")
                    sys.stderr.flush()
            sys.exit(127)
        except PermissionError:
            err_msg = f"[filter-output] permission denied: {cmd_argv[0]}\n".encode("utf-8")
            sys.stderr.buffer.write(err_msg)
            sys.stderr.buffer.flush()
            if rec_path is not None:
                try:
                    _, err_rec = apply_output_filter_bytes(b"", cmd_spec, bypass=bypass, rerun_cmd=rerun_cmd, exit_code=126, stderr_bytes=len(err_msg))
                    emit_json(err_rec, rec_path)
                except Exception as exc:
                    sys.stderr.write(f"[filter-output] warning: failed to write receipt {rec_path}: {exc}\n")
                    sys.stderr.flush()
            sys.exit(126)
        except OSError as exc:
            err_msg = f"[filter-output] failed to execute {cmd_argv[0]}: {exc}\n".encode("utf-8")
            sys.stderr.buffer.write(err_msg)
            sys.stderr.buffer.flush()
            if rec_path is not None:
                try:
                    _, err_rec = apply_output_filter_bytes(
                        b"",
                        cmd_spec,
                        bypass=bypass,
                        rerun_cmd=rerun_cmd,
                        exit_code=126,
                        stderr_bytes=len(err_msg),
                        fallback_override="spawn_oserror",
                    )
                    emit_json(err_rec, rec_path)
                except Exception as rec_exc:
                    sys.stderr.write(f"[filter-output] warning: failed to write receipt {rec_path}: {rec_exc}\n")
                    sys.stderr.flush()
            sys.exit(126)
        raw_bytes = proc.stdout or b""
        stderr_bytes = len(proc.stderr or b"")
        if proc.stderr:
            sys.stderr.buffer.write(proc.stderr)
            sys.stderr.buffer.flush()
        raw_rc = proc.returncode
        # Normalize negative POSIX signal return codes (-N) to standard shell exit codes (128 + N), e.g., SIGTERM -15 -> 143.
        rc = (128 + (-raw_rc)) if raw_rc < 0 else raw_rc
    else:
        cmd_spec = cmd_label
        rerun_cmd = f"{cmd_label} (unfiltered)" if cmd_label else "rerun command with --bypass"
        raw_bytes = sys.stdin.buffer.read()
        stderr_bytes = 0
        rc = 0

    out_dir = raw_dir_path or Path(tempfile.gettempdir())
    raw_file = out_dir / f"ctxflt_{sha256_hex(raw_bytes)[:12]}.raw.txt"
    wrote_raw = False
    fallback_override: str | None = None
    saved_log_arg: str | None = None
    if not bypass and raw_bytes and classify_command_kind(cmd_spec) != "passthrough":
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            raw_file.write_bytes(raw_bytes)
            wrote_raw = True
            saved_log_arg = str(raw_file)
        except OSError as exc:
            err_msg = f"[filter-output] warning: failed to save raw output to {raw_file}: {exc}; emitting unfiltered\n".encode("utf-8")
            sys.stderr.buffer.write(err_msg)
            sys.stderr.buffer.flush()
            filter_stderr_bytes += len(err_msg)
            fallback_override = "raw_write_failed"

    emitted_bytes, receipt_env = apply_output_filter_bytes(
        raw_bytes,
        cmd_spec,
        bypass=bypass,
        raw_log_path=saved_log_arg,
        rerun_cmd=rerun_cmd,
        exit_code=rc,
        stderr_bytes=stderr_bytes + filter_stderr_bytes,
        fallback_override=fallback_override,
    )
    if wrote_raw and emitted_bytes == raw_bytes:
        try:
            raw_file.unlink(missing_ok=True)
        except OSError:
            pass
    if rec_path is not None:
        try:
            emit_json(receipt_env, rec_path)
        except Exception as exc:
            sys.stderr.write(f"[filter-output] warning: failed to write receipt {rec_path}: {exc}\n")
            sys.stderr.flush()

    sys.stdout.buffer.write(emitted_bytes)
    sys.stdout.buffer.flush()
    if rc != 0:
        sys.exit(rc)


if __name__ == "__main__":
    cli()
