# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
#   "pyyaml>=6.0",
# ]
# ///
"""Stand-alone Click CLI runner for REA reverse-engineering toolkit operations."""

from __future__ import annotations

import json
from pathlib import Path
import sys

# SysPath Precedence Invariant (Rule 50) + harness-local re_core seam
_workspace_root = Path(__file__).resolve().parents[4]
for _candidate in (_workspace_root / "_tools", _workspace_root / "src", _workspace_root):
    if _candidate.exists() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

import click
import harness

# Locate Prime root so fallback plugin modules (plugins.security_and_forensics.*) resolve cleanly
_prime_root = Path(harness.__file__).resolve().parents[2]
if (_prime_root / "plugins").is_dir() and str(_prime_root) not in sys.path:
    sys.path.insert(0, str(_prime_root))

from harness.services.differential_facet import StandardDifferentialFacetService
from harness.services.rea_toolkit import (
    ARTIFACT_KIND_TOOLS,
    ReaDissectionBudgets,
    StandardReaToolkitService,
)
from re_core.io_guard import configure_utf8_streams, emit_json, guarded, sanitize_path

configure_utf8_streams()

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.default.yaml"


def _load_default_budgets(config_path: Path = DEFAULT_CONFIG_PATH) -> ReaDissectionBudgets:
    """Load operational dissection budgets from sibling config.default.yaml with safe defaults."""
    if not config_path.is_file():
        return ReaDissectionBudgets()
    try:
        import yaml

        loaded = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        cfg = loaded.get("rea_toolkit", {}) if isinstance(loaded, dict) else {}
        return ReaDissectionBudgets(
            max_symbols=int(cfg.get("max_symbols", 50)),
            max_records=int(cfg.get("max_records", 100)),
            max_bytes=int(cfg.get("max_bytes", 10 * 1024 * 1024)),
            timeout_seconds=float(cfg.get("timeout_seconds", 60.0)),
        )
    except Exception:
        return ReaDissectionBudgets()


def _sanitize_artifact_path(path_value: str, base_dir: Path | None = None) -> str:
    """Delegate path sanitization to re_core.io_guard.sanitize_path."""
    return sanitize_path(path_value, base_dir=base_dir)


@click.group()
def cli() -> None:
    """REA Reverse-Engineering Toolkit — Passive Dissection & Signature CLI."""


@cli.command("list")
@guarded
def list_cmd() -> None:
    """List supported REA artifact kinds and associated tools."""
    emit_json(ARTIFACT_KIND_TOOLS)


@cli.command("providers")
@guarded
def providers_cmd() -> None:
    """Probe external reverse-engineering provider availability."""
    service = StandardReaToolkitService()
    provs = service.providers()
    emit_json({k: v.to_dict() for k, v in provs.items()})


