"""Passive Electron fuse wire reader (ELF, PE, thin/FAT Mach-O) matching REA electron-fuses.md."""

from __future__ import annotations

import struct
from typing import Any

from .envelope import make_facet, make_signature
from .io_guard import TargetFailure

ELECTRON_FUSE_SENTINEL = b"dL7pKGdnNz796PbbjQWNKmHXBZaB9tsX"

_FUSE_V1_NAMES = [
    "RunAsNode",
    "EnableCookieEncryption",
    "EnableNodeOptionsEnvironmentVariable",
    "EnableNodeCliInspectArguments",
    "EnableEmbeddedAsarIntegrityValidation",
    "OnlyLoadAppFromAsar",
    "LoadBrowserProcessSpecificV8Snapshot",
    "GrantFileProtocolExtraPrivileges",
    "WasmTrapHandlers",
]

_STATE_MAP = {0x30: "disabled", 0x31: "enabled", 0x72: "removed"}


def _detect_slices(data: bytes) -> tuple[str, list[tuple[int, int]]]:
    if len(data) < 4:
        raise TargetFailure("truncated", "Binary too short to identify container format", format="electron-fuses")
    if data[:4] == b"\x7fELF":
        return "elf", [(0, len(data))]
    if data[:2] == b"MZ":
        return "pe", [(0, len(data))]
    magic_be = int.from_bytes(data[:4], "big")
    if magic_be in (0xFEEDFACE, 0xCEFAEDFE, 0xFEEDFACF, 0xCFFAEDFE):
        return "mach-o", [(0, len(data))]
    if magic_be in (0xCAFEBABE, 0xBEBAFECA, 0xCAFEBABF, 0xBFBAFECA):
        is64 = magic_be in (0xCAFEBABF, 0xBFBAFECA)
        e = ">" if magic_be in (0xCAFEBABE, 0xCAFEBABF) else "<"
        nfat = struct.unpack_from(e + "I", data, 4)[0]
        stride = 24 if is64 else 20
        slices: list[tuple[int, int]] = []
        for i in range(min(nfat, 64)):
            off = 8 + i * stride
            if off + stride > len(data):
                break
            if is64:
                _, _, s_off, s_sz, _ = struct.unpack_from(e + "IIQQI", data, off)
            else:
                _, _, s_off, s_sz, _ = struct.unpack_from(e + "IIIII", data, off)
            if s_off + s_sz <= len(data):
                slices.append((s_off, s_off + s_sz))
        return "mach-o-universal", slices
    return "raw", [(0, len(data))]


def _decode_wire(data: bytes, sentinel_off: int, slice_end: int, fmt: str) -> dict[str, Any]:
    wire_pos = sentinel_off + len(ELECTRON_FUSE_SENTINEL)
    if wire_pos + 2 > slice_end:
        return {
            "sentinel_offset": sentinel_off,
            "wire_version": None,
            "declared_length": None,
            "truncated": True,
            "fuses": [],
            "runtime_implications": [],
        }
    wire_ver = data[wire_pos]
    decl_len = data[wire_pos + 1]
    avail = min(decl_len, slice_end - (wire_pos + 2))
    truncated = avail < decl_len
    fuses: list[dict[str, Any]] = []
    for idx in range(avail):
        b = data[wire_pos + 2 + idx]
        name = _FUSE_V1_NAMES[idx] if (wire_ver == 1 and idx < len(_FUSE_V1_NAMES)) else None
        fuses.append({
            "index": idx,
            "name": name,
            "state": _STATE_MAP.get(b, "unknown"),
            "raw_byte": f"0x{b:02x}",
        })

    def _state(idx: int) -> str:
        return fuses[idx]["state"] if idx < len(fuses) else "unknown"

    implications = []
    if len(fuses) > 0:
        s0 = _state(0)
        implications.append({
            "subject": "electron_run_as_node",
            "fuse_index": 0,
            "effect": "honored" if s0 == "enabled" else ("not_honored" if s0 in ("disabled", "removed") else "unknown"),
            "relationship": "derivation",
        })
    if len(fuses) > 3:
        s3 = _state(3)
        implications.append({
            "subject": "node_cli_inspect_arguments",
            "fuse_index": 3,
            "effect": "honored" if s3 == "enabled" else ("not_honored" if s3 in ("disabled", "removed") else "unknown"),
            "relationship": "derivation",
        })
    if len(fuses) > 4:
        s4 = _state(4)
        eff4 = "unknown" if fmt == "elf" else ("enforced" if s4 == "enabled" else ("not_enforced" if s4 in ("disabled", "removed") else "unknown"))
        implications.append({
            "subject": "embedded_asar_integrity_validation",
            "fuse_index": 4,
            "effect": eff4,
            "relationship": "derivation",
        })

    return {
        "sentinel_offset": sentinel_off,
        "wire_version": wire_ver,
        "declared_length": decl_len,
        "truncated": truncated,
        "fuses": fuses,
        "runtime_implications": implications,
    }


def inspect_electron_fuses_bytes(data: bytes) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Scan binary slices for Electron fuse wires passively without launching the target."""
    container_fmt, slice_ranges = _detect_slices(data)
    slice_reports: list[dict[str, Any]] = []
    total_sentinels = 0

    for idx, (start, end) in enumerate(slice_ranges):
        found: list[dict[str, Any]] = []
        pos = start
        while len(found) < 32:
            hit = data.find(ELECTRON_FUSE_SENTINEL, pos, end)
            if hit < 0:
                break
            found.append(_decode_wire(data, hit, end, container_fmt))
            pos = hit + len(ELECTRON_FUSE_SENTINEL)
        total_sentinels += len(found)
        slice_reports.append({
            "slice_index": idx,
            "slice_offset": start,
            "slice_size": end - start,
            "sentinel_count": len(found),
            "wire_state": "unknown_missing_sentinel" if not found else ("multiple_sentinels" if len(found) > 1 else "present"),
            "wires": found,
        })

    facets = [
        make_facet("electron_fuses", {
            "container_format": container_fmt,
            "slice_count": len(slice_reports),
            "total_sentinels": total_sentinels,
            "slices": slice_reports,
        }, item_count=total_sentinels),
    ]
    sigs = [make_signature("runtime", "electron_fuses", {"format": container_fmt, "sentinels": total_sentinels})]
    return f"electron-{container_fmt}", f"Electron fuse scan ({container_fmt}, {total_sentinels} sentinel(s))", facets, sigs
