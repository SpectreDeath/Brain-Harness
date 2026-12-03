# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
#   "structlog>=24.0.0",
# ]
# ///
"""Reconstruction Obligation Ledger (ROL) Core Domain Engine & Standalone CLI.

Synthesizes reverse-engineering evidence canonicalization, 8-state FSM transitions,
cryptographic closure proof computation, referential integrity checks, ROL v2
proof-applicability governance, and HTML visual briefs.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any

# Ensure harness _tools/re_core, workspace root, and src directory are on sys.path (Rule 50)
_workspace_root = Path(__file__).resolve().parents[4]
for _candidate in (_workspace_root / "_tools", _workspace_root / "src", _workspace_root):
    if _candidate.exists() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

import click

# Import from authoritative micro-kernel service seam (Rule 49 & Rule 57) + local re_core seam
from harness.services.reconstruction_obligation import (
    FacetAvailability,
    StandardReconstructionObligationService,
    VALID_CASE_KINDS,
    VALID_DISPOSITIONS,
    VALID_LAYERS,
    canonicalize_json,  # noqa: F401
    compute_canonical_hash,  # noqa: F401
)
from re_core import html_brief as hb
from re_core import rol_v2
from re_core.envelope import extract_facet_availability as _core_extract_facets
from re_core.envelope import parse_facet_map as _core_parse_facets
from re_core.io_guard import Budgets, bounded_read_bytes, configure_utf8_streams, guarded, sha256_file

configure_utf8_streams()

DEFAULT_LEDGER_PATH = Path(".harness/reconstruction_ledger.json")
_READ_BUDGET = Budgets()


def _load_v2_meta(ledger_path: Path) -> dict[str, Any]:
    if not ledger_path.is_file():
        return {"obligations": {}, "evidence_authorities": {}}
    try:
        data = json.loads(ledger_path.read_text(encoding="utf-8"))
        meta = data.get("v2_meta")
        if isinstance(meta, dict):
            meta.setdefault("obligations", {})
            meta.setdefault("evidence_authorities", {})
            return meta
    except Exception:
        pass
    return {"obligations": {}, "evidence_authorities": {}}


def load_service_from_ledger(ledger_path: Path) -> StandardReconstructionObligationService:
    """Load existing ledger state from disk or initialize fresh service instance."""
    service = StandardReconstructionObligationService()
    if not ledger_path.exists():
        return service

    try:
        data = json.loads(ledger_path.read_text(encoding="utf-8"))
        service.load_from_dict(data)
    except Exception as exc:
        click.echo(f"Warning: Failed to load existing ledger from {ledger_path}: {exc}", err=True)

    return service


def save_service_to_ledger(
    service: StandardReconstructionObligationService,
    ledger_path: Path,
    v2_meta: dict[str, Any] | None = None,
) -> None:
    """Persist ledger state to disk in machine-readable JSON format (preserving v2_meta if populated)."""
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    payload = service.export_certificate()
    meta = v2_meta if v2_meta is not None else _load_v2_meta(ledger_path)
    if meta.get("obligations") or meta.get("evidence_authorities"):
        payload["v2_meta"] = meta
    ledger_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _to_service_facets(parsed: dict[str, Any]) -> dict[str, FacetAvailability]:
    return {k: FacetAvailability(available=v.available, reason=v.reason) for k, v in parsed.items()}


def _extract_facet_availability(
    normalized_data: Any,
    explicit_path: Path | None,
) -> dict[str, FacetAvailability]:
    """Extract explicit FacetAvailability map via re_core.envelope."""
    if explicit_path is not None:
        raw = json.loads(bounded_read_bytes(explicit_path, _READ_BUDGET.max_bytes, operation="rol-facets").decode("utf-8"))
        if not isinstance(raw, dict):
            raise click.ClickException(f"Facet availability file must contain a JSON object: {explicit_path}")
        return _to_service_facets(_core_parse_facets(raw))
    return _to_service_facets(_core_extract_facets(normalized_data))


def _find_dangling_evidence_ids(cert: dict[str, Any]) -> list[dict[str, str]]:
    """Identify any obligation evidence_ids that are absent from the certificate evidence store."""
    known_evidence = set((cert.get("evidence") or {}).keys())
    dangling: list[dict[str, str]] = []
    for ob in cert.get("obligations") or []:
        for eid in ob.get("evidence_ids") or []:
            if eid not in known_evidence:
                dangling.append({"obligation_id": str(ob.get("id", "")), "evidence_id": str(eid)})
    return dangling


def _render_visual_brief(cert: dict[str, Any], ledger_path: Path) -> str:
    """Render an XSS-safe self-contained HTML visual brief for the obligation ledger."""
    proof = cert.get("proof") or {}
    obligations = cert.get("obligations") or []
    evidence = cert.get("evidence") or {}

    disp_counts: dict[str, int] = {d: 0 for d in sorted(VALID_DISPOSITIONS)}
    layer_counts: dict[str, int] = {layer: 0 for layer in sorted(VALID_LAYERS)}
    for ob in obligations:
        disp = str(ob.get("disposition", "unknown"))
        layer = str(ob.get("layer", "other"))
        disp_counts[disp] = disp_counts.get(disp, 0) + 1
        layer_counts[layer] = layer_counts.get(layer, 0) + 1

    mermaid_lines = ["flowchart LR"]
    ev_index = {eid: f"EV{idx}" for idx, eid in enumerate(sorted(evidence.keys()))}
    for eid, ev_node in ev_index.items():
        mermaid_lines.append(f'  {ev_node}["{hb.mermaid_label(eid[:18])}..."]')
    for ob_idx, ob in enumerate(obligations):
        ob_id = hb.mermaid_label(ob.get("id", f"ob_{ob_idx}"))
        disp = hb.mermaid_label(ob.get("disposition", "unknown"))
        ob_node = f"OB{ob_idx}"
        mermaid_lines.append(f'  {ob_node}["{ob_id} - {disp}"]')
        for eid in ob.get("evidence_ids") or []:
            src = ev_index.get(eid)
            if src:
                mermaid_lines.append(f"  {src} --> {ob_node}")
        owner = ob.get("owner_path")
        if owner:
            own_node = f"OWN{ob_idx}"
            mermaid_lines.append(f'  {own_node}["{hb.mermaid_label(Path(str(owner)).name)}"]')
            mermaid_lines.append(f"  {ob_node} --> {own_node}")

    ob_rows = [
        [
            ob.get("id", ""),
            ob.get("layer", ""),
            ob.get("disposition", ""),
            ob.get("description", ""),
            ob.get("owner_path") or "-",
        ]
        for ob in obligations
    ]
    status_label = "CLOSED (SEALED)" if proof.get("is_closed") else "OPEN"
    return hb.render_page(
        f"ROL Visual Brief — {ledger_path.name}",
        heading="Reconstruction Obligation Ledger — Visual Brief",
        mermaid=True,
        sections=[
            hb.meta_grid([
                ("Status", status_label),
                ("Closure Digest", f"{str(proof.get('closure_digest', ''))[:24]}..."),
                ("Obligations", f"{int(proof.get('total_obligations', 0))} total / {int(proof.get('verified_count', 0))} verified"),
                ("Evidence Records", len(evidence)),
            ]),
            hb.section("Obligation Disposition Breakdown", hb.bar_chart(disp_counts)),
            hb.section("10-Layer Distribution Matrix", hb.heat_grid(layer_counts)),
            hb.section("Evidence Lineage Graph", hb.mermaid_block("\n".join(mermaid_lines))),
            hb.section(
                "Obligation Ledger",
                hb.table(["ID", "Layer", "Disposition", "Description", "Owner"], ob_rows, code_columns=frozenset({0, 4})),
            ),
        ],
    )


# -----------------------------------------------------------------------------
# Standalone Headless Click CLI Seam (Rule 10)
# -----------------------------------------------------------------------------

@click.group()
def cli() -> None:
    """Reconstruction Obligation Ledger Engine — Evidence & Verification CLI."""


@cli.command("ingest")
@click.argument("evidence_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--ledger", type=click.Path(dir_okay=False, path_type=Path), default=DEFAULT_LEDGER_PATH, help="Path to ledger state file")
@click.option("--provider", default="generic", help="Provider ID")
@click.option("--format", "subject_format", default="json", help="Subject format")
@click.option("--facet-availability", "facet_file", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Explicit facet availability JSON file")
@click.option("--timestamp", default=None, help="Explicit ISO-8601 UTC timestamp")
@click.option("--authority", type=click.Choice(sorted(rol_v2.VALID_AUTHORITIES)), default=None, help="Explicit observation authority tier")
@guarded
def ingest_cmd(
    evidence_file: Path,
    ledger: Path,
    provider: str,
    subject_format: str,
    facet_file: Path | None,
    timestamp: str | None,
    authority: str | None,
) -> None:
    """Ingest observation, calculate deterministic SHA-256 digest, and store CanonicalEvidence record."""
    service = load_service_from_ledger(ledger)
    v2_meta = _load_v2_meta(ledger)
    raw_content = bounded_read_bytes(evidence_file, _READ_BUDGET.max_bytes, operation="rol-ingest").decode("utf-8", errors="replace")
    try:
        normalized_data = json.loads(raw_content)
    except Exception:
        normalized_data = {"raw_text": raw_content}

    facets = _extract_facet_availability(normalized_data, facet_file)
    iso_ts = timestamp or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    record = service.ingest_evidence(
        provider_id=provider,
        subject_format=subject_format,
        normalized_result=normalized_data,
        raw_result=raw_content[:2000] if len(raw_content) > 2000 else raw_content,
        facet_availability=facets,
        timestamp=iso_ts,
    )
    if authority is not None:
        v2_meta["evidence_authorities"][record.evidence_id] = authority
    save_service_to_ledger(service, ledger, v2_meta=v2_meta)
    click.echo(record.evidence_id)


@cli.group("obligation")
def obligation_group() -> None:
    """Manage behavioral obligations."""


@obligation_group.command("add")
@click.argument("description")
@click.option("--id", "obligation_id", default=None, help="Explicit obligation ID")
@click.option("--layer", type=click.Choice(sorted(VALID_LAYERS)), default="application", help="Architecture layer")
@click.option("--kind", type=click.Choice(sorted(VALID_CASE_KINDS)), default="positive", help="Case kind")
@click.option("--version", "obligation_version", type=int, default=1, help="Obligation revision number")
@click.option("--authority", "required_authority", type=click.Choice(sorted(rol_v2.VALID_AUTHORITIES)), default=None, help="Required verifier authority tier")
@click.option("--depends-on", "dependency_ids", multiple=True, help="Dependency obligation ID(s)")
@click.option("--residual-unknown", "residual_unknowns", multiple=True, help="Unresolved unknown ID(s)")
@click.option("--ledger", type=click.Path(dir_okay=False, path_type=Path), default=DEFAULT_LEDGER_PATH, help="Path to ledger state file")
@guarded
def obligation_add_cmd(
    description: str,
    obligation_id: str | None,
    layer: str,
    kind: str,
    obligation_version: int,
    required_authority: str | None,
    dependency_ids: tuple[str, ...],
    residual_unknowns: tuple[str, ...],
    ledger: Path,
) -> None:
    """Register a new behavioral obligation with unowned disposition."""
    service = load_service_from_ledger(ledger)
    v2_meta = _load_v2_meta(ledger)
    existing_ids = {o["id"] for o in service.export_certificate().get("obligations", [])}
    if obligation_id is None:
        counter = 1
        while f"ob_{layer}_{counter:04d}" in existing_ids:
            counter += 1
        oid = f"ob_{layer}_{counter:04d}"
    else:
        oid = obligation_id

    try:
        item = service.add_obligation(
            obligation_id=oid,
            layer=layer,
            case_kind=kind,
            description=description,
            disposition="unowned",
        )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc

    if obligation_version != 1 or required_authority or dependency_ids or residual_unknowns:
        v2_meta["obligations"][item.obligation_id] = {
            "obligation_version": obligation_version,
            "required_verifier_authority": required_authority,
            "dependency_obligation_ids": list(dependency_ids),
            "residual_unknown_ids": list(residual_unknowns),
        }

    save_service_to_ledger(service, ledger, v2_meta=v2_meta)
    click.echo(f"Registered obligation '{item.obligation_id}' [layer: {item.layer}, disposition: {item.disposition}]")


@obligation_group.command("transition")
@click.argument("obligation_id")
@click.option("--to", "target_disposition", type=click.Choice(sorted(VALID_DISPOSITIONS)), required=True, help="Target disposition")
@click.option("--evidence", "evidence_ids", multiple=True, help="Evidence ID(s) to attach")
@click.option("--owner-path", default=None, help="Owner path")
@click.option("--owner-sha256", default=None, help="Owner SHA-256 (auto-computed when owner-path exists on disk)")
@click.option("--version", "obligation_version", type=int, default=None, help="Bump or assert obligation revision")
@click.option("--clear-unknowns", is_flag=True, help="Clear residual_unknown_ids on this obligation")
@click.option("--ledger", type=click.Path(dir_okay=False, path_type=Path), default=DEFAULT_LEDGER_PATH, help="Path to ledger state file")
@guarded
def obligation_transition_cmd(
    obligation_id: str,
    target_disposition: str,
    evidence_ids: tuple[str, ...],
    owner_path: str | None,
    owner_sha256: str | None,
    obligation_version: int | None,
    clear_unknowns: bool,
    ledger: Path,
) -> None:
    """Transition an obligation along the valid 8-state FSM with ROL v2 admission checks."""
    service = load_service_from_ledger(ledger)
    v2_meta = _load_v2_meta(ledger)

    computed_sha = owner_sha256
    if owner_path and not computed_sha:
        owner_candidate = Path(owner_path)
        if owner_candidate.is_file():
            computed_sha = sha256_file(owner_candidate, _READ_BUDGET.max_bytes, operation="rol-hash-owner")

    ob_meta = dict((v2_meta.get("obligations") or {}).get(obligation_id) or {})
    cur_ver = obligation_version if obligation_version is not None else int(ob_meta.get("obligation_version", 1))
    rol_v2.check_admission_binding(v2_meta, obligation_id, owner_path, computed_sha, cur_ver)

    try:
        item = service.transition_disposition(
            obligation_id=obligation_id,
            new_disposition=target_disposition,
            evidence_ids=list(evidence_ids) if evidence_ids else None,
            owner_path=owner_path,
            owner_sha256=computed_sha,
        )
    except (KeyError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc

    if obligation_version is not None:
        ob_meta["obligation_version"] = obligation_version
    if clear_unknowns:
        ob_meta["residual_unknown_ids"] = []
    if item.owner_path and item.owner_sha256:
        ob_meta["proof_binding"] = {
            "bound_obligation_version": cur_ver,
            "bound_owner_path": item.owner_path,
            "bound_owner_sha256": item.owner_sha256,
        }
    if ob_meta:
        v2_meta.setdefault("obligations", {})[obligation_id] = ob_meta

    save_service_to_ledger(service, ledger, v2_meta=v2_meta)
    click.echo(f"Transitioned '{item.obligation_id}' to '{item.disposition}'")


@cli.command("status")
@click.argument("ledger_file", type=click.Path(dir_okay=False, path_type=Path), default=DEFAULT_LEDGER_PATH, required=False)
@click.option("--json-output", is_flag=True, help="Output status summary as JSON")
@guarded
def status_cmd(ledger_file: Path, json_output: bool) -> None:
    """Summarize obligation dispositions, layers, and evidence counts."""
    service = load_service_from_ledger(ledger_file)
    cert = service.export_certificate()
    proof = cert.get("proof", {})
    obligations = cert.get("obligations", [])
    by_disp: dict[str, int] = {}
    by_layer: dict[str, int] = {}
    for ob in obligations:
        d = str(ob.get("disposition", "unknown"))
        layer = str(ob.get("layer", "other"))
        by_disp[d] = by_disp.get(d, 0) + 1
        by_layer[layer] = by_layer.get(layer, 0) + 1

    summary = {
        "ledger_file": str(ledger_file),
        "is_closed": bool(proof.get("is_closed", False)),
        "closure_digest": proof.get("closure_digest"),
        "total_obligations": len(obligations),
        "evidence_count": len(cert.get("evidence", {})),
        "by_disposition": by_disp,
        "by_layer": by_layer,
    }
    if json_output:
        click.echo(json.dumps(summary, indent=2))
        return

    click.echo(f"Ledger: {ledger_file} | Closed: {summary['is_closed']} | Digest: {summary['closure_digest']}")
    click.echo(f"Obligations: {summary['total_obligations']} | Evidence: {summary['evidence_count']}")
    click.echo(f"Dispositions: {json.dumps(by_disp)} | Layers: {json.dumps(by_layer)}")


@cli.command("verify")
@click.argument("ledger_file", type=click.Path(dir_okay=False, path_type=Path), default=DEFAULT_LEDGER_PATH, required=False)
@click.option("--strict", is_flag=True, help="Exit non-zero if ledger is not fully closed, has dangling evidence, or fails v2 governance")
@click.option("--check-owners", is_flag=True, help="Hash live owner_path files on disk and fail on owner_sha256 drift")
@click.option("--root", type=click.Path(file_okay=False, path_type=Path), default=Path("."), help="Workspace root for relative owner_path resolution")
@click.option("--json-output", is_flag=True, help="Output results in JSON format")
@guarded
def verify_cmd(ledger_file: Path, strict: bool, check_owners: bool, root: Path, json_output: bool) -> None:
    """Compute ReconstructionProof closure digest, referential integrity, and ROL v2 applicability."""
    service = load_service_from_ledger(ledger_file)
    cert = service.export_certificate()
    v2_meta = _load_v2_meta(ledger_file)
    if v2_meta.get("obligations") or v2_meta.get("evidence_authorities"):
        cert["v2_meta"] = v2_meta

    dangling = _find_dangling_evidence_ids(cert)
    v2_report = rol_v2.evaluate_v2_governance(cert, root=root, check_owners=check_owners)

    try:
        proof = service.verify_ledger(strict=strict)
    except ValueError as exc:
        if json_output:
            click.echo(json.dumps({"error": str(exc), "is_closed": False, "dangling_evidence_ids": dangling, **v2_report}, indent=2))
        else:
            click.echo(f"Verification FAILED: {exc}", err=True)
        sys.exit(1)

    is_closed = proof.is_closed and not dangling and v2_report["v2_closed"]

    if strict and not is_closed:
        reasons = []
        if dangling:
            reasons.append(f"dangling evidence IDs {dangling}")
        if v2_report["owner_drifts"]:
            reasons.append(f"owner drifts {v2_report['owner_drifts']}")
        if v2_report["blocked_dependencies"]:
            reasons.append(f"blocked dependencies {v2_report['blocked_dependencies']}")
        if v2_report["residual_unknowns"]:
            reasons.append(f"residual unknowns {v2_report['residual_unknowns']}")
        if v2_report["authority_violations"]:
            reasons.append(f"authority violations {v2_report['authority_violations']}")
        msg = "; ".join(reasons)
        if json_output:
            click.echo(json.dumps({"error": msg, "is_closed": False, "dangling_evidence_ids": dangling, **v2_report}, indent=2))
        else:
            click.echo(f"Verification FAILED: {msg}", err=True)
        sys.exit(1)

    if json_output:
        click.echo(
            json.dumps(
                {
                    "closure_digest": proof.closure_digest,
                    "is_closed": is_closed,
                    "total_obligations": proof.total_obligations,
                    "verified_count": proof.verified_count,
                    "unowned_count": proof.unowned_count,
                    "contradicted_count": proof.contradicted_count,
                    "dangling_evidence_ids": dangling,
                    **v2_report,
                },
                indent=2,
            )
        )
        return

    click.echo("=" * 68)
    click.echo(" Reconstruction Obligation Ledger — Cryptographic Closure Audit")
    click.echo("=" * 68)
    click.echo(f" Ledger Source      : {ledger_file}")
    click.echo(f" Closure Digest     : {proof.closure_digest}")
    click.echo(f" Status             : {'CLOSED (SEALED)' if is_closed else 'OPEN (IN PROGRESS)'}")
    click.echo(f" Total Obligations  : {proof.total_obligations}")
    click.echo(f" Verified Surfaces  : {proof.verified_count}")
    click.echo(f" Unowned Surfaces   : {proof.unowned_count}")
    click.echo(f" Contradicted       : {proof.contradicted_count}")
    click.echo(f" Dangling Evidence  : {len(dangling)}")
    click.echo(f" V2 Governance OK   : {v2_report['v2_closed']}")
    click.echo("-" * 68)


@cli.command("export")
@click.argument("ledger_file", type=click.Path(dir_okay=False, path_type=Path), default=DEFAULT_LEDGER_PATH, required=False)
@guarded
def export_cmd(ledger_file: Path) -> None:
    """Emit machine-parseable JSON reconstruction certificate."""
    service = load_service_from_ledger(ledger_file)
    cert = service.export_certificate()
    v2_meta = _load_v2_meta(ledger_file)
    if v2_meta.get("obligations") or v2_meta.get("evidence_authorities"):
        cert["v2_meta"] = v2_meta
    click.echo(json.dumps(cert, indent=2, ensure_ascii=False))


@cli.command("brief")
@click.argument("ledger_file", type=click.Path(dir_okay=False, path_type=Path), default=DEFAULT_LEDGER_PATH, required=False)
@click.option("--output", type=click.Path(dir_okay=False, path_type=Path), required=True, help="Output HTML path")
@guarded
def brief_cmd(ledger_file: Path, output: Path) -> None:
    """Generate a self-contained HTML Visual Brief for the obligation ledger."""
    service = load_service_from_ledger(ledger_file)
    cert = service.export_certificate()
    html_body = _render_visual_brief(cert, ledger_file)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html_body, encoding="utf-8")
    click.echo(str(output))


if __name__ == "__main__":
    cli()