@cli.command("detect")
@click.argument("target")
@click.option("--sanitize-paths", is_flag=True, help="Replace machine-local paths with portable relative paths")
@click.option("--output", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Write JSON output to file")
@guarded
def detect_cmd(target: str, sanitize_paths: bool, output: Path | None) -> None:
    """Identify artifact kind and cryptographic identity via magic bytes and headers."""
    service = StandardReaToolkitService()
    try:
        identity = service.detect_artifact(target).to_dict()
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc

    if sanitize_paths and isinstance(identity.get("path"), str):
        identity["path"] = sanitize_path(identity["path"])
    emit_json(identity, output)


@cli.command("inspect")
@click.argument("target")
@click.option("--type", "artifact_type", default=None, help="Explicit artifact kind override")
@click.option("--provider", default="ghidra", help="Preferred dissection provider")
@click.option("--symbol", "symbols", multiple=True, help="Target symbol(s) to focus dissection")
@click.option("--max-symbols", type=int, default=None, help="Override max_symbols budget")
@click.option("--max-records", type=int, default=None, help="Override max_records budget")
@click.option("--sanitize-paths", is_flag=True, help="Replace machine-local paths with portable relative paths")
@click.option("--output", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Write JSON output to file")
@guarded
def inspect_cmd(
    target: str,
    artifact_type: str | None,
    provider: str,
    symbols: tuple[str, ...],
    max_symbols: int | None,
    max_records: int | None,
    sanitize_paths: bool,
    output: Path | None,
) -> None:
    """Passively dissect an artifact and emit a unified DissectionEnvelope."""
    defaults = _load_default_budgets()
    budgets = ReaDissectionBudgets(
        max_symbols=max_symbols if max_symbols is not None else defaults.max_symbols,
        max_records=max_records if max_records is not None else defaults.max_records,
        max_bytes=defaults.max_bytes,
        timeout_seconds=defaults.timeout_seconds,
    )
    service = StandardReaToolkitService()
    try:
        envelope = service.dissect(
            target,
            artifact_type=artifact_type,
            symbols=list(symbols) if symbols else None,
            provider=provider,
            budgets=budgets,
        )
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc

    payload = envelope.to_dict()
    if sanitize_paths and isinstance(payload.get("artifact"), dict):
        raw_path = payload["artifact"].get("path")
        if isinstance(raw_path, str):
            payload["artifact"]["path"] = sanitize_path(raw_path)
    emit_json(payload, output)


@cli.command("signatures")
@click.argument("target")
@click.option("--kind", default=None, help="Filter semantic signatures by kind")
@click.option("--type", "artifact_type", default=None, help="Explicit artifact kind override")
@click.option("--output", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Write JSON output to file")
@guarded
def signatures_cmd(
    target: str,
    kind: str | None,
    artifact_type: str | None,
    output: Path | None,
) -> None:
    """Extract deterministic semantic signatures from an artifact."""
    service = StandardReaToolkitService()
    try:
        sigs = service.signatures(target, kind=kind, artifact_type=artifact_type)
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc
    emit_json([s.to_dict() for s in sigs], output)


@cli.command("diff")
@click.argument("target")
@click.option("--providers", default="ghidra,hopper", help="Comma-separated pair of providers (left,right)")
@click.option("--symbol", "symbols", multiple=True, help="Target symbol(s) for comparison")
@click.option("--format", "out_format", type=click.Choice(["json", "plain", "rich"]), default="json")
@click.option("--output", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Write JSON report to file")
@guarded
def diff_cmd(
    target: str,
    providers: str,
    symbols: tuple[str, ...],
    out_format: str,
    output: Path | None,
) -> None:
    """Run multi-provider differential dissection and emit a DifferentialReport."""
    parts = [p.strip() for p in providers.split(",") if p.strip()]
    if len(parts) != 2:
        raise click.ClickException("--providers must specify exactly two comma-separated provider names (e.g. ghidra,hopper)")
    service = StandardReaToolkitService()
    try:
        report = service.diff(
            target,
            providers=(parts[0], parts[1]),
            symbols=list(symbols) if symbols else None,
        )
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc

    exported = StandardDifferentialFacetService().export_report(report)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(exported, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if out_format == "json":
        click.echo(json.dumps(exported, indent=2, ensure_ascii=False))
    elif out_format == "plain":
        click.echo(f"Report: {report.report_id}")
        click.echo(f"Overall Status: {report.overall_status}")
        click.echo(f"Digest: {report.summary_digest}")
    else:
        click.echo(f"Differential Report: {report.report_id} [{report.overall_status.upper()}]")
        click.echo(f"{'Dimension':<16} | {'Status':<10} | {'Conclusion':<20}")
        click.echo("-" * 52)
        for dim in report.dimensions:
            click.echo(f"{dim.dimension:<16} | {dim.status:<10} | {dim.conclusion_kind:<20}")
            for lim in dim.limitations:
                click.echo(f"  └─ {lim}")


@cli.command("learn")
@click.argument("target")
@click.option("--ledger", "ledger_path", type=click.Path(dir_okay=False, path_type=Path), default=Path(".harness/reconstruction_ledger.json"))
@click.option("--vault-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--dry-run", is_flag=True, help="Compute evidence and KI metadata without writing to vault or ledger")
@click.option("--domain", default="security_and_forensics", help="Knowledge Vault domain")
@click.option("--tag", "tags", multiple=True, help="Additional KI tag(s)")
@guarded
def learn_cmd(
    target: str,
    ledger_path: Path,
    vault_dir: Path | None,
    dry_run: bool,
    domain: str,
    tags: tuple[str, ...],
) -> None:
    """Distill passive dissection signatures into CanonicalEvidence and Knowledge Vault items."""
    service = StandardReaToolkitService()
    try:
        result = service.learn(
            target,
            vault_dir=vault_dir,
            ledger_path=ledger_path,
            dry_run=dry_run,
            domain=domain,
            tags=list(tags) if tags else None,
        )
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc
    emit_json(result)


if __name__ == "__main__":
    cli()
