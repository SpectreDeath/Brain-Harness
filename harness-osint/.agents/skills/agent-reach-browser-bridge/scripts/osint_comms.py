# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for timed transcripts (.vtt/.srt/YouTube JSON), RFC 5322 email headers & PGP public keys."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from osint_core.comms_forensics import inspect_eml_headers, inspect_pgp_key
from osint_core.io_guard import Budgets, configure_utf8_streams, emit_json, guarded
from osint_core.transcript_intel import inspect_transcript


@click.group(help="Timed transcript extraction (.vtt/.srt/YouTube JSON), RFC 5322 .eml hop tracing & RFC 4880 PGP keys.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("transcript")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--keyword", default=None, help="Optional case-insensitive search term for timestamped citations.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_transcript(target: Path, keyword: str | None, output: Path | None) -> None:
    """Parse YouTube Transcript Fetcher JSON, WebVTT, or SRT captions with timestamp citations."""
    emit_json(inspect_transcript(target, keyword=keyword, budgets=Budgets()), output)


@cli.command("eml-headers")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--no-redact-pii", is_flag=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_eml_headers(target: Path, no_redact_pii: bool, output: Path | None) -> None:
    """Parse RFC 5322 headers only (Received hop chain & SPF/DKIM/DMARC Authentication-Results)."""
    emit_json(inspect_eml_headers(target, redact_pii=not no_redact_pii, budgets=Budgets()), output)


@cli.command("pgp-key")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--redact-pii", is_flag=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_pgp_key(target: Path, redact_pii: bool, output: Path | None) -> None:
    """Decode RFC 4880 ASCII-armored PGP public keys into v4 SHA-1 fingerprints & User IDs."""
    emit_json(inspect_pgp_key(target, redact_pii=redact_pii, budgets=Budgets()), output)


if __name__ == "__main__":
    cli()
