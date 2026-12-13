# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for passive data, VM, debug, crash, API & asset forensics.

Delegates to `_tools/re_core/data_debug_forensics.py` (pure Python stdlib,
offline, strictly passive/non-executing).
"""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from re_core.data_debug_forensics import (
    diff_api_har,
    inspect_apple_ips,
    inspect_asset_header,
    inspect_dwarf_units,
    inspect_erlang_beam,
    inspect_sqlite,
    inspect_web_capture,
    recover_protobuf_descriptors,
)
from re_core.forensic_logs import inspect_audit_log, inspect_evtx, inspect_ntfs_metadata, inspect_pcap
from re_core.io_guard import Budgets, configure_utf8_streams, emit_json, guarded


@click.group(help="Passive DWARF, BEAM, SQLite, Apple IPS, API-HAR diff & GPU/audio asset forensics.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("dwarf")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_dwarf(target: Path, output: Path | None) -> None:
    """Inspect DWARF v2-v5 compile units inside ELF, PE, or Mach-O binaries."""
    payload: dict[str, Any] = inspect_dwarf_units(target, budgets=Budgets())
    emit_json(payload, output)


@cli.command("beam")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_beam(target: Path, output: Path | None) -> None:
    """Inspect an Erlang/Elixir FOR1/BEAM container without executing bytecode."""
    payload = inspect_erlang_beam(target)
    emit_json(payload, output)


@cli.command("sqlite")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_sqlite(target: Path, output: Path | None) -> None:
    """Inspect SQLite 3 schema via strictly read-only immutable URI mode."""
    payload = inspect_sqlite(target)
    emit_json(payload, output)


@cli.command("ips")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_ips(target: Path, output: Path | None) -> None:
    """Inspect an Apple JSON .ips crash report."""
    payload = inspect_apple_ips(target)
    emit_json(payload, output)


@cli.command("api-diff")
@click.argument("spec_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.argument("har_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_api_diff(spec_path: Path, har_path: Path, output: Path | None) -> None:
    """Compare OpenAPI JSON or GraphQL SDL spec against offline HAR traffic."""
    payload = diff_api_har(spec_path, har_path)
    emit_json(payload, output)


@cli.command("asset")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_asset(target: Path, output: Path | None) -> None:
    """Inspect header metadata for DDS, GLB, KTX1/KTX2, Ogg Opus, or Vulkan caches."""
    payload = inspect_asset_header(target)
    emit_json(payload, output)


@cli.command("evtx")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--offset", type=int, default=0, show_default=True, help="Zero-based event record offset.")
@click.option("--limit", type=int, default=None, help="Maximum event records to return in this page.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_evtx(target: Path, offset: int, limit: int | None, output: Path | None) -> None:
    """Inspect Windows EVTX headers, chunk CRCs, and paged BXml events."""
    emit_json(inspect_evtx(target, offset=offset, limit=limit, budgets=Budgets()), output)


@cli.command("pcap")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_pcap(target: Path, output: Path | None) -> None:
    """Passively dissect PCAP/PCAPNG flows, DNS queries, TLS SNI/JA3, and redacted HTTP."""
    emit_json(inspect_pcap(target, budgets=Budgets()), output)


@cli.command("ntfs")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_ntfs(target: Path, output: Path | None) -> None:
    """Inspect NTFS $MFT records (USA fixup, timestomping, ADS) or $UsnJrnl streams."""
    emit_json(inspect_ntfs_metadata(target, budgets=Budgets()), output)


@cli.command("capture")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--format", "fmt", type=click.Choice(["auto", "saz", "playwright", "qlog"]), default="auto", show_default=True)
@click.option("--offset", type=int, default=0, show_default=True)
@click.option("--limit", type=int, default=200, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_capture(target: Path, fmt: str, offset: int, limit: int, output: Path | None) -> None:
    """Inspect Fiddler .saz, Playwright trace .zip, or aioquic qlog captures offline."""
    emit_json(inspect_web_capture(target, fmt=fmt, offset=offset, limit=limit, budgets=Budgets()), output)


@cli.command("audit-log")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--format", "fmt", type=click.Choice(["auto", "k8s", "auditd", "journal", "utmp"]), default="auto", show_default=True)
@click.option("--profile", type=click.Choice(["glibc-time32", "glibc-time64"]), default="glibc-time32", show_default=True)
@click.option("--offset", type=int, default=0, show_default=True)
@click.option("--limit", type=int, default=200, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_audit_log(target: Path, fmt: str, profile: str, offset: int, limit: int, output: Path | None) -> None:
    """Inspect Kubernetes audit JSONL, auditd, systemd journal, or utmp/wtmp/btmp logs."""
    emit_json(inspect_audit_log(target, fmt=fmt, offset=offset, limit=limit, profile=profile, budgets=Budgets()), output)


@cli.command("protobuf-scan")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_protobuf_scan(target: Path, output: Path | None) -> None:
    """Scan binary or embedded gzip payloads for serialized Protobuf FileDescriptorProto schemas."""
    emit_json(recover_protobuf_descriptors(target, budgets=Budgets()), output)


if __name__ == "__main__":
    cli()
