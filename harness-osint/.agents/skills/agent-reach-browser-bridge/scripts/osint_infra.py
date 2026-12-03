# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for passive infrastructure OSINT (RDAP, DoH DNS, Certificate Transparency, Web surface)."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from osint_core.infra_recon import inspect_ct_logs, inspect_dns, inspect_rdap, inspect_web_surface
from osint_core.io_guard import Budgets, configure_utf8_streams, emit_json, guarded


@click.group(help="Passive & opt-in live infrastructure OSINT (RDAP, DoH DNS, crt.sh CT logs, web surface).")
def cli() -> None:
    configure_utf8_streams()


@cli.command("rdap")
@click.argument("target")
@click.option("--live", is_flag=True, help="Query public rdap.org HTTPS API instead of reading a local capture.")
@click.option("--no-redact-pii", is_flag=True, help="Preserve raw email/tel vCard fields instead of redacting PII.")
@click.option("--timeout", type=float, default=15.0, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_rdap(target: str, live: bool, no_redact_pii: bool, timeout: float, output: Path | None) -> None:
    """Inspect RDAP domain/IP registration metadata from a capture file or rdap.org."""
    b = Budgets(timeout_seconds=timeout)
    emit_json(inspect_rdap(target, live=live, redact_pii=not no_redact_pii, budgets=b), output)


@cli.command("dns")
@click.argument("target")
@click.option("--live", is_flag=True, help="Query public DoH HTTPS resolver instead of reading local JSON.")
@click.option("--provider", type=click.Choice(["cloudflare", "google"]), default="cloudflare", show_default=True)
@click.option("--record-type", "record_types", multiple=True, default=("A", "AAAA", "MX", "TXT", "NS"), show_default=True)
@click.option("--timeout", type=float, default=15.0, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_dns(target: str, live: bool, provider: str, record_types: tuple[str, ...], timeout: float, output: Path | None) -> None:
    """Inspect DNS-over-HTTPS JSON answers and evaluate SPF/DMARC posture."""
    b = Budgets(timeout_seconds=timeout)
    emit_json(inspect_dns(target, record_types=record_types, live=live, provider=provider, budgets=b), output)


@cli.command("ct-logs")
@click.argument("target")
@click.option("--live", is_flag=True, help="Query public crt.sh HTTPS JSON endpoint.")
@click.option("--timeout", type=float, default=15.0, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_ct_logs(target: str, live: bool, timeout: float, output: Path | None) -> None:
    """Inspect crt.sh Certificate Transparency logs for subdomains and issuers."""
    b = Budgets(timeout_seconds=timeout)
    emit_json(inspect_ct_logs(target, live=live, budgets=b), output)


@cli.command("web-surface")
@click.argument("target")
@click.option("--live", is_flag=True, help="Fetch target HTTP/HTTPS URL instead of reading a local capture.")
@click.option("--timeout", type=float, default=15.0, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_web_surface(target: str, live: bool, timeout: float, output: Path | None) -> None:
    """Inspect HTTP headers, robots.txt, security.txt, meta tags, and inferred tech fingerprints."""
    b = Budgets(timeout_seconds=timeout)
    emit_json(inspect_web_surface(target, live=live, budgets=b), output)


if __name__ == "__main__":
    cli()
