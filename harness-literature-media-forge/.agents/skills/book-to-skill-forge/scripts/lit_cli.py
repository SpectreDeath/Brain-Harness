# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for dual-lens skill distillation, transcript vault & isnad TF-IDF."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from lit_core import (
    Budgets,
    WebxtractBudgets,
    build_isnad_vault_item,
    compute_isnad_tfidf_links,
    configure_utf8_streams,
    deliver_budgeted_result,
    distill_dual_lens_skill,
    emit_json,
    export_knowledge_graph_triples,
    extract_html_file,
    guarded,
    inspect_lit_bundle,
    run_lit_pipeline,
    run_webxtract_pipeline,
)
from lit_core.io_guard import bounded_read_json, bounded_read_text


@click.group(help="Literature & media forge: dual-lens distillation, transcript vault & TF-IDF.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("dual-lens")
@click.argument("chapter_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--skill-name", default="distilled-chapter-skill", show_default=True)
@guarded
def cmd_dual_lens(chapter_file: Path, skill_name: str) -> None:
    """Distill a technical chapter/paper into a dual-lens SKILL.md + CARD.md draft."""
    txt = bounded_read_text(chapter_file, Budgets().max_bytes, operation="dual_lens")
    emit_json(distill_dual_lens_skill(txt, skill_name=skill_name, source_label=str(chapter_file)))


@cli.command("verify-vault")
@click.argument("transcript_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--claims-json", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=True)
@guarded
def cmd_verify_vault(transcript_file: Path, claims_json: Path) -> None:
    """Verify verbatim claim quotes against transcript cues and mint an isnad vault item."""
    b = Budgets()
    txt = bounded_read_text(transcript_file, b.max_bytes, operation="verify_vault")
    claims = bounded_read_json(claims_json, b.max_bytes, operation="claims_read")
    emit_json(build_isnad_vault_item(txt, claims, source_id=str(transcript_file), budgets=b))


@cli.command("tfidf-links")
@click.argument("docs_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--threshold", type=float, default=0.15, show_default=True)
@guarded
def cmd_tfidf_links(docs_json: Path, threshold: float) -> None:
    """Compute TF-IDF cosine links across literature and transcript notes."""
    b = Budgets()
    docs = bounded_read_json(docs_json, b.max_bytes, operation="tfidf_links")
    emit_json(compute_isnad_tfidf_links(docs, similarity_threshold=threshold, budgets=b, source_label=str(docs_json)))


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_inspect_bundle(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_lit_bundle(bundle, verify=True))


@cli.command("kg-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_kg_export(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="kg_export")
    emit_json(export_knowledge_graph_triples(bundle))


_WX_DEFAULTS = WebxtractBudgets()


@cli.command("extract-html")
@click.argument("html_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--max-bytes", type=int, default=_WX_DEFAULTS.max_bytes, show_default=True)
@click.option("--max-tags", type=int, default=_WX_DEFAULTS.max_tags, show_default=True)
@click.option("--max-text-chars", type=int, default=_WX_DEFAULTS.max_text_chars, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_extract_html(
    html_file: Path,
    max_bytes: int,
    max_tags: int,
    max_text_chars: int,
    output: Path | None,
) -> None:
    """Extract title, authors, date, and clean text from offline HTML via streaming html.parser."""
    budgets = WebxtractBudgets(max_bytes=max_bytes, max_tags=max_tags, max_text_chars=max_text_chars)
    emit_json(extract_html_file(html_file, budgets=budgets), output)


@cli.command("webxtract-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_webxtract_pipeline(manifest: Path, detail: str, output: Path | None) -> None:
    """Run bounded offline webxtract HTML extraction pipeline and emit KG-ready bundle."""
    report = run_webxtract_pipeline(manifest)
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("run-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest: Path, detail: str, output: Path | None) -> None:
    """Run the end-to-end literature and media distillation pipeline."""
    report = run_lit_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
