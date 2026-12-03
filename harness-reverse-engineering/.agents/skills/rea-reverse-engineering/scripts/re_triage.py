# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for unified passive RE triage, entropy, IOC extraction & optional YARA.

Delegates to `_tools/re_core/triage.py` (pure Python stdlib, offline,
strictly passive/non-executing).
"""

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

from re_core.ecosystem_bridges import (
    DEFAULT_AGENT_RESULT_BUDGET_BYTES,
    deliver_budgeted_bundle,
    deliver_budgeted_envelope,
    export_knowledge_graph_triples,
    export_sarif_security_findings,
    inspect_evidence_bundle,
    pack_evidence_bundle,
    project_retained_view,
)
from re_core.io_guard import Budgets, bounded_read_bytes, configure_utf8_streams, emit_json, guarded, sanitize_path
from re_core.triage import analyze_entropy, extract_strings_and_iocs, scan_yara, triage_target


@click.group(help="Unified passive RE triage gateway: auto-routing, entropy, redacted IOCs, optional YARA & HTML briefs.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("triage")
@click.argument("target", type=click.Path(exists=True, path_type=Path))
@click.option("--html", "html_out", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Optional path for self-contained dark-mode HTML brief.")
@click.option("--rules", "rules_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Optional YARA rule file.")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="complete", show_default=True, help="Output detail level; auto summarizes over budget.")
@click.option("--budget-bytes", type=int, default=DEFAULT_AGENT_RESULT_BUDGET_BYTES, show_default=True, help="Agent result delivery budget in bytes.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_triage(
    target: Path,
    html_out: Path | None,
    rules_path: Path | None,
    detail: str,
    budget_bytes: int,
    output: Path | None,
) -> None:
    """Auto-detect file or directory kind, run specialist parser + heuristics, and emit canonical envelope."""
    payload: dict[str, Any] = triage_target(target, render_html=html_out, rules_path=rules_path, budgets=Budgets())
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    delivered = deliver_budgeted_envelope(
        payload,
        detail=detail,
        max_result_bytes=budget_bytes,
        saved_evidence_path=sanitize_path(output) if output is not None else None,
    )
    emit_json(delivered, None)


@cli.command("entropy")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--window-size", type=int, default=256, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_entropy(target: Path, window_size: int, output: Path | None) -> None:
    """Analyze byte entropy, packing markers, and polyglot offsets."""
    payload = analyze_entropy(target, window_size=window_size)
    emit_json(payload, output)


@cli.command("strings")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--min-len", type=int, default=4, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_strings(target: Path, min_len: int, output: Path | None) -> None:
    """Extract ASCII/UTF-16LE strings and redacted network/secret IOCs."""
    payload = extract_strings_and_iocs(target, min_len=min_len)
    emit_json(payload, output)


@cli.command("yara")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--rules", "rules_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_yara(target: Path, rules_path: Path | None, output: Path | None) -> None:
    """Run optional YARA rules or report honest unavailable facet if yara-python is absent."""
    payload = scan_yara(target, rules_path=rules_path)
    emit_json(payload, output)


@cli.command("sarif-export")
@click.argument("evidence_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_sarif_export(evidence_json: Path, output: Path | None) -> None:
    """Project security/exposure/pickle/capability/fuse facets into SARIF 2.1.0 JSON."""
    env = json.loads(bounded_read_bytes(evidence_json, Budgets().max_bytes, operation="sarif_read").decode("utf-8"))
    emit_json(export_sarif_security_findings(env), output)


@cli.command("kg-export")
@click.argument("evidence_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_kg_export(evidence_json: Path, output: Path | None) -> None:
    """Emit Knowledge Graph triples linking artifact, capabilities, IOCs, imports & SBOMs."""
    env = json.loads(bounded_read_bytes(evidence_json, Budgets().max_bytes, operation="kg_read").decode("utf-8"))
    emit_json(export_knowledge_graph_triples(env), output)


@cli.command("view")
@click.argument("evidence_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--collection", required=True, help="Collection / facet name to page deterministically.")
@click.option("--offset", type=int, default=0, show_default=True)
@click.option("--limit", type=int, default=64, show_default=True)
@click.option("--fields", default="", help="Comma-separated field projection list.")
@click.option("--max-response-bytes", type=int, default=None, help="Optional response byte ceiling for auto-shrinking pages.")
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
    """Page & project collections from a retained evidence envelope offline."""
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


@cli.command("bundle-pack")
@click.argument("evidence_files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--note", default=None, help="Optional note attached to bundle_metadata.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_bundle_pack(evidence_files: tuple[Path, ...], note: str | None, output: Path | None) -> None:
    """Pack multiple verified canonical envelopes into a tamper-evident evidence_format=2 bundle."""
    b = Budgets()
    envelopes = [
        json.loads(bounded_read_bytes(p, b.max_bytes, operation="bundle_pack_read").decode("utf-8"))
        for p in evidence_files
    ]
    meta = {"note": note} if note else None
    emit_json(pack_evidence_bundle(envelopes, bundle_metadata=meta), output)


@cli.command("bundle-inspect")
@click.argument("bundle_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--filter-kind", default=None, help="Filter bundle entries by detected_kind.")
@click.option("--filter-sha256", default=None, help="Filter bundle entries by artifact SHA-256 (exact or prefix).")
@click.option("--evidence-id", "evidence_id_filter", default=None, help="Select a specific entry by evidence_id.")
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
    """Verify integrity and inspect/filter a packed evidence_format=2 bundle."""
    bundle = json.loads(bounded_read_bytes(bundle_json, Budgets().max_bytes, operation="bundle_inspect_read").decode("utf-8"))
    inspected = inspect_evidence_bundle(
        bundle,
        kind=filter_kind,
        sha256=filter_sha256,
        evidence_id_filter=evidence_id_filter,
    )
    emit_json(deliver_budgeted_bundle(inspected, detail=detail, max_result_bytes=budget_bytes), output)


if __name__ == "__main__":
    cli()
