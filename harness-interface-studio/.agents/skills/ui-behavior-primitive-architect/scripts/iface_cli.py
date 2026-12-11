# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for harness-interface-studio delegating to pure-stdlib iface_core."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

import click

_TOOLS_DIR = Path(__file__).resolve().parents[4] / "_tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from iface_core.gradio_audit import audit_gradio_blocks  # noqa: E402
from iface_core.io_guard import TargetFailure, bounded_read_json  # noqa: E402
from iface_core.pipeline import export_kg_triples, run_pipeline, verify_bundle  # noqa: E402
from iface_core.primitives import audit_ui_primitive  # noqa: E402
from iface_core.stream_guard import audit_streaming_endpoint  # noqa: E402
from iface_core.timeline_ax import compile_hyperframes_timeline, route_desktop_ax_tree  # noqa: E402


def _emit(payload: dict[str, Any]) -> None:
    click.echo(json.dumps(payload, indent=2, ensure_ascii=False))


def _guarded_run(fn: Any, *args: Any, **kwargs: Any) -> None:
    try:
        _emit(fn(*args, **kwargs))
    except (TargetFailure, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "failure_kind", "input")}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@click.group(help="Interface Studio CLI: headless UI primitive audits, Gradio DAGs, SSE/CORS guards, HyperFrames timelines & desktop AX.")
def cli() -> None:
    pass


@cli.command("run-pipeline")
@click.argument("manifest")
@click.option("--detail", default="complete")
def cmd_run_pipeline(manifest: str, detail: str) -> None:
    """Execute end-to-end Interface Studio pipeline and emit sealed ifaceb:<sha256> bundle."""
    _guarded_run(run_pipeline, manifest, detail=detail)


@cli.command("audit-primitive")
@click.argument("spec")
def cmd_audit_primitive(spec: str) -> None:
    """Audit headless UI primitive WAI-ARIA/SSR/RTL & WebMCP boundary invariants."""
    _guarded_run(lambda p: audit_ui_primitive(bounded_read_json(p), target_path=p), spec)


@cli.command("audit-gradio")
@click.argument("spec")
def cmd_audit_gradio(spec: str) -> None:
    """Validate Gradio Blocks reactive DAG acyclicity and session state isolation."""
    _guarded_run(lambda p: audit_gradio_blocks(bounded_read_json(p), target_path=p), spec)


@cli.command("audit-stream")
@click.argument("spec")
def cmd_audit_stream(spec: str) -> None:
    """Audit Gemini/Vercel SSE streaming route, CORS allowlist, and key isolation."""
    _guarded_run(lambda p: audit_streaming_endpoint(bounded_read_json(p), target_path=p), spec)


@cli.command("compile-timeline")
@click.argument("spec")
def cmd_compile_timeline(spec: str) -> None:
    """Validate HyperFrames 16:9 GSAP storyboard durations and compile frame cursor."""
    _guarded_run(lambda p: compile_hyperframes_timeline(bounded_read_json(p), target_path=p), spec)


@cli.command("route-desktop")
@click.argument("snapshot")
def cmd_route_desktop(snapshot: str) -> None:
    """Allocate qualified @snap:eN accessibility refs and redact secret controls."""
    _guarded_run(lambda p: route_desktop_ax_tree(bounded_read_json(p), target_path=p), snapshot)


@cli.command("inspect-bundle")
@click.argument("bundle")
def cmd_inspect_bundle(bundle: str) -> None:
    """Verify ifaceb:<sha256> bundle integrity across sealed envelopes."""
    _guarded_run(lambda p: verify_bundle((lambda r: r.get("bundle", r))(bounded_read_json(p))), bundle)


@cli.command("kg-export")
@click.argument("bundle")
def cmd_kg_export(bundle: str) -> None:
    """Project verified Interface Studio bundle into iface_core.kg_triples/1."""
    _guarded_run(lambda p: export_kg_triples((lambda r: r.get("bundle", r))(bounded_read_json(p))), bundle)


if __name__ == "__main__":
    cli()
