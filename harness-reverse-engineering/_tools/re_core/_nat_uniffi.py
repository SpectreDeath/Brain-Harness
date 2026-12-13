"""Static UniFFI FFI export, checksum, contract-version, and metadata decoder (stdlib only)."""

from __future__ import annotations

import re
import struct
from typing import Any

from . import _bin_elf, _bin_macho, _bin_pe
from .envelope import CoverageDeclaration, FacetAvailability, make_facet

_META_FIELDS: dict[int, tuple[str, tuple[str, ...]]] = {
    6: ("namespace", ("crate_name", "name")),
    8: ("udl_file", ("module_path", "namespace", "file_stub")),
}
_UNIFFI_SYMBOL_RX = re.compile(rb"(?:_?)(uniffi_[A-Za-z0-9_]{3,160}|ffi_[A-Za-z0-9_]+_uniffi_[A-Za-z0-9_]+)\x00")


def decode_uniffi_constant_return(code_bytes: bytes, arch: str) -> int | None:
    """Decode small constant-return stubs emitted for UniFFI contract-version & checksum symbols."""
    if not code_bytes:
        return None
    low_arch = arch.lower()
    if low_arch in {"x86", "x86_64", "amd64", "i386", "i686", "386"}:
        at = 0
        if len(code_bytes) >= 4 and code_bytes[0:3] == b"\xf3\x0f\x1e" and code_bytes[3] in (0xFA, 0xFB):
            at = 4
        if len(code_bytes) >= at + 6 and code_bytes[at] == 0xB8 and code_bytes[at + 5] == 0xC3:
            return struct.unpack_from("<I", code_bytes, at + 1)[0]
        if len(code_bytes) >= at + 5 and code_bytes[at : at + 2] == b"\x66\xb8" and code_bytes[at + 4] == 0xC3:
            return struct.unpack_from("<H", code_bytes, at + 2)[0]
        return None
    if low_arch in {"arm64", "aarch64"} and len(code_bytes) >= 8:
        insn = struct.unpack_from("<I", code_bytes, 0)[0]
        ret = struct.unpack_from("<I", code_bytes, 4)[0]
        if (insn & 0xFFE0001F) == 0x52800000 and ret == 0xD65F03C0:
            return (insn >> 5) & 0xFFFF
    return None


def decode_uniffi_metadata_buffer(buf: bytes) -> dict[str, Any]:
    """Decode length-prefixed UTF-8 `uniffi_meta` buffer records (namespace=6, udl_file=8)."""
    if not buf:
        return {"kind_code": None, "kind": None, "fields": {}, "failed": True}
    code = buf[0]
    spec = _META_FIELDS.get(code)
    if spec is None:
        return {"kind_code": code, "kind": None, "fields": {}, "failed": False}
    kind_name, field_names = spec
    fields: dict[str, str] = {}
    pos = 1
    for fname in field_names:
        if pos >= len(buf):
            return {"kind_code": code, "kind": None, "fields": {}, "failed": True}
        slen = buf[pos]
        pos += 1
        if pos + slen > len(buf):
            return {"kind_code": code, "kind": None, "fields": {}, "failed": True}
        try:
            fields[fname] = buf[pos : pos + slen].decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            return {"kind_code": code, "kind": None, "fields": {}, "failed": True}
        pos += slen
    return {"kind_code": code, "kind": kind_name, "fields": fields, "failed": False}


