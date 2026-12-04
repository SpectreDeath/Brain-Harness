# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for unified OSINT triage, correlation, case bundles & KG/GeoJSON/Isnad exports."""

from __future__ import annotations

import json
from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from osint_core.case_bundle import (
    DEFAULT_AGENT_RESULT_BUDGET_BYTES,
    deliver_budgeted_result,
    export_geospatial_geojson,
    export_isnad_claims,
    export_knowledge_graph_triples,
    inspect_case_bundle,
    pack_case_bundle,
    project_retained_view,
    render_case_record_markdown,
)
from osint_core.entity_pivots import correlate_entity_pivots
from osint_core.io_guard import Budgets, bounded_read_bytes, configure_utf8_streams, emit_json, guarded
from osint_core.osint_pipeline import run_osint_case_pipeline
from osint_core.triage import triage_target


@click.group(help="Unified OSINT triage gateway, entity correlation, tamper-evident case bundles & cross-harness exports.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("triage")
@click.argument("target", type=click.Path(exists=True, path_type=Path))
@click.option("--html", "html_out", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Optional HTML brief path.")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="complete", show_default=True)
@click.option("--budget-bytes", type=int, default=DEFAULT_AGENT_RESULT_BUDGET_BYTES, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_triage(target: Path, html_out: Path | None, detail: str, budget_bytes: int, output: Path | None) -> None:
    """Auto-detect and analyze a local OSINT file or case directory passively."""
    env = triage_target(target, html_out=html_out, budgets=Budgets())
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(env, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    delivered = deliver_budgeted_result(env, detail=detail, max_result_bytes=budget_bytes)
    emit_json(delivered, None)


@cli.command("correlate")
@click.argument("evidence_files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_correlate(evidence_files: tuple[Path, ...], output: Path | None) -> None:
    """Identify inferred=true entity pivot hypotheses across multiple OSINT envelopes."""
    b = Budgets()
    envs = [json.loads(bounded_read_bytes(p, b.max_bytes, operation="correlate_read").decode("utf-8")) for p in evidence_files]
    emit_json(correlate_entity_pivots(envs, budgets=b), output)


@cli.command("bundle-pack")
@click.argument("evidence_files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--case-id", default=None, help="Optional case identifier stored in case_metadata.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_bundle_pack(evidence_files: tuple[Path, ...], case_id: str | None, output: Path | None) -> None:
    """Pack multiple verified OSINT envelopes into an evidence_format=2 case bundle."""
    b = Budgets()
    envs = [json.loads(bounded_read_bytes(p, b.max_bytes, operation="bundle_pack_read").decode("utf-8")) for p in evidence_files]
    meta = {"case_id": case_id} if case_id else None
    emit_json(pack_case_bundle(envs, case_metadata=meta), output)


@cli.command("bundle-inspect")
@click.argument("bundle_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--filter-kind", default=None)
@click.option("--filter-sha256", default=None)
@click.option("--evidence-id", "evidence_id_filter", default=None)
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="complete", show_default=True)
@click.option("--budget-bytes", type=int, default=DEFAULT_AGENT_RESULT_BUDGET_BYTES, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_bundle_inspect(
    bundle_json: Path,
    filter_kind: str | None,
    filter_sha256: str | None,
    evidence_id_filter: str | None,
    detail: str,
    budget_bytes: int,
    output: Path | None,
) -> None:
    """Verify bundle integrity and inspect or filter entries under delivery budgets."""
    bundle = json.loads(bounded_read_bytes(bundle_json, Budgets().max_bytes, operation="bundle_inspect").decode("utf-8"))
    inspected = inspect_case_bundle(bundle, kind=filter_kind, sha256=filter_sha256, evidence_id_filter=evidence_id_filter)
    emit_json(deliver_budgeted_result(inspected, detail=detail, max_result_bytes=budget_bytes), output)


@cli.command("kg-export")
@click.argument("evidence_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_kg_export(evidence_json: Path, output: Path | None) -> None:
    """Export Knowledge Graph triples (with provenance & inferred flags) for harness-knowledge-graph."""
    obj = json.loads(bounded_read_bytes(evidence_json, Budgets().max_bytes, operation="kg_export").decode("utf-8"))
    emit_json(export_knowledge_graph_triples(obj), output)


@cli.command("geojson-export")
@click.argument("evidence_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_geojson_export(evidence_json: Path, output: Path | None) -> None:
    """Export GeoJSON FeatureCollection of EXIF/metadata coordinates for harness-geospatial-gis."""
    obj = json.loads(bounded_read_bytes(evidence_json, Budgets().max_bytes, operation="geojson_export").decode("utf-8"))
    emit_json(export_geospatial_geojson(obj), output)


@cli.command("isnad-export")
@click.argument("evidence_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_isnad_export(evidence_json: Path, output: Path | None) -> None:
    """Project verified sources vs hypothesis pivots into an Epistemic Isnad claim ledger."""
    obj = json.loads(bounded_read_bytes(evidence_json, Budgets().max_bytes, operation="isnad_export").decode("utf-8"))
    emit_json(export_isnad_claims(obj), output)


@cli.command("view")
@click.argument("evidence_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--collection", required=True, help="Facet or nested list collection name to page.")
@click.option("--offset", type=int, default=0, show_default=True)
@click.option("--limit", type=int, default=64, show_default=True)
@click.option("--fields", default="", help="Comma-separated field projection list.")
@click.option("--max-response-bytes", type=int, default=None, help="Optional response byte ceiling for auto-shrinking.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_view(
    evidence_json: Path,
    collection: str,
    offset: int,
    limit: int,
    fields: str,
    max_response_bytes: int | None,
    output: Path | None,
) -> None:
    """Page & project collections from a saved OSINT envelope offline without reopening targets."""
    env = json.loads(bounded_read_bytes(evidence_json, Budgets().max_bytes, operation="view_read").decode("utf-8"))
    f_list = [f.strip() for f in fields.split(",") if f.strip()] if fields else None
    emit_json(
        project_retained_view(
            env,
            collection=collection,
            offset=offset,
            limit=limit,
            fields=f_list,
            max_response_bytes=max_response_bytes,
        ),
        output,
    )


@cli.command("case-card")
@click.argument("evidence_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--case-id", default="OSINT-CASE-001", show_default=True)
@click.option("--title", default=None, help="Optional human title for the ICM investigation card.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Markdown output file (e.g. records/case-001.md).")
@guarded
def cmd_case_card(evidence_json: Path, case_id: str, title: str | None, output: Path | None) -> None:
    """Verify integrity and render an ICM investigation Markdown card for records/."""
    obj = json.loads(bounded_read_bytes(evidence_json, Budgets().max_bytes, operation="case_card").decode("utf-8"))
    md = render_case_record_markdown(obj, case_id=case_id, title=title)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(md, encoding="utf-8")
        emit_json({"status": "ok", "case_id": case_id, "output": str(output.name), "bytes": len(md.encode("utf-8"))}, None)
    else:
        print(md)


@cli.command("run-case")
@click.argument("target", type=click.Path(exists=True, path_type=Path))
@click.option("--case-id", default=None, help="Override case identifier.")
@click.option("--title", default=None, help="Override investigation title.")
@click.option("--hypotheses", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Optional JSON hypotheses list.")
@click.option("--output-dir", type=click.Path(file_okay=False, path_type=Path), default=None, help="Optional output folder for bundle, card, HTML brief & interchange JSONs.")
@click.option("--detail", type=click.Choice(["summary", "full"]), default="full", show_default=True)
@guarded
def cmd_run_case(
    target: Path,
    case_id: str | None,
    title: str | None,
    hypotheses: Path | None,
    output_dir: Path | None,
    detail: str,
) -> None:
    """Execute end-to-end passive OSINT case pipeline (triage -> resolution -> independence -> ACH -> exports)."""
    b = Budgets()
    hyps = json.loads(bounded_read_bytes(hypotheses, b.max_bytes, operation="load_hypotheses").decode("utf-8")) if hypotheses else None
    result = run_osint_case_pipeline(
        target,
        output_dir=output_dir,
        case_id=case_id,
        title=title,
        hypotheses=hyps,
        budgets=b,
    )
    if detail == "summary":
        trimmed = {k: v for k, v in result.items() if k not in ("bundle", "case_card_markdown")}
        emit_json(trimmed, None)
    else:
        emit_json(result, None)


if __name__ == "__main__":
    cli()
