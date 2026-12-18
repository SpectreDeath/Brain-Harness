# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for stylometry, watermark decoding, veracity & rhetorical forensics."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from stylo_core import (
    AnalysisRequest,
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
    inspect_stylo_bundle,
    normalize_corpora,
    run_stylo_analysis,
    run_stylo_pipeline,
    scan_watermarks,
    verify_impostors,
)
from stylo_core.fingerprint import extract_linguistic_fingerprint
from stylo_core.io_guard import TargetFailure, bounded_read_json, bounded_read_text


def _read_json_object(path: Path, budgets: Budgets, *, operation: str, label: str = "JSON file") -> dict[str, Any]:
    data = bounded_read_json(path, budgets.max_bytes, operation=operation)
    if not isinstance(data, dict):
        raise TargetFailure("malformed", f"{label} must be a JSON object", operation=operation, path=path)
    return data


def _read_json_list(path: Path, budgets: Budgets, *, operation: str, label: str = "JSON file") -> list[Any]:
    data = bounded_read_json(path, budgets.max_bytes, operation=operation)
    if not isinstance(data, list):
        raise TargetFailure("malformed", f"{label} must be a JSON array", operation=operation, path=path)
    return data


def _emit_report(report: dict[str, Any], *, detail: str, output: Path | None) -> None:
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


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
    cands = _read_json_object(candidates_json, b, operation="candidates_read", label="candidates-json")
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
    cands = _read_json_object(candidates_json, b, operation="candidates_read", label="candidates-json")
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
    a_docs = _read_json_list(corpus_a_json, b, operation="zeta_a", label="corpus_a_json")
    b_docs = _read_json_list(corpus_b_json, b, operation="zeta_b", label="corpus_b_json")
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
    cands = normalize_corpora(
        _read_json_object(candidates_json, b, operation="candidates_read", label="candidates-json"),
        operation="verify_impostors",
    )
    imps = _read_json_object(impostors_json, b, operation="impostors_read", label="impostors-json")
    emit_json(
        verify_impostors(
            txt,
            suspect,
            cands.get(suspect, []),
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
    vault_texts = _read_json_list(vault_json, b, operation="vault_read", label="vault-json") if vault_json else None
    sigs = _read_json_object(signatures_json, b, operation="signatures_read", label="signatures-json") if signatures_json else None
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
@click.option("--full-report", is_flag=True, default=False, help="Emit full pipeline_report/1 instead of veracity envelope/1.")
@guarded
def cmd_ingest_records(records_file: Path, full_report: bool) -> None:
    """Ingest a typed records/1 payload and run fingerprint, watermark, veracity & rhetoric audit."""
    b = Budgets()
    rec_doc = _read_json_object(records_file, b, operation="ingest_records", label="records_file")
    req = AnalysisRequest(records_payload=rec_doc, target_label=str(records_file))
    report = run_stylo_analysis(req, budgets=b)
    if full_report:
        emit_json(deliver_budgeted_result(report, detail="complete"))
        return
    ver_env = next(
        e for e in report["bundle"]["envelopes"]
        if (e.get("artifact") or {}).get("detected_kind") == "veracity_audit"
    )
    emit_json(ver_env)


@cli.command("analyze-json")
@click.argument("spec_file", type=str)
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="complete", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_analyze_json(spec_file: str, detail: str, output: Path | None) -> None:
    """Execute single-pass analysis from an AnalysisRequest JSON spec file or '-' stdin."""
    b = Budgets()
    if spec_file == "-":
        raw = sys.stdin.read(b.max_bytes + 1)
        if len(raw.encode("utf-8")) > b.max_bytes:
            raise TargetFailure("truncated", f"Stdin spec exceeds {b.max_bytes} bytes", operation="analyze_json")
        try:
            spec = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise TargetFailure("malformed", f"Invalid JSON on stdin: {exc}", operation="analyze_json") from exc
        if not isinstance(spec, dict):
            raise TargetFailure("malformed", "Stdin spec must be a JSON object", operation="analyze_json")
    else:
        spec = _read_json_object(Path(spec_file), b, operation="analyze_json", label="spec_file")
    report = run_stylo_analysis(AnalysisRequest.from_dict(spec), budgets=b)
    _emit_report(report, detail=detail, output=output)


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_inspect_bundle(bundle_file: Path) -> None:
    """Inspect and verify SHA-256 integrity of a stylo_core.bundle/2 file."""
    b = Budgets()
    bundle = _read_json_object(bundle_file, b, operation="inspect_bundle", label="bundle_file")
    emit_json(inspect_stylo_bundle(bundle, verify=True))


@cli.command("kg-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_kg_export(bundle_file: Path) -> None:
    """Export stylo_core.kg_triples/1 triples for harness-knowledge-graph."""
    b = Budgets()
    bundle = _read_json_object(bundle_file, b, operation="kg_export", label="bundle_file")
    emit_json(export_knowledge_graph_triples(bundle))


@cli.command("run-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest: Path, detail: str, output: Path | None) -> None:
    """Run the end-to-end stylometry, watermark, veracity & rhetorical forensics pipeline."""
    report = run_stylo_pipeline(manifest, budgets=Budgets())
    _emit_report(report, detail=detail, output=output)


if __name__ == "__main__":
    cli()