def _extract_arch_and_exports(data: bytes, max_records: int) -> tuple[str, str, list[str], dict[str, int]]:
    if data.startswith(b"\x7fELF"):
        img = _bin_elf.parse_elf(data, max_records)
        arch = _bin_elf.MACHINES.get(img.machine, f"machine:{img.machine}")
        raw_hits = [m.group(1).decode("ascii", errors="replace") for m in _UNIFFI_SYMBOL_RX.finditer(data[: min(len(data), 16 * 1024 * 1024)])]
        return "elf", arch, list(dict.fromkeys(raw_hits))[:max_records], {}
    if data.startswith(b"MZ"):
        img = _bin_pe.parse_pe(data, max_records)
        arch = _bin_pe.PE_MACHINES.get(img.machine, f"machine:0x{img.machine:x}")
        raw_hits = [m.group(1).decode("ascii", errors="replace") for m in _UNIFFI_SYMBOL_RX.finditer(data[: min(len(data), 16 * 1024 * 1024)])]
        return "pe", arch, list(dict.fromkeys(raw_hits))[:max_records], {}
    if _bin_macho.is_macho_magic(data):
        parsed = _bin_macho.parse_macho(data, max_records)
        slices = parsed.get("slices") or []
        arch = str(slices[0].get("cpu_type") or "unknown") if slices else "unknown"
        raw_hits = [m.group(1).decode("ascii", errors="replace").lstrip("_") for m in _UNIFFI_SYMBOL_RX.finditer(data[: min(len(data), 16 * 1024 * 1024)])]
        return "macho", arch, list(dict.fromkeys(raw_hits))[:max_records], {}
    return "unknown", "unknown", [], {}


def inspect_uniffi_bytes(data: bytes, *, max_records: int = 1000) -> dict[str, Any]:
    """Passively detect UniFFI FFI exports, contract/checksum stubs, and namespaces (#17215)."""
    container, arch, exports, _ = _extract_arch_and_exports(data, max_records)
    uniffi_exports = [s for s in exports if s.startswith(("uniffi_", "ffi_")) or "_uniffi_" in s]

    namespaces: set[str] = set()
    contracts: list[str] = []
    checksums: list[str] = []
    scaffolds: list[str] = []
    for sym in uniffi_exports:
        if "_uniffi_contract_version" in sym:
            contracts.append(sym)
            ns = sym.removeprefix("ffi_").split("_uniffi_contract_version", 1)[0]
            if ns:
                namespaces.add(ns)
        elif "_checksum_" in sym:
            checksums.append(sym)
            if sym.startswith("uniffi_"):
                namespaces.add(sym.removeprefix("uniffi_").split("_checksum_", 1)[0])
        else:
            scaffolds.append(sym)

    # Scan for embedded UNIFFI_META_ buffers ("\x06<len><crate><len><ns>" or "\x08<len><mod><len><ns><len><stub>")
    meta_records: list[dict[str, Any]] = []
    for m in re.finditer(b"UNIFFI_META[^\x00]{0,20}", data[: min(len(data), 8 * 1024 * 1024)]):
        idx = m.end()
        if idx < len(data) and data[idx] in _META_FIELDS:
            rec = decode_uniffi_metadata_buffer(data[idx : idx + 256])
            if not rec["failed"] and rec["kind"]:
                meta_records.append(rec)

    if not uniffi_exports and not meta_records:
        avail = FacetAvailability(True)
        return {
            "kind": f"{container}-native" if container != "unknown" else "binary",
            "summary": "No UniFFI FFI exports detected",
            "facet": make_facet("uniffi_library", {"present": False, "container": container, "arch": arch, "namespaces": [], "exports": []}, availability=avail, coverage=CoverageDeclaration.complete(), item_count=0),
        }

    payload = {
        "present": True,
        "container": container,
        "arch": arch,
        "namespaces": sorted(namespaces),
        "contract_version_symbols": sorted(contracts)[:max_records],
        "checksum_symbols": sorted(checksums)[:max_records],
        "scaffolding_symbols": sorted(scaffolds)[:max_records],
        "metadata_records": meta_records[:64],
        "export_count": len(uniffi_exports),
    }
    cov = CoverageDeclaration.partial(scope="container-entries", truncated=len(uniffi_exports) >= max_records) if len(uniffi_exports) >= max_records else CoverageDeclaration.complete("root")
    return {
        "kind": f"{container}-uniffi",
        "summary": f"UniFFI library ({len(namespaces)} namespace(s), {len(uniffi_exports)} export(s))",
        "facet": make_facet("uniffi_library", payload, coverage=cov, item_count=len(uniffi_exports)),
    }
