# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for Kubernetes manifest posture, RBAC, drift diff & Prometheus verification."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from k8s_core import (
    Budgets,
    audit_k8s_resilience,
    audit_k8s_resources,
    check_prometheus_golden_signals,
    configure_utf8_streams,
    deliver_budgeted_result,
    diff_k8s_drift,
    emit_json,
    export_knowledge_graph_triples,
    export_sarif_findings,
    guarded,
    inspect_k8s_bundle,
    load_manifests_file,
    render_drift_record_markdown,
    run_k8s_pipeline,
    validate_prometheus_exposition,
)
from k8s_core.io_guard import bounded_read_json, bounded_read_text


@click.group(help="Kubernetes manifest audit, RBAC & sandbox posture, drift diff & Prometheus exposition.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("audit-manifests")
@click.argument("manifest_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_audit_manifests(manifest_file: Path, output: Path | None) -> None:
    """Parse JSON/YAML manifests and audit RBAC & container sandbox controls."""
    resources = load_manifests_file(manifest_file, budgets=Budgets())
    emit_json(audit_k8s_resources(resources, source_label=str(manifest_file)), output)


@cli.command("diff-drift")
@click.argument("desired_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.argument("live_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_diff_drift(desired_file: Path, live_file: Path, output: Path | None) -> None:
    """Compare desired Kubernetes manifests against a live snapshot."""
    b = Budgets()
    des = load_manifests_file(desired_file, budgets=b)
    liv = load_manifests_file(live_file, budgets=b)
    emit_json(diff_k8s_drift(des, liv, source_label=f"{desired_file.name}..{live_file.name}"), output)


@cli.command("check-prometheus")
@click.argument("prom_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_check_prometheus(prom_file: Path, output: Path | None) -> None:
    """Validate Prometheus text exposition metrics offline."""
    txt = bounded_read_text(prom_file, Budgets().max_bytes, operation="check_prometheus")
    emit_json(validate_prometheus_exposition(txt, source_label=str(prom_file)), output)


@cli.command("audit-resilience")
@click.argument("manifest_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_audit_resilience(manifest_file: Path, output: Path | None) -> None:
    """Audit Kubernetes Deployments, StatefulSets, and Ingresses for probes, replicas, timeouts & rate limits."""
    resources = load_manifests_file(manifest_file, budgets=Budgets())
    emit_json(audit_k8s_resilience(resources, source_label=str(manifest_file)), output)


@cli.command("check-golden-signals")
@click.argument("prom_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_check_golden_signals(prom_file: Path, output: Path | None) -> None:
    """Audit Prometheus metrics for SRE Four Golden Signals and P99 histogram bucket coverage."""
    txt = bounded_read_text(prom_file, Budgets().max_bytes, operation="check_golden_signals")
    emit_json(check_prometheus_golden_signals(txt, source_label=str(prom_file)), output)


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_inspect_bundle(bundle_file: Path, output: Path | None) -> None:
    """Inspect and verify a k8s_core.bundle/2 file."""
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_k8s_bundle(bundle, verify=True), output)


@cli.command("sarif-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_sarif_export(bundle_file: Path, output: Path | None) -> None:
    """Export SARIF 2.1.0 findings for harness-security-forensics."""
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="sarif_export")
    emit_json(export_sarif_findings(bundle), output)


@cli.command("kg-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_kg_export(bundle_file: Path, output: Path | None) -> None:
    """Export k8s_core.kg_triples/1 triples for harness-knowledge-graph."""
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="kg_export")
    emit_json(export_knowledge_graph_triples(bundle), output)


@cli.command("run-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("--record-out", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest: Path, detail: str, record_out: Path | None, output: Path | None) -> None:
    """Run the end-to-end Kubernetes drift & posture pipeline on a manifest."""
    report = run_k8s_pipeline(manifest, budgets=Budgets())
    if record_out is not None:
        record_out.parent.mkdir(parents=True, exist_ok=True)
        record_out.write_text(render_drift_record_markdown(report), encoding="utf-8")
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "sarif", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
