# /// script
# dependencies = [
#   "click",
#   "structlog",
# ]
# ///
"""Differential Facet Verifier & Availability Semantics Engine.

Standalone execution script providing CLI evaluation for multi-provider dossiers,
REA envelope projection, absence claimability gates, and cryptographic report auditing.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from typing import Any

# Rule 50: Prepend workspace root, src, and the stdlib-only re_core seam to sys.path
_workspace_root = Path(__file__).resolve().parents[4]
for _candidate in (_workspace_root / "_tools", _workspace_root / "src", _workspace_root):
    if _candidate.exists() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

import click

from harness.services.differential_facet import (
    CoverageDeclaration,
    StandardDifferentialFacetService,
)
from re_core.envelope import VALID_STATUSES, canonical_json, normalize_to_dossier, sha256_hex
from re_core.io_guard import Budgets, TargetFailure, bounded_read_bytes, configure_utf8_streams, guarded

configure_utf8_streams()

_SHA256_HEX_RX = re.compile(r"^[0-9a-f]{64}$")
_READ_BUDGET = Budgets()


def _read_json(path_str: str) -> dict[str, Any]:
    raw = bounded_read_bytes(path_str, _READ_BUDGET.max_bytes, operation="facet-read-json")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"not valid UTF-8 JSON: {exc}", operation="facet-read-json", path=path_str, format="json") from exc
    if not isinstance(data, dict):
        raise TargetFailure("selection", "expected a JSON object", operation="facet-read-json", path=path_str, format="json")
    return data


def _normalize_rea_envelope(data: dict[str, Any]) -> dict[str, Any]:
    """Project any dissection envelope (REA or re_core) into a differential dossier."""
    return normalize_to_dossier(data)


def _verify_report_invariants(rep_data: dict[str, Any]) -> list[str]:
    """Validate cryptographic summary digest and all 3-valued facet invariants."""
    errors: list[str] = []
    rep_id = rep_data.get("report_id")
    summary_digest = rep_data.get("summary_digest")
    overall = rep_data.get("overall_status")
    dims = rep_data.get("dimensions")

    if not isinstance(rep_id, str) or not rep_id.startswith("rep:"):
        errors.append(f"Invalid report_id prefix: {rep_id!r}")
    if not isinstance(summary_digest, str) or not _SHA256_HEX_RX.match(summary_digest):
        errors.append(f"Invalid summary_digest format: {summary_digest!r}")
    if isinstance(rep_id, str) and isinstance(summary_digest, str) and rep_id.startswith("rep:"):
        if rep_id.removeprefix("rep:") != summary_digest:
            errors.append("report_id digest suffix does not match summary_digest")

    if overall not in VALID_STATUSES:
        errors.append(f"Invalid overall_status: {overall!r}")

    if not isinstance(dims, list):
        errors.append("dimensions must be a JSON list")
        return errors

    serialized_dimensions: list[dict[str, Any]] = []
    statuses: set[str] = set()
    for idx, dim in enumerate(dims):
        if not isinstance(dim, dict):
            errors.append(f"Dimension #{idx} is not an object")
            continue
        status = dim.get("status")
        if status not in VALID_STATUSES:
            errors.append(f"Dimension {dim.get('dimension')!r} has invalid status {status!r}")
        else:
            statuses.add(status)

        if status == "unknown":
            for field_name in ("left_digest", "right_digest", "left_count", "right_count"):
                if dim.get(field_name) is not None:
                    errors.append(
                        f"Unknown dimension {dim.get('dimension')!r} must have {field_name}=null, got {dim.get(field_name)!r}"
                    )
            if dim.get("conclusion_kind") != "unresolved":
                errors.append(
                    f"Unknown dimension {dim.get('dimension')!r} must have conclusion_kind='unresolved', got {dim.get('conclusion_kind')!r}"
                )

        serialized_dimensions.append(
            {
                "dimension": dim.get("dimension"),
                "status": status,
                "conclusion_kind": dim.get("conclusion_kind"),
                "left_digest": dim.get("left_digest"),
                "right_digest": dim.get("right_digest"),
                "left_count": dim.get("left_count"),
                "right_count": dim.get("right_count"),
                "limitations": list(dim.get("limitations") or []),
            }
        )

    expected_overall = "unknown" if "unknown" in statuses else ("changed" if "changed" in statuses else "unchanged")
    if overall in VALID_STATUSES and overall != expected_overall:
        errors.append(f"overall_status={overall!r} violates strictest-status rollup (expected {expected_overall!r})")

    recomputed_digest = sha256_hex(canonical_json(serialized_dimensions))
    if summary_digest != recomputed_digest:
        errors.append(
            f"Tampered or stale summary_digest: expected {recomputed_digest}, got {summary_digest!r}"
        )

    return errors


@click.group()
def cli() -> None:
    """Differential Facet Verifier & Availability Semantics Engine."""


@cli.command("compare")
@click.argument("left", type=click.Path(exists=True))
@click.argument("right", type=click.Path(exists=True))
@click.option(
    "--providers-differ/--same-provider",
    "--provider-differ/--same-provider",
    "providers_differ",
    default=None,
    help="Force cross-provider syntax decoupling",
)
@click.option("--format", "out_format", type=click.Choice(["rich", "plain", "json"]), default="rich")
@click.option("--output", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Write JSON report to file")
@guarded
def compare_cmd(
    left: str,
    right: str,
    providers_differ: bool | None,
    out_format: str,
    output: Path | None,
) -> None:
    """Compare two observation dossiers or REA dissection envelopes."""
    left_data = _normalize_rea_envelope(_read_json(left))
    right_data = _normalize_rea_envelope(_read_json(right))

    service = StandardDifferentialFacetService()
    kwargs: dict[str, Any] = {}
    if providers_differ is not None:
        kwargs["providers_differ"] = providers_differ

    report = service.compare_observations(left_data, right_data, **kwargs)
    exported = service.export_report(report)

    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(exported, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if out_format == "json":
        click.echo(json.dumps(exported, indent=2, ensure_ascii=False))
        return

    if out_format == "plain":
        click.echo(f"Report: {report.report_id}")
        click.echo(f"Overall Status: {report.overall_status}")
        click.echo(f"Digest: {report.summary_digest}")
        return

    # Rich table
    click.echo(f"Differential Report: {report.report_id} [{report.overall_status.upper()}]")
    click.echo(f"{'Dimension':<16} | {'Status':<10} | {'Conclusion':<20}")
    click.echo("-" * 52)
    for dim in report.dimensions:
        click.echo(f"{dim.dimension:<16} | {dim.status:<10} | {dim.conclusion_kind:<20}")
        for lim in dim.limitations:
            click.echo(f"  └─ {lim}")


@cli.command("claim-absence")
@click.argument("coverage_path", type=click.Path(exists=True))
@click.option("--strict", is_flag=True, help="Exit with code 1 when absence is not claimable")
@guarded
def claim_absence_cmd(coverage_path: str, strict: bool) -> None:
    """Evaluate whether an absence claim is valid under declared coverage."""
    cov_data = _read_json(coverage_path)
    try:
        cov = CoverageDeclaration(
            scope=cov_data.get("scope", "dossier"),
            status=cov_data.get("status", "unknown"),
            truncated=bool(cov_data.get("truncated", False)),
            omitted_count=int(cov_data.get("omitted_count", 0)),
        )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc

    service = StandardDifferentialFacetService()
    claimable = service.validate_absence_claim(cov)
    click.echo(json.dumps({"absence_claimable": claimable, "status": cov.status, "truncated": cov.truncated}, indent=2))
    if strict and not claimable:
        sys.exit(1)


@cli.command("verify")
@click.argument("report_path", type=click.Path(exists=True))
@click.option("--strict", is_flag=True, help="Exit with code 1 if overall status is unknown")
@click.option("--json-output", is_flag=True, help="Output verification result as JSON")
@guarded
def verify_cmd(report_path: str, strict: bool, json_output: bool) -> None:
    """Verify cryptographic digest and 3-valued invariants of a differential report."""
    rep_data = _read_json(report_path)
    errors = _verify_report_invariants(rep_data)
    rep_id = str(rep_data.get("report_id", ""))
    overall = str(rep_data.get("overall_status", "unknown"))

    if errors:
        if json_output:
            click.echo(json.dumps({"valid": False, "report_id": rep_id, "errors": errors}, indent=2))
            sys.exit(1)
        raise click.ClickException("; ".join(errors))

    if json_output:
        click.echo(json.dumps({"valid": True, "report_id": rep_id, "overall_status": overall}, indent=2))
    else:
        click.echo(f"Verified report {rep_id}: status={overall}")

    if strict and overall == "unknown":
        sys.exit(1)


@cli.command("export")
@click.argument("report_path", type=click.Path(exists=True))
@guarded
def export_cmd(report_path: str) -> None:
    """Export machine-readable JSON certificate."""
    rep_data = _read_json(report_path)
    click.echo(json.dumps(rep_data, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    cli()
