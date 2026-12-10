# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for IoC seam DAG audits, AST mirroring, Rule 12 dataclass checks & driver facets."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from kpd_core import (
    Budgets,
    audit_ioc_dag_file,
    audit_kernel_driver_file,
    audit_mirror_files,
    audit_python_arch_file,
    audit_python_type_file,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    export_knowledge_graph_triples,
    guarded,
    inspect_kpd_bundle,
    run_kpd_pipeline,
    scan_shift_left_file,
)
from kpd_core.io_guard import bounded_read_json


@click.group(help="Kernel/plugin IoC DAG verification, AST mirror & Rule 12 dataclass auditor, shift-left gate.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("audit-dag")
@click.argument("registry_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_audit_dag(registry_json: Path, output: Path | None) -> None:
    """Audit plugin ServiceKey provides/requires DAG for cycles and dangling dependencies."""
    emit_json(audit_ioc_dag_file(registry_json, budgets=Budgets()), output)


@cli.command("audit-mirror")
@click.argument("python_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.argument("manifest_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_audit_mirror(python_file: Path, manifest_json: Path, output: Path | None) -> None:
    """Verify Python AST public functions match manifest-declared entrypoints."""
    emit_json(audit_mirror_files(python_file, manifest_json, budgets=Budgets()), output)


@cli.command("audit-dataclass")
@click.argument("python_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_audit_dataclass(python_file: Path, output: Path | None) -> None:
    """Audit Python source for Rule 12 slotted/frozen dataclasses and wildcard imports."""
    emit_json(audit_python_arch_file(python_file, budgets=Budgets()), output)


@cli.command("audit-types")
@click.argument("python_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--include-private", is_flag=True, default=False, help="Include _private helper functions and classes.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_audit_types(python_file: Path, include_private: bool, output: Path | None) -> None:
    """Audit Python AST for boundary type annotations, Any leaks, typing.cast(), and blind # type: ignore."""
    emit_json(audit_python_type_file(python_file, include_private=include_private, budgets=Budgets()), output)


@cli.command("scan-shift-left")
@click.argument("target_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_scan_shift_left(target_file: Path, output: Path | None) -> None:
    """Scan a staged file for secrets, blank suppressions, and SAST sinks."""
    emit_json(scan_shift_left_file(target_file, budgets=Budgets()), output)


@cli.command("audit-driver")
@click.argument("driver_facet_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_audit_driver(driver_facet_json: Path, output: Path | None) -> None:
    """Evaluate re_core kernel-driver facets (.ko/__ksymtab_gpl or .sys WDM/WDF APIs)."""
    emit_json(audit_kernel_driver_file(driver_facet_json, budgets=Budgets()), output)


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_inspect_bundle(bundle_file: Path, output: Path | None) -> None:
    """Inspect and verify a kpd_core.bundle/2 file."""
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_kpd_bundle(bundle, verify=True), output)


@cli.command("kg-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_kg_export(bundle_file: Path, output: Path | None) -> None:
    """Export kpd_core.kg_triples/1 triples for harness-knowledge-graph."""
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="kg_export")
    emit_json(export_knowledge_graph_triples(bundle), output)


@cli.command("run-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest: Path, detail: str, output: Path | None) -> None:
    """Run the end-to-end kernel-plugin-dev audit pipeline on a manifest."""
    report = run_kpd_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
