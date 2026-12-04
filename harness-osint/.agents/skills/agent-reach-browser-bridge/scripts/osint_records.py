# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for public-power records (USAspending, IRS 990, CourtListener, FEC/LDA) & tabular corpora."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from osint_core.io_guard import Budgets, configure_utf8_streams, emit_json, guarded
from osint_core.public_power import (
    inspect_court_docket,
    inspect_lobbying_fec,
    inspect_nonprofit990,
    inspect_usaspending,
)
from osint_core.tabular_scout import inspect_tabular_corpus


@click.group(help="Public-power records (USAspending, IRS 990, CourtListener, FEC/LDA) & streaming CSV/TSV/JSONL ingest.")
def cli() -> None:
    configure_utf8_streams()


def _budgets(timeout: float, cache_dir: Path | None, cache_ttl: int) -> Budgets:
    return Budgets(timeout_seconds=timeout, cache_dir=str(cache_dir) if cache_dir else None, cache_ttl_seconds=cache_ttl)


@cli.command("usaspending")
@click.argument("target")
@click.option("--live", is_flag=True)
@click.option("--cache-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--cache-ttl", type=int, default=3600, show_default=True)
@click.option("--timeout", type=float, default=15.0, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_usaspending(target: str, live: bool, cache_dir: Path | None, cache_ttl: int, timeout: float, output: Path | None) -> None:
    """Inspect USAspending federal awards/grants JSON."""
    emit_json(inspect_usaspending(target, live=live, budgets=_budgets(timeout, cache_dir, cache_ttl)), output)


@cli.command("nonprofit990")
@click.argument("target")
@click.option("--live", is_flag=True)
@click.option("--cache-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--cache-ttl", type=int, default=3600, show_default=True)
@click.option("--timeout", type=float, default=15.0, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_nonprofit990(target: str, live: bool, cache_dir: Path | None, cache_ttl: int, timeout: float, output: Path | None) -> None:
    """Inspect ProPublica Nonprofit Explorer IRS Form 990 JSON."""
    emit_json(inspect_nonprofit990(target, live=live, budgets=_budgets(timeout, cache_dir, cache_ttl)), output)


@cli.command("court-docket")
@click.argument("target")
@click.option("--live", is_flag=True)
@click.option("--cache-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--cache-ttl", type=int, default=3600, show_default=True)
@click.option("--timeout", type=float, default=15.0, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_court_docket(target: str, live: bool, cache_dir: Path | None, cache_ttl: int, timeout: float, output: Path | None) -> None:
    """Inspect CourtListener / RECAP federal docket JSON."""
    emit_json(inspect_court_docket(target, live=live, budgets=_budgets(timeout, cache_dir, cache_ttl)), output)


@cli.command("lobbying")
@click.argument("target")
@click.option("--live", is_flag=True)
@click.option("--cache-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--cache-ttl", type=int, default=3600, show_default=True)
@click.option("--timeout", type=float, default=15.0, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_lobbying(target: str, live: bool, cache_dir: Path | None, cache_ttl: int, timeout: float, output: Path | None) -> None:
    """Inspect FEC campaign finance or Senate LDA lobbying JSON."""
    emit_json(inspect_lobbying_fec(target, live=live, budgets=_budgets(timeout, cache_dir, cache_ttl)), output)


@cli.command("tabular-ingest")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--delimiter", default=None)
@click.option("--no-redact-pii", is_flag=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_tabular(target: Path, delimiter: str | None, no_redact_pii: bool, output: Path | None) -> None:
    """Stream-profile a CSV, TSV, or JSONL OSINT corpus with entity column detection."""
    emit_json(inspect_tabular_corpus(target, delimiter=delimiter, redact_pii=not no_redact_pii, budgets=Budgets()), output)


if __name__ == "__main__":
    cli()
