"""Passive data, VM, debug, crash, API & asset forensics orchestrator."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ._dd_beam import inspect_beam_bytes
from ._dd_dwarf import inspect_dwarf_bytes
from ._dd_protobuf import scan_protobuf_descriptors_bytes
from ._dd_sqlite_ips_assets import (
    diff_api_spec_and_har,
    inspect_apple_ips_bytes,
    inspect_asset_header_bytes,
    inspect_sqlite_file,
)
from ._dd_web_captures import inspect_web_capture_bytes, saz_to_har_requests
from .envelope import build_envelope, make_artifact
from .io_guard import Budgets, bounded_read_bytes, sanitize_path, sha256_file


def _envelope_for(
    path: Path,
    size_bytes: int,
    kind: str,
    magic_summary: str,
    facets: list[dict[str, Any]],
    signatures: list[dict[str, Any]],
    *,
    tool: str,
    operation: str,
    budgets: Budgets,
) -> dict[str, Any]:
    digest = sha256_file(path, max_bytes=budgets.max_bytes, operation=operation)
    artifact = make_artifact(sanitize_path(path), digest, size_bytes, kind, magic_summary)
    return build_envelope(
        artifact=artifact,
        facets={f["name"]: f for f in facets},
        signatures=signatures,
        tool=tool,
        budgets=budgets,
    )


def inspect_dwarf_units(path: str | Path, *, operation: str = "dwarf", budgets: Budgets | None = None) -> dict[str, Any]:
    """Inspect DWARF v2-v5 compilation units inside ELF, PE, or Mach-O binaries."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation=operation)
    kind, summary, facets, sigs = inspect_dwarf_bytes(raw, max_records=b.max_records, cap=b.max_member_bytes)
    return _envelope_for(p, len(raw), kind, summary, facets, sigs, tool="data_debug_forensics.dwarf", operation=operation, budgets=b)


def inspect_erlang_beam(path: str | Path, *, operation: str = "beam", budgets: Budgets | None = None) -> dict[str, Any]:
    """Inspect an Erlang/Elixir BEAM bytecode file (pre-OTP28 and OTP28+ compact atoms)."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation=operation)
    kind, summary, facets, sigs = inspect_beam_bytes(raw, max_atoms=min(4096, b.max_records), max_rows=b.max_records)
    return _envelope_for(p, len(raw), kind, summary, facets, sigs, tool="data_debug_forensics.beam", operation=operation, budgets=b)


def inspect_sqlite(path: str | Path, *, operation: str = "sqlite", budgets: Budgets | None = None) -> dict[str, Any]:
    """Inspect a SQLite 3 database header & schema strictly read-only via immutable URI mode."""
    b = budgets or Budgets()
    p = Path(path)
    head = bounded_read_bytes(p, b.max_bytes, operation=operation)
    kind, summary, facets, sigs = inspect_sqlite_file(p, head[:128], len(head), max_records=b.max_records)
    return _envelope_for(p, len(head), kind, summary, facets, sigs, tool="data_debug_forensics.sqlite", operation=operation, budgets=b)


def inspect_apple_ips(path: str | Path, *, operation: str = "apple_ips", budgets: Budgets | None = None) -> dict[str, Any]:
    """Inspect an Apple JSON .ips crash report with deterministic classification."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation=operation)
    kind, summary, facets, sigs = inspect_apple_ips_bytes(raw, max_records=b.max_records)
    return _envelope_for(p, len(raw), kind, summary, facets, sigs, tool="data_debug_forensics.ips", operation=operation, budgets=b)


def diff_api_har(spec_path: str | Path, har_path: str | Path, *, operation: str = "api_diff", budgets: Budgets | None = None) -> dict[str, Any]:
    """Compare an OpenAPI JSON or GraphQL SDL spec against an offline HAR or Fiddler .saz capture (secret-redacted)."""
    b = budgets or Budgets()
    sp = Path(spec_path)
    hp = Path(har_path)
    spec_raw = bounded_read_bytes(sp, b.max_bytes, operation=f"{operation}_spec")
    if hp.suffix.lower() == ".saz":
        har_raw = json.dumps(saz_to_har_requests(hp, b)).encode("utf-8")
        size_bytes = hp.stat().st_size
    else:
        har_raw = bounded_read_bytes(hp, b.max_bytes, operation=f"{operation}_har")
        size_bytes = len(har_raw)
    kind, summary, facets, sigs = diff_api_spec_and_har(spec_raw, har_raw, max_records=b.max_records)
    return _envelope_for(hp, size_bytes, kind, summary, facets, sigs, tool="data_debug_forensics.api_diff", operation=operation, budgets=b)


def inspect_web_capture(
    path: str | Path,
    *,
    fmt: str = "auto",
    offset: int = 0,
    limit: int = 200,
    operation: str = "web_capture",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Inspect a Fiddler .saz, Playwright trace .zip, or aioquic qlog capture offline (secret-redacted)."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation=operation)
    kind, summary, facets, sigs = inspect_web_capture_bytes(
        p, raw, fmt=fmt, offset=offset, limit=min(limit, b.max_records), budgets=b
    )
    return _envelope_for(p, len(raw), kind, summary, facets, sigs, tool="data_debug_forensics.capture", operation=operation, budgets=b)


def inspect_asset_header(path: str | Path, *, operation: str = "asset_header", budgets: Budgets | None = None) -> dict[str, Any]:
    """Inspect header-only metadata of DDS, GLB, KTX1/KTX2, Ogg Opus, or Vulkan pipeline cache assets."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation=operation)
    kind, summary, facets, sigs = inspect_asset_header_bytes(raw)
    return _envelope_for(p, len(raw), kind, summary, facets, sigs, tool="data_debug_forensics.asset", operation=operation, budgets=b)


def recover_protobuf_descriptors(path: str | Path, *, operation: str = "protobuf_scan", budgets: Budgets | None = None) -> dict[str, Any]:
    """Recover serialized protobuf FileDescriptorProto schemas from binaries cleanly (#17287)."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation=operation)
    kind, summary, facets, sigs = scan_protobuf_descriptors_bytes(
        raw,
        max_records=min(512, b.max_records),
        max_decomp_bytes=b.max_decompress_bytes,
    )
    return _envelope_for(p, len(raw), kind, summary, facets, sigs, tool="data_debug_forensics.protobuf", operation=operation, budgets=b)
