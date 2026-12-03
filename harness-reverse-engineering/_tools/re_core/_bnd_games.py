"""Passive IL2CPP global-metadata.dat, UnityFS, Godot .pck, and WeChat .wxapkg parsers."""

from __future__ import annotations

import struct
from typing import Any

from .envelope import CoverageDeclaration, make_facet, make_signature
from .io_guard import TargetFailure


def inspect_il2cpp_bytes(data: bytes) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Inspect Unity IL2CPP global-metadata.dat (0xFAB11BAF) header & table layout."""
    if len(data) < 256:
        raise TargetFailure("truncated", "IL2CPP global-metadata.dat shorter than 256 bytes", format="il2cpp")
    magic, version = struct.unpack_from("<Ii", data, 0)
    if magic != 0xFAB11BAF:
        raise TargetFailure("unrecognized", f"Expected IL2CPP magic 0xFAB11BAF, got 0x{magic:08x}", format="il2cpp")
    # Header consists of pairs (offset, size) of uint32 after (magic, version)
    pairs = {}
    labels = [
        "stringLiteral", "stringLiteralData", "string", "events", "properties", "methods",
        "parameterDefaultValues", "fieldDefaultValues", "fieldAndParameterDefaultValueData",
        "fieldMarshaledSizes", "parameters", "fields", "genericParameters", "genericParameterConstraints",
        "genericContainers", "nestedTypes", "interfaces", "vtableMethods", "interfaceOffsets",
        "typeDefinitions", "images", "assemblies",
    ]
    for i, name in enumerate(labels):
        off = 8 + i * 8
        if off + 8 > len(data):
            break
        t_off, t_sz = struct.unpack_from("<II", data, off)
        pairs[name] = {"offset": t_off, "size": t_sz}
    meta = {"magic": f"0x{magic:08x}", "version": version, "tables": pairs}
    return "il2cpp-metadata", f"IL2CPP global-metadata v{version}", [make_facet("il2cpp_metadata", meta)], [make_signature("format", "il2cpp_metadata", {"version": version})]


def inspect_unityfs_bytes(data: bytes) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Inspect UnityFS AssetBundle header without decompressing large asset blocks."""
    if len(data) < 28 or not data.startswith(b"UnityFS\x00"):
        raise TargetFailure("unrecognized", "Expected UnityFS signature", format="unityfs")
    fmt_ver = struct.unpack_from(">I", data, 8)[0]
    pos = 12
    n1 = data.find(b"\x00", pos)
    if n1 < 0:
        raise TargetFailure("truncated", "Unterminated Unity player version", format="unityfs")
    unity_ver = data[pos:n1].decode("utf-8", errors="replace")
    pos = n1 + 1
    n2 = data.find(b"\x00", pos)
    if n2 < 0:
        raise TargetFailure("truncated", "Unterminated Unity engine revision", format="unityfs")
    engine_ver = data[pos:n2].decode("utf-8", errors="replace")
    pos = n2 + 1
    if pos + 20 > len(data):
        raise TargetFailure("truncated", "Truncated UnityFS size/flags block", format="unityfs")
    bundle_sz, comp_info_sz, uncomp_info_sz, flags = struct.unpack_from(">QIII", data, pos)
    comp_id = flags & 0x3F
    comp_name = {0: "none", 1: "lzma", 2: "lz4", 3: "lz4hc"}.get(comp_id, f"unknown({comp_id})")
    meta = {
        "format_version": fmt_ver,
        "unity_version": unity_ver,
        "engine_revision": engine_ver,
        "declared_bundle_size": bundle_sz,
        "compressed_blocks_info_size": comp_info_sz,
        "uncompressed_blocks_info_size": uncomp_info_sz,
        "compression": comp_name,
        "flags": f"0x{flags:08x}",
    }
    return "unityfs-bundle", f"UnityFS v{fmt_ver} ({engine_ver}, {comp_name})", [make_facet("unityfs_header", meta)], [make_signature("format", "unityfs", {"version": fmt_ver, "compression": comp_name})]


