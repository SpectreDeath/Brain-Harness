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
import shutil
import subprocess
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
from osint_core.case_dashboard import serve_case_dashboard
from osint_core.case_manager import (
    add_case_entity,
    add_case_evidence,
    add_case_note,
    add_case_task,
    audit_all_cases,
    create_case,
    export_case_dossier,
    get_case,
    list_cases,
    search_cases,
    transition_case_status,
    update_case_task,
)
from osint_core.cloud_storage import (
    build_cloud_sync_plan,
    ingest_cloud_inventory,
    link_cloud_to_case,
    parse_cloud_uri,
)
from osint_core.entity_pivots import correlate_entity_pivots
from osint_core.io_guard import Budgets, TargetFailure, bounded_read_bytes, configure_utf8_streams, emit_json, guarded
from osint_core.osint_pipeline import run_osint_case_pipeline
from osint_core.threat_intel import (
    attach_virustotal_to_case,
    build_enrichment_plan,
    classify_indicator,
    ingest_virustotal_report,
)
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


def _default_cases_dir(cases_dir: Path | None) -> Path:
    return cases_dir if cases_dir is not None else (_HARNESS_ROOT / "cases")


@cli.command("case-create")
@click.argument("case_id")
@click.option("--title", required=True)
@click.option("--lead", default="")
@click.option("--tag", "tags", multiple=True)
@click.option("--summary", default="")
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_create(case_id: str, title: str, lead: str, tags: tuple[str, ...], summary: str, cases_dir: Path | None, output: Path | None) -> None:
    """Create a persistent hash-chained OSINT investigation case."""
    env = create_case(_default_cases_dir(cases_dir), case_id=case_id, title=title, lead=lead, tags=tags, summary=summary, budgets=Budgets())
    emit_json(env, output)


@cli.command("case-list")
@click.option("--status", default=None)
@click.option("--tag", default=None)
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_list(status: str | None, tag: str | None, cases_dir: Path | None, output: Path | None) -> None:
    """List persistent OSINT cases from cases/index.json."""
    emit_json(list_cases(_default_cases_dir(cases_dir), status=status, tag=tag, budgets=Budgets()), output)


@cli.command("case-show")
@click.argument("case_id")
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_show(case_id: str, cases_dir: Path | None, output: Path | None) -> None:
    """Verify custody chain and inspect a persistent OSINT case."""
    emit_json(get_case(_default_cases_dir(cases_dir), case_id, budgets=Budgets()), output)


