# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for AST doc sync, Diataxis linting, and diagram topology checks."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from doc_core import (
    Budgets,
    check_ast_doc_sync,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    export_knowledge_graph_triples,
    guarded,
    inspect_doc_bundle,
    link_markdown_references,
    lint_diataxis_docs,
    run_doc_pipeline,
    validate_architecture_diagram,
)
from doc_core.io_guard import bounded_read_json


@click.group(help="Documentation architect: AST symbol sync, Diataxis lint & diagram topology.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("ast-sync")
@click.option("--py", "py_files", multiple=True, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--doc", "doc_files", multiple=True, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_ast_sync(py_files: tuple[Path, ...], doc_files: tuple[Path, ...]) -> None:
    """Compare public AST symbols against Markdown reference docs."""
    emit_json(check_ast_doc_sync(list(py_files), list(doc_files), budgets=Budgets()))


@cli.command("lint-diataxis")
@click.argument("docs_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--openapi", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_lint_diataxis(docs_dir: Path, openapi: Path | None) -> None:
    """Lint Markdown docs for Diataxis balance, heading hierarchy, links, and OpenAPI routes."""
    emit_json(lint_diataxis_docs(docs_dir, openapi_path=openapi, budgets=Budgets()))


@cli.command("validate-diagram")
@click.argument("diagram_spec", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_validate_diagram(diagram_spec: Path) -> None:
    """Validate declarative diagram clusters, edges, acyclicity, and Mermaid output."""
    spec = bounded_read_json(diagram_spec, Budgets().max_bytes, operation="validate_diagram")
    emit_json(validate_architecture_diagram(spec, budgets=Budgets(), source_label=str(diagram_spec)))


@cli.command("link-refs")
@click.argument("markdown_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--refs", "refs_json", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=True)
@click.option("--write", is_flag=True, default=False, help="Write linked Markdown back in place.")
@guarded
def cmd_link_refs(markdown_file: Path, refs_json: Path, write: bool) -> None:
    """Link unambiguous references in Markdown while skipping code blocks, existing links, and ambiguous IDs."""
    b = Budgets()
    raw_md = markdown_file.read_text(encoding="utf-8")
    refs = bounded_read_json(refs_json, b.max_bytes, operation="link_refs")
    env = link_markdown_references(
        raw_md,
        targets=refs.get("targets"),
        related_ids=refs.get("related_ids"),
        source_urls=refs.get("source_urls") or (),
        source_label=str(markdown_file),
    )
    if write and env["facets"]["cross_link_audit"]["data"]["changed"]:
        markdown_file.write_text(env["facets"]["cross_link_audit"]["data"]["linked_markdown"], encoding="utf-8")
    emit_json(env)


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_inspect_bundle(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_doc_bundle(bundle, verify=True))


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
    """Run the end-to-end documentation architecture pipeline."""
    report = run_doc_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