def inspect_godot_pck_bytes(data: bytes, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Inspect Godot Engine PCK (GDPC) container header & embedded resource TOC."""
    if len(data) < 92 or data[:4] != b"GDPC":
        raise TargetFailure("unrecognized", "Expected GDPC magic at offset 0", format="godot-pck")
    pck_ver, ver_maj, ver_min, ver_patch, flags = struct.unpack_from("<IIIII", data, 4)
    pos = 24
    file_base = 0
    if pck_ver >= 2:
        file_base = struct.unpack_from("<Q", data, pos)[0]
        pos += 8 + 16 * 4  # file_base + 16 reserved u32s
    else:
        pos += 16 * 4
    if pos + 4 > len(data):
        raise TargetFailure("truncated", "Truncated Godot PCK file count", format="godot-pck")
    file_count = struct.unpack_from("<I", data, pos)[0]
    pos += 4

    entries: list[dict[str, Any]] = []
    truncated = file_count > max_records
    for _ in range(min(file_count, max_records)):
        if pos + 4 > len(data):
            raise TargetFailure("truncated", "Truncated Godot PCK entry path length", format="godot-pck", offset=pos)
        plen = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        if pos + plen + 32 > len(data):
            raise TargetFailure("truncated", "Truncated Godot PCK entry body", format="godot-pck", offset=pos)
        path_str = data[pos : pos + plen].rstrip(b"\x00").decode("utf-8", errors="replace")
        pos += plen
        f_off, f_sz = struct.unpack_from("<QQ", data, pos)
        md5_hex = data[pos + 16 : pos + 32].hex()
        pos += 32
        if pck_ver >= 2 and pos + 4 <= len(data):
            _entry_flags = struct.unpack_from("<I", data, pos)[0]
            pos += 4
        entries.append({"path": path_str, "offset": file_base + f_off, "size": f_sz, "md5": md5_hex})

    cov = CoverageDeclaration.partial(scope="container-entries") if truncated else CoverageDeclaration.complete(scope="container-entries")
    meta = {
        "pck_version": pck_ver,
        "godot_version": f"{ver_maj}.{ver_min}.{ver_patch}",
        "flags": f"0x{flags:08x}",
        "file_base": file_base,
        "declared_file_count": file_count,
        "entries": entries,
    }
    return "godot-pck", f"Godot PCK v{pck_ver} (Godot {ver_maj}.{ver_min}.{ver_patch}, {file_count} files)", [make_facet("godot_pck", meta, coverage=cov, item_count=len(entries))], [make_signature("format", "godot_pck", {"godot": meta["godot_version"], "files": file_count})]


def inspect_wxapkg_bytes(data: bytes, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Inspect WeChat Mini-Program .wxapkg archive header & file TOC without unpacking to disk."""
    if len(data) < 18 or data[0] != 0xBE or data[13] != 0xED:
        raise TargetFailure("unrecognized", "Expected wxapkg 0xBE ... 0xED header framing", format="wxapkg")
    edition, info_len, data_len = struct.unpack_from(">III", data, 1)
    file_count = struct.unpack_from(">I", data, 14)[0]
    pos = 18
    entries: list[dict[str, Any]] = []
    truncated = file_count > max_records
    for _ in range(min(file_count, max_records)):
        if pos + 4 > len(data):
            raise TargetFailure("truncated", "Truncated wxapkg file name length", format="wxapkg", offset=pos)
        nlen = struct.unpack_from(">I", data, pos)[0]
        pos += 4
        if pos + nlen + 8 > len(data):
            raise TargetFailure("truncated", "Truncated wxapkg entry metadata", format="wxapkg", offset=pos)
        fname = data[pos : pos + nlen].decode("utf-8", errors="replace")
        pos += nlen
        f_off, f_sz = struct.unpack_from(">II", data, pos)
        pos += 8
        entries.append({"name": fname, "offset": f_off, "size": f_sz})

    cov = CoverageDeclaration.partial(scope="container-entries") if truncated else CoverageDeclaration.complete(scope="container-entries")
    meta = {"edition": edition, "info_length": info_len, "data_length": data_len, "declared_file_count": file_count, "entries": entries}
    return "wxapkg", f"WeChat wxapkg ({file_count} files)", [make_facet("wxapkg", meta, coverage=cov, item_count=len(entries))], [make_signature("format", "wxapkg", {"files": file_count})]
