"""Passive standalone JS/.NET runtime, V8 code cache & macOS .pkg (xar) forensics."""

from __future__ import annotations

import hashlib
import io
import json
import struct
import zlib
from typing import Any

from ._pkg_archives import safe_parse_xml
from .envelope import make_facet, make_signature
from .io_guard import TargetFailure

_DENO_TRAILER = b"d3n0l4nd"
_BUN_TRAILER = b"---- Bun! ----"
_NODE_SEA_MAGIC = 0x143DA20
_DOTNET_BUNDLE_SIG = bytes.fromhex("8b1202b96a612038727b930214d7a03213f5b9e6efaedf3138cc3372b4b945b8")


def _read_u32_leb_string(blob: bytes, pos: int) -> tuple[str, int] | None:
    if pos >= len(blob):
        return None
    # .NET BinaryReader 7-bit encoded int length + UTF-8 bytes
    slen = 0
    shift = 0
    while pos < len(blob):
        b = blob[pos]
        pos += 1
        slen |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            break
        shift += 7
    if pos + slen > len(blob):
        return None
    return blob[pos : pos + slen].decode("utf-8", errors="replace"), pos + slen


def inspect_standalone_runtime_bytes(data: bytes, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Detect & inspect .NET Single-File, Node SEA, Deno Standalone, and Bun Standalone trailers."""
    tail = data[-min(len(data), 1024 * 1024) :]
    tail_base = len(data) - len(tail)

    # 1. Deno standalone (d3n0l4nd + uint64 meta_off + uint64 eszip_off or bundle offset near EOF)
    d_idx = tail.rfind(_DENO_TRAILER)
    if d_idx >= 0:
        abs_off = tail_base + d_idx
        meta: dict[str, Any] = {"runtime": "deno-standalone", "trailer_offset": abs_off}
        if abs_off + 24 <= len(data):
            m_off, m_sz = struct.unpack_from("<QQ", data, abs_off + 8)
            meta["bundle_offset"] = m_off
            meta["bundle_size_or_end"] = m_sz
        facets = [make_facet("standalone_bundle", meta)]
        sigs = [make_signature("runtime", "deno_standalone", {"trailer_offset": abs_off})]
        return "deno-standalone", f"Deno Standalone executable (trailer @ 0x{abs_off:x})", facets, sigs

    # 2. Bun standalone (---- Bun! ---- trailer)
    b_idx = tail.rfind(_BUN_TRAILER)
    if b_idx >= 0:
        abs_off = tail_base + b_idx
        meta = {"runtime": "bun-standalone", "trailer_offset": abs_off}
        facets = [make_facet("standalone_bundle", meta)]
        sigs = [make_signature("runtime", "bun_standalone", {"trailer_offset": abs_off})]
        return "bun-standalone", f"Bun Standalone executable (trailer @ 0x{abs_off:x})", facets, sigs

    # 3. Node SEA (NODE_SEA_BLOB sentinel + header)
    sea_idx = data.find(b"NODE_SEA_BLOB")
    if sea_idx >= 0:
        sea_info: dict[str, Any] = {"runtime": "node-sea", "marker_offset": sea_idx, "flags": None}
        # Also look for Node SEA magic 0x0143da20
        m_pos = data.find(struct.pack("<I", _NODE_SEA_MAGIC))
        if m_pos >= 0 and m_pos + 8 <= len(data):
            flags = struct.unpack_from("<I", data, m_pos + 4)[0]
            sea_info["header_offset"] = m_pos
            sea_info["flags"] = f"0x{flags:08x}"
        facets = [make_facet("standalone_bundle", sea_info)]
        sigs = [make_signature("runtime", "node_sea", sea_info)]
        return "node-sea", "Node.js Single Executable Application (NODE_SEA_BLOB)", facets, sigs

    # 4. .NET Single-File Bundle (32-byte bundle signature before 8-byte header offset)
    sig_pos = data.rfind(_DOTNET_BUNDLE_SIG)
    if sig_pos >= 8:
        hdr_off = struct.unpack_from("<Q", data, sig_pos - 8)[0]
        if hdr_off + 12 <= len(data):
            major, minor, file_cnt = struct.unpack_from("<III", data, hdr_off)
            pos = hdr_off + 12
            bid_res = _read_u32_leb_string(data, pos)
            bundle_id = bid_res[0] if bid_res else None
            pos = bid_res[1] if bid_res else pos
            # Skip bundle flags / optional deps/runtimeconfig strings in v2+ header (version-safe bounded read)
            entries: list[dict[str, Any]] = []
            if major >= 2 and pos + 40 <= len(data):
                # depsJson(off,sz), runtimeConfig(off,sz), flags(8)
                pos += 40
            for _ in range(min(file_cnt, max_records)):
                if pos + 17 > len(data):
                    break
                if major >= 6:
                    f_off, f_sz, c_sz, f_type = struct.unpack_from("<QQQB", data, pos)
                    pos += 25
                else:
                    f_off, f_sz, f_type = struct.unpack_from("<QQB", data, pos)
                    c_sz = 0
                    pos += 17
                rel_res = _read_u32_leb_string(data, pos)
                if rel_res is None:
                    break
                rpath, pos = rel_res
                entries.append({"path": rpath, "offset": f_off, "size": f_sz, "compressed_size": c_sz, "type": f_type})
            bundle_meta = {
                "runtime": "dotnet-single-file",
                "bundle_header_offset": hdr_off,
                "major_version": major,
                "minor_version": minor,
                "bundle_id": bundle_id,
                "declared_file_count": file_cnt,
                "entries": entries,
            }
            facets = [make_facet("standalone_bundle", bundle_meta, item_count=len(entries))]
            sigs = [make_signature("runtime", "dotnet_single_file", {"major": major, "files": file_cnt})]
            return "dotnet-bundle", f".NET Single-File Bundle v{major}.{minor} ({len(entries)}/{file_cnt} entries)", facets, sigs

    raise TargetFailure("unrecognized", "No Deno, Bun, Node SEA, or .NET single-file bundle signature found", format="standalone-bundle")


def inspect_v8_cache_bytes(data: bytes) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Inspect V8 Code Cache (.jsc / Bytenode) header without executing or deserializing objects."""
    if len(data) < 20:
        raise TargetFailure("truncated", "V8 code cache file shorter than 20 bytes", format="v8-cache")
    magic, version_hash, source_hash, flag_hash = struct.unpack_from("<IIII", data, 0)
    # V8 kMagicNumber = 0xC0DE0000 ^ external_ref_size (typically top bits 0xC0DE...)
    if (magic & 0xFFFF0000) != 0xC0DE0000:
        raise TargetFailure("unrecognized", f"Expected V8 code cache magic 0xC0DE...., got 0x{magic:08x}", format="v8-cache")
    meta = {
        "magic": f"0x{magic:08x}",
        "version_hash": f"0x{version_hash:08x}",
        "source_hash": f"0x{source_hash:08x}",
        "flag_hash": f"0x{flag_hash:08x}",
        "payload_size": len(data) - 16,
    }
    return "v8-code-cache", f"V8 Code Cache (version_hash=0x{version_hash:08x})", [make_facet("v8_code_cache", meta)], [make_signature("format", "v8_code_cache", meta)]


def inspect_macos_pkg_bytes(data: bytes, *, max_records: int = 10_000, max_decomp: int = 16 * 1024 * 1024) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Passively inspect macOS XAR (.pkg) header + XML TOC without extracting payloads to disk."""
    if len(data) < 28 or data[:4] != b"xar!":
        raise TargetFailure("unrecognized", "Expected xar! magic at offset 0", format="macos-pkg")
    hdr_sz, ver, toc_c_len, toc_u_len, chksum_alg = struct.unpack_from(">HHQQI", data, 4)
    if hdr_sz < 28 or hdr_sz + toc_c_len > len(data):
        raise TargetFailure("truncated", "XAR TOC extends beyond file size", format="macos-pkg")
    if toc_u_len > max_decomp:
        raise TargetFailure("malformed", f"XAR uncompressed TOC size {toc_u_len} exceeds cap {max_decomp}", format="macos-pkg")
    decomp = zlib.decompressobj()
    toc_xml = decomp.decompress(data[hdr_sz : hdr_sz + toc_c_len], max_decomp + 1)
    if len(toc_xml) > max_decomp:
        raise TargetFailure("malformed", "XAR TOC decompression exceeded budget", format="macos-pkg")
    toc_xml += decomp.flush()
    root = safe_parse_xml(toc_xml, format="macos-pkg", field="xar_toc")

    files: list[dict[str, Any]] = []
    for fnode in root.iter("file"):
        if len(files) >= max_records:
            break
        name_el = fnode.find("name")
        type_el = fnode.find("type")
        data_el = fnode.find("data")
        sz_el = data_el.find("size") if data_el is not None else None
        files.append({
            "name": name_el.text if name_el is not None else None,
            "type": type_el.text if type_el is not None else None,
            "size": int(sz_el.text) if sz_el is not None and sz_el.text and sz_el.text.isdigit() else None,
        })
    hdr = {
        "xar_version": ver,
        "header_size": hdr_sz,
        "checksum_alg": {0: "none", 1: "sha1", 2: "md5", 3: "sha256", 4: "sha512"}.get(chksum_alg, str(chksum_alg)),
        "toc_compressed_len": toc_c_len,
        "toc_uncompressed_len": len(toc_xml),
        "file_count": len(files),
        "files": files,
    }
    return "macos-xar-pkg", f"macOS XAR/pkg v{ver} ({len(files)} TOC files)", [make_facet("macos_pkg", hdr, item_count=len(files))], [make_signature("format", "macos_xar_pkg", {"files": len(files)})]
