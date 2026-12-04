# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for historical web archives, GDELT/RSS feeds, media EXIF/XMP/PDF metadata, and indicator extraction."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from osint_core.archive_media import inspect_media_or_doc_metadata, inspect_news_feed, inspect_wayback_cdx
from osint_core.entity_pivots import extract_osint_indicators
from osint_core.io_guard import Budgets, configure_utf8_streams, emit_json, guarded


@click.group(help="Passive web archives, GDELT/RSS/Atom feeds, offline EXIF/PNG/PDF metadata & indicator extraction.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("wayback")
@click.argument("target")
@click.option("--live", is_flag=True, help="Query Wayback Machine CDX API instead of reading a local capture.")
@click.option("--limit", type=int, default=200, show_default=True)
@click.option("--cache-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--cache-ttl", type=int, default=3600, show_default=True)
@click.option("--timeout", type=float, default=15.0, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_wayback(target: str, live: bool, limit: int, cache_dir: Path | None, cache_ttl: int, timeout: float, output: Path | None) -> None:
    """Inspect Wayback CDX JSON/TSV timeline snapshots."""
    b = Budgets(timeout_seconds=timeout, cache_dir=str(cache_dir) if cache_dir else None, cache_ttl_seconds=cache_ttl)
    emit_json(inspect_wayback_cdx(target, live=live, limit=limit, budgets=b), output)


@cli.command("news-feed")
@click.argument("target")
@click.option("--live", is_flag=True, help="Query GDELT DOC 2.0 or RSS/Atom URL instead of reading a local capture.")
@click.option("--cache-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--cache-ttl", type=int, default=3600, show_default=True)
@click.option("--timeout", type=float, default=15.0, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_news_feed(target: str, live: bool, cache_dir: Path | None, cache_ttl: int, timeout: float, output: Path | None) -> None:
    """Inspect GDELT DOC 2.0 JSON or XXE-safe RSS/Atom news feeds."""
    b = Budgets(timeout_seconds=timeout, cache_dir=str(cache_dir) if cache_dir else None, cache_ttl_seconds=cache_ttl)
    emit_json(inspect_news_feed(target, live=live, budgets=b), output)


@cli.command("metadata")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_metadata(target: Path, output: Path | None) -> None:
    """Passively inspect JPEG EXIF/GPS/XMP, PNG text chunks, or PDF document metadata."""
    emit_json(inspect_media_or_doc_metadata(target, budgets=Budgets()), output)


@cli.command("indicators")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_indicators(target: Path, output: Path | None) -> None:
    """Extract redacted domains, emails, social handles, IPv4, onion hosts & crypto addresses."""
    emit_json(extract_osint_indicators(target, budgets=Budgets()), output)


if __name__ == "__main__":
    cli()
