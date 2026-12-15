# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for stylometry, watermark decoding, veracity & rhetorical forensics."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from stylo_core import (
    Budgets,
    analyze_rolling_delta,
    audit_rhetoric_and_logic,
    audit_veracity,
    calculate_zeta_scores,
    compare_authors,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    export_knowledge_graph_triples,
    guarded,
    ingest_records_payload,
    inspect_stylo_bundle,
    run_stylo_pipeline,
    scan_watermarks,
    verify_impostors,
)
from stylo_core.fingerprint import extract_linguistic_fingerprint
from stylo_core.io_guard import TargetFailure, bounded_read_json, bounded_read_text


@click.group(help="Stylometry & semantic forensics: authorship attribution, watermarks, veracity & contradiction auditing.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("fingerprint")
@click.argument("text_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--author-id", default=None, help="Optional author identifier label.")
@guarded
def cmd_fingerprint(text_file: Path, author_id: str | None) -> None:
    """Extract syntactic, lexical, punctuation & Mendenhall linguistic fingerprint."""
    txt = bounded_read_text(text_file, Budgets().max_bytes, operation="fingerprint")
    emit_json(extract_linguistic_fingerprint(txt, author_id=author_id, source_label=str(text_file)))


@cli.command("compare-authors")
@click.argument("target_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--candidates-json", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=True)
@click.option("--top-n", type=int, default=100, show_default=True)
@guarded
def cmd_compare_authors(target_file: Path, candidates_json: Path, top_n: int) -> None:
    """Rank candidate authors via Kilgariff Chi-squared distance, fingerprint cosine & Craig Zeta."""
    b = Budgets()
    txt = bounded_read_text(target_file, b.max_bytes, operation="compare_authors")
    cands = bounded_read_json(candidates_json, b.max_bytes, operation="candidates_read")
    if not isinstance(cands, dict):
        raise TargetFailure("malformed", "candidates-json must be an object mapping author -> text(s)", operation="compare_authors")
    emit_json(compare_authors(txt, cands, top_n=top_n, source_label=str(target_file)))


@cli.command("rolling-delta")
@click.argument("target_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--candidates-json", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=True)
@click.option("--window-size", type=int, default=45, show_default=True)
@click.option("--step", type=int, default=20, show_default=True)
@guarded
def cmd_rolling_delta(target_file: Path, candidates_json: Path, window_size: int, step: int) -> None:
    """Detect mid-document authorship shifts & stylistic volatility with Rolling Delta."""
    b = Budgets()
    txt = bounded_read_text(target_file, b.max_bytes, operation="rolling_delta")
    cands = bounded_read_json(candidates_json, b.max_bytes, operation="candidates_read")
    if not isinstance(cands, dict):
        raise TargetFailure("malformed", "candidates-json must be an object", operation="rolling_delta")
    emit_json(analyze_rolling_delta(txt, cands, window_size=window_size, step=step, budgets=b, source_label=str(target_file)))


@cli.command("zeta-contrast")
@click.argument("corpus_a_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.argument("corpus_b_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--min-freq", type=int, default=2, show_default=True)
@click.option("--top-n", type=int, default=10, show_default=True)
@guarded
def cmd_zeta_contrast(corpus_a_json: Path, corpus_b_json: Path, min_freq: int, top_n: int) -> None:
    """Compute Craig's Zeta preferred/avoided lexical markers between two author text lists."""
    b = Budgets()
    a_docs = bounded_read_json(corpus_a_json, b.max_bytes, operation="zeta_a")
    b_docs = bounded_read_json(corpus_b_json, b.max_bytes, operation="zeta_b")
    if not isinstance(a_docs, list) or not isinstance(b_docs, list):
        raise TargetFailure("malformed", "Both corpus files must be JSON arrays of strings", operation="zeta_contrast")
    emit_json(calculate_zeta_scores([str(x) for x in a_docs], [str(x) for x in b_docs], min_freq=min_freq, top_n=top_n))


@cli.command("verify-impostors")
@click.argument("target_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--suspect", required=True, help="Suspect author key inside candidates-json.")
@click.option("--candidates-json", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=True)
@click.option("--impostors-json", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=True)
@click.option("--iterations", type=int, default=60, show_default=True)
@click.option("--mfw-size", type=int, default=35, show_default=True)
@click.option("--seed", type=int, default=42, show_default=True)
@guarded
def cmd_verify_impostors(
    target_file: Path,
    suspect: str,
    candidates_json: Path,
    impostors_json: Path,
    iterations: int,
    mfw_size: int,
    seed: int,
) -> None:
    """Verify claimed authorship using the deterministic seeded Impostors Method."""
    b = Budgets()
    txt = bounded_read_text(target_file, b.max_bytes, operation="verify_impostors")
    cands = bounded_read_json(candidates_json, b.max_bytes, operation="candidates_read")
    imps = bounded_read_json(impostors_json, b.max_bytes, operation="impostors_read")
    if not isinstance(cands, dict) or not isinstance(imps, dict):
        raise TargetFailure("malformed", "candidates-json and impostors-json must be JSON objects", operation="verify_impostors")
    raw_suspect = cands.get(suspect)
    suspect_list = [raw_suspect] if isinstance(raw_suspect, str) else list(raw_suspect or [])
    emit_json(
        verify_impostors(
            txt,
            suspect,
            suspect_list,
            imps,
            iterations=iterations,
            mfw_size=mfw_size,
            seed=seed,
            source_label=str(target_file),
        )
    )


@cli.command("scan-watermarks")
@click.argument("text_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_scan_watermarks(text_file: Path) -> None:
    """Detect invisible Unicode markers and statistical token Z-score watermark signals."""
    txt = bounded_read_text(text_file, Budgets().max_bytes, operation="scan_watermarks")
    emit_json(scan_watermarks(txt, source_label=str(text_file)))


@cli.command("audit-veracity")
@click.argument("text_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--vault-json", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@click.option("--signatures-json", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_audit_veracity(text_file: Path, vault_json: Path | None, signatures_json: Path | None) -> None:
    """Compute Normalized Trust Score (entropy/burstiness/vault) & SDA model-family match."""
    b = Budgets()
    txt = bounded_read_text(text_file, b.max_bytes, operation="audit_veracity")
    vault_texts = bounded_read_json(vault_json, b.max_bytes, operation="vault_read") if vault_json else None
    sigs = bounded_read_json(signatures_json, b.max_bytes, operation="signatures_read") if signatures_json else None
    emit_json(audit_veracity(txt, vault_texts=vault_texts, signatures_doc=sigs, source_label=str(text_file)))


@cli.command("audit-rhetoric")
@click.argument("text_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_audit_rhetoric(text_file: Path) -> None:
    """Audit emphatic qualifiers, non-contracted denials, risk lexicons & claim contradictions."""
    b = Budgets()
    txt = bounded_read_text(text_file, b.max_bytes, operation="audit_rhetoric")
    emit_json(audit_rhetoric_and_logic(txt, budgets=b, source_label=str(text_file)))


@cli.command("ingest-records")
@click.argument("records_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_ingest_records(records_file: Path) -> None:
    """Ingest a typed records/1 payload and run full fingerprint + watermark + veracity + rhetoric audit."""
    b = Budgets()
    rec_doc = bounded_read_json(records_file, b.max_bytes, operation="ingest_records")
    combined, _ = ingest_records_payload(rec_doc, source_label=str(records_file))
    emit_json(audit_veracity(combined, source_label=str(records_file)))


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_inspect_bundle(bundle_file: Path) -> None:
    """Inspect and cryptographically verify a stylo_core.bundle/2 file."""
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_stylo_bundle(bundle, verify=True))


@cli.command("kg-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_kg_export(bundle_file: Path) -> None:
    """Export stylo_core.kg_triples/1 triples for harness-knowledge-graph."""
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="kg_export")
    emit_json(export_knowledge_graph_triples(bundle))


@cli.command("run-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest: Path, detail: str, output: Path | None) -> None:
    """Run the end-to-end stylometry, watermark, veracity & rhetorical forensics pipeline."""
    report = run_stylo_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