@cli.command("case-add-evidence")
@click.argument("case_id")
@click.option("--file", "evidence_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@click.option("--ref", "evidence_ref", default=None)
@click.option("--sha256", "artifact_sha256", default=None)
@click.option("--kind", default="capture", show_default=True)
@click.option("--label", default="")
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_add_evidence(
    case_id: str,
    evidence_path: Path | None,
    evidence_ref: str | None,
    artifact_sha256: str | None,
    kind: str,
    label: str,
    cases_dir: Path | None,
    output: Path | None,
) -> None:
    """Attach an evidence artifact, envelope, or bundle reference to a managed case."""
    env = add_case_evidence(
        _default_cases_dir(cases_dir),
        case_id,
        evidence_path=evidence_path,
        evidence_id_ref=evidence_ref,
        artifact_sha256=artifact_sha256,
        kind=kind,
        label=label,
        budgets=Budgets(),
    )
    emit_json(env, output)


@cli.command("case-note")
@click.argument("case_id")
@click.option("--note", required=True)
@click.option("--author", default="analyst", show_default=True)
@click.option("--hypothesis", "hypothesis_id", default=None)
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_note(case_id: str, note: str, author: str, hypothesis_id: str | None, cases_dir: Path | None, output: Path | None) -> None:
    """Append a secret-redacted analytical note to a managed case."""
    env = add_case_note(_default_cases_dir(cases_dir), case_id, note=note, author=author, hypothesis_id=hypothesis_id, budgets=Budgets())
    emit_json(env, output)


@cli.command("case-status")
@click.argument("case_id")
@click.argument("status")
@click.option("--reason", default="")
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_status(case_id: str, status: str, reason: str, cases_dir: Path | None, output: Path | None) -> None:
    """Transition a case lifecycle status (open/active/paused/closed/archived)."""
    env = transition_case_status(_default_cases_dir(cases_dir), case_id, status=status, reason=reason, budgets=Budgets())
    emit_json(env, output)


@cli.command("case-add-entity")
@click.argument("case_id")
@click.option("--type", "entity_type", required=True, help="Entity type (domain/ip/email/handle/org/person/hash/url/other).")
@click.option("--value", required=True, help="Subject/entity value.")
@click.option("--role", default="subject", show_default=True)
@click.option("--confidence", type=float, default=1.0, show_default=True)
@click.option("--notes", default="")
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_add_entity(
    case_id: str,
    entity_type: str,
    value: str,
    role: str,
    confidence: float,
    notes: str,
    cases_dir: Path | None,
    output: Path | None,
) -> None:
    """Register or deduplicate a tracked subject/entity inside an investigation case."""
    env = add_case_entity(
        _default_cases_dir(cases_dir),
        case_id,
        entity_type=entity_type,
        value=value,
        role=role,
        confidence=confidence,
        notes=notes,
        budgets=Budgets(),
    )
    emit_json(env, output)


@cli.command("case-task")
@click.argument("case_id")
@click.option("--title", default=None, help="Create a new task with this title.")
@click.option("--assignee", default="analyst", show_default=True)
@click.option("--priority", default="medium", show_default=True)
@click.option("--task-id", default=None, help="Existing task ID (e.g. T-001) to update.")
@click.option("--status", default=None, help="New task status (pending/in_progress/done/blocked).")
@click.option("--outcome", default="", help="Optional outcome or resolution summary when updating.")
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_task(
    case_id: str,
    title: str | None,
    assignee: str,
    priority: str,
    task_id: str | None,
    status: str | None,
    outcome: str,
    cases_dir: Path | None,
    output: Path | None,
) -> None:
    """Add an investigative task (--title) or update task status (--task-id --status)."""
    cdir = _default_cases_dir(cases_dir)
    if task_id:
        env = update_case_task(cdir, case_id, task_id, status=status or "", outcome=outcome, budgets=Budgets())
    elif title:
        env = add_case_task(cdir, case_id, title=title, assignee=assignee, priority=priority, budgets=Budgets())
    else:
        raise click.UsageError("Provide either --title (to add a task) or --task-id and --status (to update one).")
    emit_json(env, output)


@cli.command("case-search")
@click.argument("query")
@click.option("--status", default=None)
@click.option("--tag", default=None)
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_search(query: str, status: str | None, tag: str | None, cases_dir: Path | None, output: Path | None) -> None:
    """Search across managed cases' metadata, subjects, tasks, notes, evidence, and cloud links."""
    env = search_cases(_default_cases_dir(cases_dir), query, status=status, tag=tag, budgets=Budgets())
    emit_json(env, output)


@cli.command("case-audit")
@click.option("--rebuild-index", is_flag=True, help="Rebuild cases/index.json from verified case chains.")
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_audit(rebuild_index: bool, cases_dir: Path | None, output: Path | None) -> None:
    """Verify hash-chained custody integrity across every managed case."""
    env = audit_all_cases(_default_cases_dir(cases_dir), rebuild_index=rebuild_index, budgets=Budgets())
    emit_json(env, output)


@cli.command("case-export")
@click.argument("case_id")
@click.option("--out-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--records-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--no-sync-records", is_flag=True, help="Skip syncing case-<slug>.md and records/_index.md.")
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_export(
    case_id: str,
    out_dir: Path | None,
    records_dir: Path | None,
    no_sync_records: bool,
    cases_dir: Path | None,
    output: Path | None,
) -> None:
    """Export a Markdown + HTML investigation dossier and sync ICM records/."""
    cdir = _default_cases_dir(cases_dir)
    default_root = _default_cases_dir(None).parent
    eff_records = None if no_sync_records else (records_dir or (default_root / "records"))
    eff_out = out_dir or (cdir / case_id / "exports")
    env = export_case_dossier(cdir, case_id, out_dir=eff_out, records_dir=eff_records, budgets=Budgets())
    emit_json(env, output)


@cli.command("case-dashboard")
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", type=int, default=8767, show_default=True)
@click.option("--open-browser", is_flag=True)
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--records-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_dashboard(
    host: str,
    port: int,
    open_browser: bool,
    cases_dir: Path | None,
    records_dir: Path | None,
) -> None:
    """Launch the local loopback OSINT Case Manager browser dashboard."""
    root = _default_cases_dir(None).parent
    cdir = _default_cases_dir(cases_dir)
    rdir = records_dir or (root / "records")
    serve_case_dashboard(root, cases_dir=cdir, records_dir=rdir, host=host, port=port, open_browser=open_browser)


@cli.command("cloud-link")
@click.argument("case_id")
@click.argument("uri")
@click.option("--provider", default=None, help="Optional explicit provider: gdrive, dropbox, onedrive, s3, gcs.")
@click.option("--role", default="evidence_vault", show_default=True)
@click.option("--writable", is_flag=True, default=False, help="Mark remote target writable for sync plans.")
@click.option("--label", default="")
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_cloud_link(
    case_id: str,
    uri: str,
    provider: str | None,
    role: str,
    writable: bool,
    label: str,
    cases_dir: Path | None,
    output: Path | None,
) -> None:
    """Bind a cloud storage URI (Google Drive URL/ID, Dropbox, OneDrive, S3, GCS) onto a managed case."""
    env = link_cloud_to_case(
        _default_cases_dir(cases_dir),
        case_id,
        uri=uri,
        provider=provider,
        role=role,
        read_only=not writable,
        label=label,
        budgets=Budgets(),
    )
    emit_json(env, output)


@cli.command("cloud-ingest")
@click.argument("inventory_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--provider", default=None)
@click.option("--remote-uri", default=None)
@click.option("--case-id", default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_cloud_ingest(inventory_json: Path, provider: str | None, remote_uri: str | None, case_id: str | None, output: Path | None) -> None:
    """Ingest exported cloud folder/bucket JSON listings and check public exposure posture."""
    env = ingest_cloud_inventory(inventory_json, provider=provider, remote_uri=remote_uri, case_id=case_id, budgets=Budgets())
    emit_json(env, output)


@cli.command("cloud-sync-plan")
@click.argument("case_id")
@click.option("--bundle", "bundle_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_cloud_sync_plan(case_id: str, bundle_path: Path | None, cases_dir: Path | None, output: Path | None) -> None:
    """Build a non-destructive upload/sync manifest linking a case's local artifacts to bound cloud folders."""
    env = build_cloud_sync_plan(_default_cases_dir(cases_dir), case_id, bundle_path=bundle_path, budgets=Budgets())
    emit_json(env, output)


@cli.command("cloud-pull-gdrive")
@click.argument("folder_id_or_url")
@click.option("--max", "max_items", type=int, default=50, show_default=True)
@click.option("--case-id", default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_cloud_pull_gdrive(folder_id_or_url: str, max_items: int, case_id: str | None, output: Path | None) -> None:
    """Fetch read-only folder metadata via installed `gdrive readonly ls` plugin CLI into osint_core.envelope/1."""
    parsed = parse_cloud_uri(folder_id_or_url, provider="gdrive")
    exe = shutil.which("gdrive")
    if not exe:
        raise TargetFailure(
            "access",
            "gdrive CLI is not on PATH; initialize the Google Drive plugin or pass an exported JSON to `cloud-ingest`.",
            operation="cloud_pull_gdrive",
        )
    proc = subprocess.run(
        [exe, "readonly", "ls", parsed["remote_id"], "--max", str(max_items), "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or "").strip()
        if "auth" in msg.lower() or "credential" in msg.lower() or "sign in" in msg.lower():
            raise TargetFailure("access", f"Google Drive plugin requires OAuth sign-in in Plugins Manager: {msg}", operation="cloud_pull_gdrive")
        raise TargetFailure("io", f"gdrive readonly ls failed ({proc.returncode}): {msg}", operation="cloud_pull_gdrive")
    try:
        raw_payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise TargetFailure("malformed", f"Unexpected non-JSON output from gdrive CLI: {exc}", operation="cloud_pull_gdrive", format="json") from exc
    env = ingest_cloud_inventory(
        raw_payload,
        provider="gdrive",
        remote_uri=parsed["canonical_uri"],
        case_id=case_id,
        source_mode="live",
        budgets=Budgets(),
    )
    emit_json(env, output)


@cli.command("vt-ingest")
@click.argument("report_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--indicator", default=None, help="Optional indicator override when report payload omits it.")
@click.option("--indicator-type", default=None, help="Optional indicator type override (file, domain, ip, url).")
@click.option("--case-id", default=None, help="Case ID to associate with (required when --attach is set).")
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--attach", is_flag=True, default=False, help="Save sealed envelope under case evidence/ and log custody.")
@click.option("--source-mode", type=click.Choice(["offline_capture", "live", "cached"]), default="offline_capture", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_vt_ingest(
    report_json: Path,
    indicator: str | None,
    indicator_type: str | None,
    case_id: str | None,
    cases_dir: Path | None,
    attach: bool,
    source_mode: str,
    output: Path | None,
) -> None:
    """Ingest a VirusTotal v3 API or VTAI MCP JSON report into osint_core.envelope/1."""
    b = Budgets()
    if attach:
        if not case_id:
            raise TargetFailure("selection", "--attach requires --case-id", operation="vt_ingest")
        result = attach_virustotal_to_case(
            _default_cases_dir(cases_dir),
            case_id,
            report_json,
            indicator=indicator,
            indicator_type=indicator_type,
            source_mode=source_mode,
            budgets=b,
        )
        emit_json(result, output)
        return
    env = ingest_virustotal_report(
        report_json,
        indicator=indicator,
        indicator_type=indicator_type,
        case_id=case_id,
        source_mode=source_mode,
        budgets=b,
    )
    emit_json(env, output)


@cli.command("ioc-enrich")
@click.option("--target", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Local envelope/bundle/report JSON.")
@click.option("--indicator", "indicators", multiple=True, help="Explicit hash, domain, global IP, or URL to include (repeatable).")
@click.option("--case-id", default=None, help="Include artifacts from a managed case under --cases-dir.")
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--allow-full-url", is_flag=True, default=False, help="Keep full URLs with query/fragment instead of domain-only downgrades.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_ioc_enrich(
    target: Path | None,
    indicators: tuple[str, ...],
    case_id: str | None,
    cases_dir: Path | None,
    allow_full_url: bool,
    output: Path | None,
) -> None:
    """Plan deduplicated, policy-compliant VirusTotal MCP lookups from artifacts, cases, or indicators."""
    b = Budgets()
    prefer_dom = not allow_full_url
    if target is None and not indicators and not case_id:
        raise TargetFailure("selection", "Provide --target, --case-id, or at least one --indicator", operation="ioc_enrich")

    if target is not None and not indicators and not case_id:
        emit_json(build_enrichment_plan(target, prefer_domain_over_url=prefer_dom, case_id=case_id, budgets=b), output)
        return
    if indicators and target is None and not case_id:
        emit_json(build_enrichment_plan(list(indicators), prefer_domain_over_url=prefer_dom, case_id=case_id, budgets=b), output)
        return

    combined: dict[str, object] = {}
    if target is not None:
        combined["target"] = json.loads(bounded_read_bytes(target, b.max_bytes, operation="ioc_enrich_target").decode("utf-8"))
    if case_id:
        combined["case"] = get_case(_default_cases_dir(cases_dir), case_id, budgets=b)
    if indicators:
        grouped: dict[str, list[str]] = {"sha256": [], "domains": [], "ips": [], "urls": []}
        key_map = {"file": "sha256", "domain": "domains", "ip": "ips", "url": "urls"}
        for raw_ind in indicators:
            info = classify_indicator(raw_ind)
            grouped[key_map[info["indicator_type"]]].append(info["indicator"])
        combined["explicit"] = grouped
    emit_json(build_enrichment_plan(combined, prefer_domain_over_url=prefer_dom, case_id=case_id, budgets=b), output)


if __name__ == "__main__":
    cli()
