# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for passive security triage, SARIF 2.1.0 ingestion, AST taint, commit diffs & containment."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from sec_core import (
    Budgets,
    configure_utf8_streams,
    decode_tcp_flags,
    deliver_budgeted_result,
    describe_ipv4_subnet,
    diagnose_net_snapshot_file,
    emit_json,
    evaluate_redteam_file,
    export_knowledge_graph_triples,
    export_sarif_merged,
    guarded,
    ingest_sarif_file,
    inspect_sec_bundle,
    render_finding_record_markdown,
    run_sec_pipeline,
    scan_python_file,
    scan_python_resilience_file,
    triage_diff_file,
)
from sec_core.io_guard import bounded_read_json


@click.group(help="Passive security forensics, SARIF 2.1.0 consumer, AST taint, diff triage & containment eval.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("ingest-sarif")
@click.argument("sarif_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_ingest_sarif(sarif_file: Path, output: Path | None) -> None:
    """Ingest and normalize a SARIF 2.1.0 document (including re_core SARIF exports)."""
    emit_json(ingest_sarif_file(sarif_file, budgets=Budgets()), output)


@cli.command("scan-ast")
@click.argument("python_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_scan_ast(python_file: Path, output: Path | None) -> None:
    """Run zero-execution Python AST security taint & sink analysis."""
    emit_json(scan_python_file(python_file, budgets=Budgets()), output)


@cli.command("scan-resilience")
@click.argument("python_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_scan_resilience(python_file: Path, output: Path | None) -> None:
    """Audit Python source passively for missing HTTP timeouts, un-jittered retries & non-idempotent POST retries."""
    emit_json(scan_python_resilience_file(python_file, budgets=Budgets()), output)


@cli.command("triage-diff")
@click.argument("diff_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_triage_diff(diff_file: Path, output: Path | None) -> None:
    """Passively triage a unified diff/patch for boundary changes, secret leaks & unsafe flags."""
    emit_json(triage_diff_file(diff_file, budgets=Budgets()), output)


@cli.command("net-diagnose")
@click.argument("snapshot_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_net_diagnose(snapshot_json: Path, output: Path | None) -> None:
    """Run passive 7-layer network fault isolation against an offline capture snapshot."""
    emit_json(diagnose_net_snapshot_file(snapshot_json, budgets=Budgets()), output)


@cli.command("decode-flags")
@click.argument("hex_or_int")
@guarded
def cmd_decode_flags(hex_or_int: str) -> None:
    """Decode hexadecimal or integer TCP flags offline."""
    emit_json(decode_tcp_flags(hex_or_int))


@cli.command("subnet-info")
@click.argument("cidr")
@guarded
def cmd_subnet_info(cidr: str) -> None:
    """Describe IPv4 CIDR subnet geometry offline."""
    emit_json(describe_ipv4_subnet(cidr))


@cli.command("eval-redteam")
@click.argument("suite_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_eval_redteam(suite_json: Path, output: Path | None) -> None:
    """Evaluate offline AI red-teaming containment transcripts."""
    emit_json(evaluate_redteam_file(suite_json, budgets=Budgets()), output)


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_inspect_bundle(bundle_file: Path, output: Path | None) -> None:
    """Inspect and verify SHA-256 integrity of a sec_core.bundle/2 file."""
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_sec_bundle(bundle, verify=True), output)


@cli.command("sarif-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_sarif_export(bundle_file: Path, output: Path | None) -> None:
    """Export merged SARIF 2.1.0 JSON from a sec_core bundle or envelope."""
    payload = bounded_read_json(bundle_file, Budgets().max_bytes, operation="sarif_export")
    emit_json(export_sarif_merged(payload), output)


@cli.command("kg-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_kg_export(bundle_file: Path, output: Path | None) -> None:
    """Export sec_core.kg_triples/1 triples for harness-knowledge-graph."""
    payload = bounded_read_json(bundle_file, Budgets().max_bytes, operation="kg_export")
    emit_json(export_knowledge_graph_triples(payload), output)


@cli.command("run-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("--record-out", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest: Path, detail: str, record_out: Path | None, output: Path | None) -> None:
    """Run the end-to-end passive security forensics pipeline on a manifest."""
    report = run_sec_pipeline(manifest, budgets=Budgets())
    if record_out is not None:
        record_out.parent.mkdir(parents=True, exist_ok=True)
        record_out.write_text(render_finding_record_markdown(report), encoding="utf-8")
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "merged_sarif", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
