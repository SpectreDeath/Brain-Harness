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
    audit_sources,
    connect_data_source,
    create_case,
    disconnect_data_source,
    ensure_external_storage_path,
    export_case_dossier,
    get_case,
    init_investigation_workspace,
    list_cases_across_sources,
    list_connected_sources,
    load_sources_registry,
    search_cases_across_sources,
    transition_case_status,
    update_case_task,
)
from osint_core.cloud_storage import (
    build_cloud_sync_plan,
    ingest_cloud_inventory,
    link_cloud_to_case,
    parse_cloud_uri,
)
from osint_core.cross_source_reasoner import reason_across_sources
from osint_core.corroboration import run_corroboration_pipeline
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


@cli.command("corroborate")
@click.argument("manifest_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--now-utc", default=None, help="Override evaluation UTC timestamp (ISO-8601).")
@click.option("--detail", type=click.Choice(["summary", "complete"]), default="complete", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_corroborate(manifest_json: Path, now_utc: str | None, detail: str, output: Path | None) -> None:
    """Score claim corroboration by independent sources as a Subjective Logic opinion with sealed envelope, bundle/2, and kg_triples/1."""
    report = run_corroboration_pipeline(manifest_json, now_utc=now_utc, budgets=Budgets())
    if detail == "summary":
        summary = {k: v for k, v in report.items() if k not in ("bundle", "envelope", "kg_triples")}
        emit_json(summary, output)
    else:
        emit_json(report, output)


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


def _resolve_cli_source(
    cases_dir: Path | None,
    source_id: str | None = None,
    *,
    require_writable: bool = False,
    allow_in_repo: bool = False,
) -> Path:
    if cases_dir is not None:
        return ensure_external_storage_path(cases_dir, allow_in_repo=allow_in_repo, operation="resolve_cli_source")
    _, sources = load_sources_registry(allow_in_repo=allow_in_repo)
    if source_id:
        match = next((s for s in sources if str(s["source_id"]) == source_id), None)
        if match is None:
            raise TargetFailure("selection", f"Data source {source_id!r} is not connected", operation="resolve_cli_source")
    elif len(sources) == 1:
        match = sources[0]
    elif len(sources) > 1:
        ids = ", ".join(str(s["source_id"]) for s in sources)
        raise TargetFailure("selection", f"Multiple sources connected ({ids}); specify --source or --cases-dir", operation="resolve_cli_source")
    else:
        raise TargetFailure(
            "selection",
            "No external data source connected and --cases-dir omitted. Connect a folder in place with 'source-add <DIR>' or pass '--cases-dir <EXTERNAL_DIR>' so data is never imported into the repository.",
            operation="resolve_cli_source",
        )
    if require_writable and str(match.get("mode") or "read_write") == "read_only":
        raise TargetFailure("access", f"Data source {match['source_id']!r} is read_only; edits are blocked", operation="resolve_cli_source")
    return ensure_external_storage_path(str(match["root_path"]), allow_in_repo=allow_in_repo, operation="resolve_cli_source")


def _resolve_cli_sources(
    cases_dirs: tuple[Path, ...] | Path | None,
    source_id: str | None = None,
    *,
    allow_in_repo: bool = False,
) -> list[dict[str, object]]:
    explicit: list[Path] = []
    if isinstance(cases_dirs, Path):
        explicit.append(cases_dirs)
    elif cases_dirs:
        explicit.extend(cases_dirs)
    if explicit:
        out: list[dict[str, object]] = []
        for idx, p in enumerate(explicit, start=1):
            r = ensure_external_storage_path(p, allow_in_repo=allow_in_repo, operation="resolve_cli_sources")
            out.append({"source_id": (r.name or f"source-{idx}").lower(), "label": r.name or str(idx), "root_path": str(r), "mode": "read_write", "kind": "local_dir"})
        return out
    _, sources = load_sources_registry(allow_in_repo=allow_in_repo)
    if source_id:
        filtered = [s for s in sources if str(s["source_id"]) == source_id]
        if not filtered:
            raise TargetFailure("selection", f"Data source {source_id!r} is not connected", operation="resolve_cli_sources")
        return list(filtered)
    if not sources:
        raise TargetFailure(
            "selection",
            "No external data sources connected. Connect folders in place with 'source-add <DIR>' or pass '--cases-dir <EXTERNAL_DIR>'.",
            operation="resolve_cli_sources",
        )
    return list(sources)


@cli.command("source-add")
@click.argument("root_path", type=click.Path(file_okay=False, path_type=Path))
@click.option("--id", "source_id", default=None, help="Short source identifier (defaults to folder slug).")
@click.option("--label", default="", help="Display label for this data source.")
@click.option("--mode", type=click.Choice(["read_write", "read_only"]), default="read_write", show_default=True)
@click.option("--kind", type=click.Choice(["local_dir", "synced_cloud", "network_share", "removable_drive"]), default="local_dir", show_default=True)
@click.option("--cloud-uri", default=None, help="Optional paired cloud remote URI (e.g. gdrive://folders/...).")
@click.option("--create", "create_if_missing", is_flag=True, help="Create external folder if it does not yet exist.")
@click.option("--registry", "registry_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--allow-in-repo", is_flag=True, help="Allow paths inside a git repo (blocked by default).")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_source_add(
    root_path: Path,
    source_id: str | None,
    label: str,
    mode: str,
    kind: str,
    cloud_uri: str | None,
    create_if_missing: bool,
    registry_path: Path | None,
    allow_in_repo: bool,
    output: Path | None,
) -> None:
    """Connect an external directory, drive, or synced cloud folder in place (never imports into repo)."""
    env = connect_data_source(
        root_path,
        source_id=source_id,
        label=label,
        mode=mode,
        kind=kind,
        cloud_uri=cloud_uri,
        registry_path=registry_path,
        allow_in_repo=allow_in_repo,
        create_if_missing=create_if_missing,
        budgets=Budgets(),
    )
    emit_json(env, output)


@cli.command("workspace-init")
@click.argument("root_path", type=click.Path(file_okay=False, path_type=Path))
@click.option("--id", "source_id", default=None, help="Short source identifier for the connected cases/ directory.")
@click.option("--label", default="", help="Display label for the investigation workspace.")
@click.option("--kind", type=click.Choice(["local_dir", "synced_cloud", "network_share", "removable_drive"]), default="local_dir", show_default=True)
@click.option("--cloud-uri", default=None, help="Optional paired cloud remote URI.")
@click.option("--no-connect", is_flag=True, help="Create workspace directories without registering cases/ in sources.json.")
@click.option("--registry", "registry_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--allow-in-repo", is_flag=True, help="Allow paths inside a git repo (blocked by default).")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_workspace_init(
    root_path: Path,
    source_id: str | None,
    label: str,
    kind: str,
    cloud_uri: str | None,
    no_connect: bool,
    registry_path: Path | None,
    allow_in_repo: bool,
    output: Path | None,
) -> None:
    """Scaffold a standard external investigation layout and connect cases/ in place."""
    env = init_investigation_workspace(
        root_path,
        source_id=source_id,
        label=label,
        kind=kind,
        cloud_uri=cloud_uri,
        connect=not no_connect,
        registry_path=registry_path,
        allow_in_repo=allow_in_repo,
        budgets=Budgets(),
    )
    emit_json(env, output)


@cli.command("source-list")
@click.option("--registry", "registry_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_source_list(registry_path: Path | None, output: Path | None) -> None:
    """List connected external OSINT data sources and their mount status."""
    emit_json(list_connected_sources(registry_path=registry_path, budgets=Budgets()), output)


@cli.command("source-remove")
@click.argument("source_id")
@click.option("--registry", "registry_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_source_remove(source_id: str, registry_path: Path | None, output: Path | None) -> None:
    """Detach a data source connection from the registry without deleting files on disk."""
    emit_json(disconnect_data_source(source_id, registry_path=registry_path, budgets=Budgets()), output)


@cli.command("case-create")
@click.argument("case_id")
@click.option("--title", required=True)
@click.option("--lead", default="")
@click.option("--tag", "tags", multiple=True)
@click.option("--summary", default="")
@click.option("--source", "source_id", default=None, help="Connected external data source ID.")
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--allow-in-repo", is_flag=True, help="Allow writing inside a git repo (blocked by default).")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_create(
    case_id: str,
    title: str,
    lead: str,
    tags: tuple[str, ...],
    summary: str,
    source_id: str | None,
    cases_dir: Path | None,
    allow_in_repo: bool,
    output: Path | None,
) -> None:
    """Create a persistent hash-chained OSINT investigation case inside an external source."""
    cdir = _resolve_cli_source(cases_dir, source_id, require_writable=True, allow_in_repo=allow_in_repo)
    env = create_case(cdir, case_id=case_id, title=title, lead=lead, tags=tags, summary=summary, allow_in_repo=allow_in_repo, budgets=Budgets())
    emit_json(env, output)


@cli.command("case-list")
@click.option("--status", default=None)
@click.option("--tag", default=None)
@click.option("--source", "source_id", default=None, help="Filter to one connected data source.")
@click.option("--cases-dir", "cases_dirs", type=click.Path(file_okay=False, path_type=Path), multiple=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_list(status: str | None, tag: str | None, source_id: str | None, cases_dirs: tuple[Path, ...], output: Path | None) -> None:
    """List persistent OSINT cases across connected external data sources."""
    srcs = _resolve_cli_sources(cases_dirs, source_id)
    emit_json(list_cases_across_sources(srcs, status=status, tag=tag, budgets=Budgets()), output)


@cli.command("case-show")
@click.argument("case_id")
@click.option("--source", "source_id", default=None)
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_show(case_id: str, source_id: str | None, cases_dir: Path | None, output: Path | None) -> None:
    """Verify custody chain and inspect a persistent OSINT case."""
    cdir = _resolve_cli_source(cases_dir, source_id, require_writable=False)
    emit_json(get_case(cdir, case_id, budgets=Budgets()), output)


@cli.command("case-add-evidence")
@click.argument("case_id")
@click.option("--file", "evidence_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@click.option("--ref", "evidence_ref", default=None)
@click.option("--sha256", "artifact_sha256", default=None)
@click.option("--kind", default="capture", show_default=True)
@click.option("--label", default="")
@click.option("--source", "source_id", default=None)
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
    source_id: str | None,
    cases_dir: Path | None,
    output: Path | None,
) -> None:
    """Attach an in-place evidence reference (never copied) to a managed case."""
    cdir = _resolve_cli_source(cases_dir, source_id, require_writable=True)
    env = add_case_evidence(
        cdir,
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
@click.option("--source", "source_id", default=None)
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_note(case_id: str, note: str, author: str, hypothesis_id: str | None, source_id: str | None, cases_dir: Path | None, output: Path | None) -> None:
    """Append a secret-redacted analytical note to a managed case in place."""
    cdir = _resolve_cli_source(cases_dir, source_id, require_writable=True)
    env = add_case_note(cdir, case_id, note=note, author=author, hypothesis_id=hypothesis_id, budgets=Budgets())
    emit_json(env, output)


@cli.command("case-status")
@click.argument("case_id")
@click.argument("status")
@click.option("--reason", default="")
@click.option("--source", "source_id", default=None)
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_status(case_id: str, status: str, reason: str, source_id: str | None, cases_dir: Path | None, output: Path | None) -> None:
    """Transition a case lifecycle status (open/active/paused/closed/archived) in place."""
    cdir = _resolve_cli_source(cases_dir, source_id, require_writable=True)
    env = transition_case_status(cdir, case_id, status=status, reason=reason, budgets=Budgets())
    emit_json(env, output)


@cli.command("case-add-entity")
@click.argument("case_id")
@click.option("--type", "entity_type", required=True, help="Entity type (domain/ip/email/handle/org/person/hash/url/other).")
@click.option("--value", required=True, help="Subject/entity value.")
@click.option("--role", default="subject", show_default=True)
@click.option("--confidence", type=float, default=1.0, show_default=True)
@click.option("--notes", default="")
@click.option("--source", "source_id", default=None)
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
    source_id: str | None,
    cases_dir: Path | None,
    output: Path | None,
) -> None:
    """Register or deduplicate a tracked subject/entity inside an external case."""
    cdir = _resolve_cli_source(cases_dir, source_id, require_writable=True)
    env = add_case_entity(
        cdir,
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
@click.option("--source", "source_id", default=None)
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
    source_id: str | None,
    cases_dir: Path | None,
    output: Path | None,
) -> None:
    """Add an investigative task (--title) or update task status (--task-id --status) in place."""
    cdir = _resolve_cli_source(cases_dir, source_id, require_writable=True)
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
@click.option("--source", "source_id", default=None)
@click.option("--cases-dir", "cases_dirs", type=click.Path(file_okay=False, path_type=Path), multiple=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_search(query: str, status: str | None, tag: str | None, source_id: str | None, cases_dirs: tuple[Path, ...], output: Path | None) -> None:
    """Search across all connected external data sources without moving data."""
    srcs = _resolve_cli_sources(cases_dirs, source_id)
    env = search_cases_across_sources(srcs, query, status=status, tag=tag, budgets=Budgets())
    emit_json(env, output)


@cli.command("case-reason")
@click.argument("question", required=False, default="")
@click.option("--indicator", "indicators", multiple=True, help="Seed indicator(s) to focus reasoning across sources.")
@click.option("--source", "source_id", default=None, help="Limit reasoning to one connected source ID.")
@click.option("--cases-dir", "cases_dirs", type=click.Path(file_okay=False, path_type=Path), multiple=True)
@click.option("--no-loose-files", is_flag=True, help="Skip scanning loose capture files in connected folders.")
@click.option("--no-scan-evidence", is_flag=True, help="Skip scanning in-source evidence capture files.")
@click.option("--format", "fmt", type=click.Choice(["json", "markdown"]), default="json", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_reason(
    question: str,
    indicators: tuple[str, ...],
    source_id: str | None,
    cases_dirs: tuple[Path, ...],
    no_loose_files: bool,
    no_scan_evidence: bool,
    fmt: str,
    output: Path | None,
) -> None:
    """Synthesize pivots, transitive clusters, timelines, and open leads across all connected sources."""
    srcs = _resolve_cli_sources(cases_dirs, source_id)
    env = reason_across_sources(
        srcs,
        question=question,
        seed_indicators=indicators,
        include_loose_files=not no_loose_files,
        scan_case_evidence_files=not no_scan_evidence,
        budgets=Budgets(),
    )
    if fmt == "markdown":
        md = env["facets"]["cross_source_reasoning"]["data"]["summary_markdown"]
        if output is not None:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(md, encoding="utf-8")
        else:
            click.echo(md)
        return
    emit_json(env, output)


@cli.command("case-audit")
@click.option("--rebuild-index", is_flag=True, help="Rebuild index.json in writable connected sources.")
@click.option("--source", "source_id", default=None)
@click.option("--cases-dir", "cases_dirs", type=click.Path(file_okay=False, path_type=Path), multiple=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_audit(rebuild_index: bool, source_id: str | None, cases_dirs: tuple[Path, ...], output: Path | None) -> None:
    """Verify hash-chained custody integrity across every connected data source."""
    srcs = _resolve_cli_sources(cases_dirs, source_id)
    env = audit_sources(srcs, rebuild_index=rebuild_index, budgets=Budgets())
    emit_json(env, output)


@cli.command("case-export")
@click.argument("case_id")
@click.option("--out-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--records-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--no-sync-records", is_flag=True, help="Skip syncing in-source _records/case-<slug>.md and _index.md.")
@click.option("--source", "source_id", default=None)
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--allow-in-repo", is_flag=True, help="Allow writing inside a git repo (blocked by default).")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_case_export(
    case_id: str,
    out_dir: Path | None,
    records_dir: Path | None,
    no_sync_records: bool,
    source_id: str | None,
    cases_dir: Path | None,
    allow_in_repo: bool,
    output: Path | None,
) -> None:
    """Export Markdown + HTML investigation dossier in place inside the case's data source."""
    cdir = _resolve_cli_source(cases_dir, source_id, require_writable=True, allow_in_repo=allow_in_repo)
    eff_records = None if no_sync_records else (records_dir or (cdir / "_records"))
    eff_out = out_dir or (cdir / case_id / "exports")
    env = export_case_dossier(cdir, case_id, out_dir=eff_out, records_dir=eff_records, allow_in_repo=allow_in_repo, budgets=Budgets())
    emit_json(env, output)


@cli.command("case-dashboard")
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", type=int, default=8767, show_default=True)
@click.option("--open-browser", is_flag=True)
@click.option("--cases-dir", "cases_dirs", type=click.Path(file_okay=False, path_type=Path), multiple=True, help="Mount one or more external case directories simultaneously.")
@click.option("--records-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--registry", "registry_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--allow-in-repo", is_flag=True, help="Allow repo paths (blocked by default).")
@guarded
def cmd_case_dashboard(
    host: str,
    port: int,
    open_browser: bool,
    cases_dirs: tuple[Path, ...],
    records_dir: Path | None,
    registry_path: Path | None,
    allow_in_repo: bool,
) -> None:
    """Launch the loopback Multi-Source OSINT Case Manager browser dashboard."""
    serve_case_dashboard(
        _HARNESS_ROOT,
        cases_dirs=cases_dirs or None,
        records_dir=records_dir,
        sources_registry=registry_path,
        use_registry=True,
        allow_in_repo=allow_in_repo,
        host=host,
        port=port,
        open_browser=open_browser,
    )


@cli.command("cloud-link")
@click.argument("case_id")
@click.argument("uri")
@click.option("--provider", default=None, help="Optional explicit provider: gdrive, dropbox, onedrive, s3, gcs.")
@click.option("--role", default="evidence_vault", show_default=True)
@click.option("--writable", is_flag=True, default=False, help="Mark remote target writable for sync plans.")
@click.option("--label", default="")
@click.option("--source", "source_id", default=None)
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
    source_id: str | None,
    cases_dir: Path | None,
    output: Path | None,
) -> None:
    """Bind a cloud storage URI (Google Drive URL/ID, Dropbox, OneDrive, S3, GCS) onto a managed case."""
    cdir = _resolve_cli_source(cases_dir, source_id, require_writable=True)
    env = link_cloud_to_case(
        cdir,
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
@click.option("--source", "source_id", default=None)
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_cloud_sync_plan(case_id: str, bundle_path: Path | None, source_id: str | None, cases_dir: Path | None, output: Path | None) -> None:
    """Build a non-destructive upload/sync manifest linking a case's local artifacts to bound cloud folders."""
    cdir = _resolve_cli_source(cases_dir, source_id, require_writable=False)
    env = build_cloud_sync_plan(cdir, case_id, bundle_path=bundle_path, budgets=Budgets())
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
        lower = msg.lower()
        if any(tok in lower for tok in ("rate_limit_exceeded", "ratelimitexceeded", "quota exceeded", "too many requests", "error 429", "http 429")):
            status = 429 if ("429" in lower or "too many requests" in lower) else (403 if "403" in lower else None)
            raise TargetFailure(
                "io",
                f"gdrive readonly ls rate-limited ({proc.returncode}): {msg}",
                operation="cloud_pull_gdrive",
                transient=True,
                status_code=status,
            )
        if any(tok in lower for tok in ("auth", "credential", "sign in")):
            raise TargetFailure("access", f"Google Drive plugin requires OAuth sign-in in Plugins Manager: {msg}", operation="cloud_pull_gdrive")
        transient = any(tok in lower for tok in ("timed out", "timeout", "temporarily unavailable", "503", "502", "connection reset"))
        status = 503 if "503" in lower else (502 if "502" in lower else None)
        raise TargetFailure("io", f"gdrive readonly ls failed ({proc.returncode}): {msg}", operation="cloud_pull_gdrive", transient=transient, status_code=status)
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
@click.option("--source", "source_id", default=None)
@click.option("--cases-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--attach", is_flag=True, default=False, help="Save sealed envelope under external case evidence/ and log custody.")
@click.option("--source-mode", type=click.Choice(["offline_capture", "live", "cached"]), default="offline_capture", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_vt_ingest(
    report_json: Path,
    indicator: str | None,
    indicator_type: str | None,
    case_id: str | None,
    source_id: str | None,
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
        cdir = _resolve_cli_source(cases_dir, source_id, require_writable=True)
        result = attach_virustotal_to_case(
            cdir,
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
        cdir = _resolve_cli_source(cases_dir, None, require_writable=False)
        combined["case"] = get_case(cdir, case_id, budgets=b)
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
