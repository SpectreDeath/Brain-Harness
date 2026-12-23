"""Passive Mach-O thin and universal FAT adapter for ``binary_forensics`` (private; stdlib only)."""

from __future__ import annotations

from typing import Any

from .envelope import CoverageDeclaration, make_facet
from .io_guard import BudgetExceededError, TargetFailure, require_bytes, unpack_at

FMT = "macho"

MH_MAGIC, MH_CIGAM = 0xFEEDFACE, 0xCEFAEDFE
MH_MAGIC_64, MH_CIGAM_64 = 0xFEEDFACF, 0xCFFAEDFE
FAT_MAGIC, FAT_CIGAM = 0xCAFEBABE, 0xBEBAFECA
FAT_MAGIC_64, FAT_CIGAM_64 = 0xCAFEBABF, 0xBFBAFECA

MH_PIE = 0x00200000
MH_ALLOW_STACK_EXECUTION = 0x00020000
MH_NO_HEAP_EXECUTION = 0x01000000

LC_SYMTAB = 0x2
LC_SEGMENT = 0x1
LC_LOAD_DYLIB = 0xC
LC_ID_DYLIB = 0xD
LC_UUID = 0x1B
LC_CODE_SIGNATURE = 0x1D
LC_SEGMENT_64 = 0x19
LC_ENCRYPTION_INFO = 0x21
LC_ENCRYPTION_INFO_64 = 0x2C
LC_LOAD_WEAK_DYLIB = 0x80000018
LC_RPATH = 0x8000001C
LC_REEXPORT_DYLIB = 0x8000001F
LC_MAIN = 0x80000028

_DYLIB_CMD_KINDS = {
    LC_LOAD_DYLIB: "load",
    LC_LOAD_WEAK_DYLIB: "weak",
    LC_REEXPORT_DYLIB: "reexport",
}
_N_EXT = 0x01


def _fmt_macho_ver(raw: int) -> str:
    return f"{(raw >> 16) & 0xFFFF}.{(raw >> 8) & 0xFF}.{raw & 0xFF}"


def _lc_string(slice_bytes: bytes, cmd_off: int, cmdsize: int, str_off: int) -> str:
    if str_off < 8 or str_off >= cmdsize:
        raise TargetFailure("malformed", "Mach-O load command string offset out of bounds", format=FMT, field="lc_str", offset=cmd_off + str_off)
    start = cmd_off + str_off
    end = slice_bytes.find(b"\x00", start, cmd_off + cmdsize)
    if end < 0:
        end = cmd_off + cmdsize
    return slice_bytes[start:end].decode("utf-8", errors="replace")

CPU_TYPES = {
    7: "x86",
    0x01000007: "x86_64",
    12: "arm",
    0x0100000C: "aarch64",
    18: "ppc",
    0x01000012: "ppc64",
}

THIN_MAGICS = frozenset({MH_MAGIC, MH_CIGAM, MH_MAGIC_64, MH_CIGAM_64})
FAT_MAGICS = frozenset({FAT_MAGIC, FAT_CIGAM, FAT_MAGIC_64, FAT_CIGAM_64})


def is_macho_magic(data: bytes) -> bool:
    if len(data) < 4:
        return False
    be = int.from_bytes(data[:4], "big")
    le = int.from_bytes(data[:4], "little")
    # Note: 0xCAFEBABE is also Java class files; distinguish FAT via reasonable nfat_arch when checking
    if be in FAT_MAGICS:
        if len(data) < 8:
            return False
        nfat = int.from_bytes(data[4:8], "big")
        return 1 <= nfat <= 64
    return be in THIN_MAGICS or le in THIN_MAGICS


def _parse_thin_slice(data: bytes, base: int, size: int, max_records: int) -> dict[str, Any]:
    slice_bytes = bytes(require_bytes(data, base, size, format=FMT, field="macho_slice"))
    (magic_be,) = unpack_at(">I", slice_bytes, 0, format=FMT, field="macho.magic")
    if magic_be in (MH_MAGIC, MH_MAGIC_64):
        e, bits = ">", (64 if magic_be == MH_MAGIC_64 else 32)
    elif magic_be in (MH_CIGAM, MH_CIGAM_64):
        e, bits = "<", (64 if magic_be == MH_CIGAM_64 else 32)
    else:
        raise TargetFailure("malformed", f"invalid Mach-O slice magic 0x{magic_be:08x}", format=FMT, field="macho.magic", offset=base)

    hdr_fmt = e + ("IIIIIII" if bits == 32 else "IIIIIIII")
    fields = unpack_at(hdr_fmt, slice_bytes, 4, format=FMT, field="mach_header")
    cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags = fields[:6]
    hdr_end = 28 if bits == 32 else 32
    if ncmds > max_records:
        raise BudgetExceededError("max_records", max_records, ncmds)
    if hdr_end + sizeofcmds > len(slice_bytes):
        raise TargetFailure(
            "truncated", "Mach-O load commands extend past slice", format=FMT, field="load_commands",
            offset=base + hdr_end, available_bytes=max(len(slice_bytes) - hdr_end, 0), required_bytes=sizeofcmds,
        )

    encrypted = False
    cryptid = 0
    sections: dict[str, bytes] = {}
    section_meta: list[dict[str, Any]] = []
    dylibs: list[dict[str, Any]] = []
    id_dylib: dict[str, Any] | None = None
    rpaths: list[str] = []
    uuid_str: str | None = None
    entry_point: dict[str, int] | None = None
    code_sig: dict[str, Any] | None = None
    symbols: list[dict[str, Any]] = []
    symbol_count = 0
    symbols_truncated = False
    symbols_omitted = 0
    symbols_error: str | None = None
    cursor = hdr_end
    for _ in range(ncmds):
        if cursor + 8 > hdr_end + sizeofcmds:
            raise TargetFailure("malformed", "load command overflows sizeofcmds", format=FMT, field="load_command", offset=base + cursor)
        cmd, cmdsize = unpack_at(e + "II", slice_bytes, cursor, format=FMT, field="load_command")
        if cmdsize < 8 or cursor + cmdsize > hdr_end + sizeofcmds:
            raise TargetFailure("malformed", "invalid Mach-O cmdsize", format=FMT, field="cmdsize", offset=base + cursor)
        if cmd in (LC_ENCRYPTION_INFO, LC_ENCRYPTION_INFO_64):
            _coff, _csz, cid = unpack_at(e + "III", slice_bytes, cursor + 8, format=FMT, field="LC_ENCRYPTION_INFO")
            cryptid = cid
            encrypted = cid != 0
        elif cmd == LC_UUID:
            if cmdsize < 24:
                raise TargetFailure("malformed", "LC_UUID cmdsize too small", format=FMT, field="LC_UUID", offset=base + cursor)
            raw_u = slice_bytes[cursor + 8 : cursor + 24].hex()
            uuid_str = f"{raw_u[:8]}-{raw_u[8:12]}-{raw_u[12:16]}-{raw_u[16:20]}-{raw_u[20:32]}"
        elif cmd == LC_MAIN:
            if cmdsize < 24:
                raise TargetFailure("malformed", "LC_MAIN cmdsize too small", format=FMT, field="LC_MAIN", offset=base + cursor)
            entryoff, stacksize = unpack_at(e + "QQ", slice_bytes, cursor + 8, format=FMT, field="LC_MAIN")
            entry_point = {"entryoff": entryoff, "stacksize": stacksize}
        elif cmd == LC_CODE_SIGNATURE:
            if cmdsize < 16:
                raise TargetFailure("malformed", "LC_CODE_SIGNATURE cmdsize too small", format=FMT, field="LC_CODE_SIGNATURE", offset=base + cursor)
            doff, dsz = unpack_at(e + "II", slice_bytes, cursor + 8, format=FMT, field="LC_CODE_SIGNATURE")
            code_sig = {
                "present": dsz > 0,
                "data_offset": doff,
                "data_size": dsz,
                "in_bounds": doff + dsz <= len(slice_bytes),
                "verified": None,
            }
        elif cmd == LC_RPATH:
            if cmdsize < 12:
                raise TargetFailure("malformed", "LC_RPATH cmdsize too small", format=FMT, field="LC_RPATH", offset=base + cursor)
            (str_off,) = unpack_at(e + "I", slice_bytes, cursor + 8, format=FMT, field="LC_RPATH")
            rpaths.append(_lc_string(slice_bytes, cursor, cmdsize, str_off))
        elif cmd in _DYLIB_CMD_KINDS or cmd == LC_ID_DYLIB:
            if cmdsize < 24:
                raise TargetFailure("malformed", "dylib load command cmdsize too small", format=FMT, field="dylib_command", offset=base + cursor)
            str_off, _ts, cur_ver, compat_ver = unpack_at(e + "IIII", slice_bytes, cursor + 8, format=FMT, field="dylib_command")
            entry = {
                "name": _lc_string(slice_bytes, cursor, cmdsize, str_off),
                "kind": "id" if cmd == LC_ID_DYLIB else _DYLIB_CMD_KINDS[cmd],
                "current_version": _fmt_macho_ver(cur_ver),
                "compatibility_version": _fmt_macho_ver(compat_ver),
            }
            if cmd == LC_ID_DYLIB:
                id_dylib = entry
            else:
                dylibs.append(entry)
        elif cmd == LC_SYMTAB:
            if cmdsize < 24:
                raise TargetFailure("malformed", "LC_SYMTAB cmdsize too small", format=FMT, field="LC_SYMTAB", offset=base + cursor)
            symoff, nsyms, stroff, strsize = unpack_at(e + "IIII", slice_bytes, cursor + 8, format=FMT, field="LC_SYMTAB")
            symbol_count = nsyms
            stride = 16 if bits == 64 else 12
            if symoff + nsyms * stride > len(slice_bytes) or stroff + strsize > len(slice_bytes):
                symbols_error = "LC_SYMTAB symbol or string table extends past slice"
            else:
                strtab = slice_bytes[stroff : stroff + strsize]
                n_read = min(nsyms, max_records)
                if nsyms > max_records:
                    symbols_truncated = True
                    symbols_omitted = nsyms - n_read
                sym_fmt = e + ("IBBHQ" if bits == 64 else "IBBHI")
                for si in range(n_read):
                    n_strx, n_type, n_sect, n_desc, n_val = unpack_at(sym_fmt, slice_bytes, symoff + si * stride, format=FMT, field="nlist")
                    if n_strx >= len(strtab):
                        sname = ""
                    else:
                        end_s = strtab.find(b"\x00", n_strx)
                        if end_s < 0:
                            end_s = len(strtab)
                        sname = strtab[n_strx:end_s].decode("utf-8", errors="replace")
                    symbols.append({
                        "name": sname,
                        "type": n_type,
                        "external": bool(n_type & _N_EXT),
                        "sect": n_sect,
                        "desc": n_desc,
                        "value": n_val,
                    })
        elif cmd in (LC_SEGMENT, LC_SEGMENT_64):
            is64 = cmd == LC_SEGMENT_64
            segname = slice_bytes[cursor + 8 : cursor + 24].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
            nsects_off = cursor + (64 if is64 else 48)
            (nsects,) = unpack_at(e + "I", slice_bytes, nsects_off, format=FMT, field="nsects")
            if nsects > max_records:
                raise BudgetExceededError("max_records", max_records, nsects)
            sec_base = cursor + (72 if is64 else 56)
            sec_stride = 80 if is64 else 68
            for si in range(nsects):
                soff = sec_base + si * sec_stride
                if soff + sec_stride > cursor + cmdsize:
                    raise TargetFailure("malformed", "section entry overflows LC_SEGMENT", format=FMT, field="section", offset=base + soff)
                sectname = slice_bytes[soff : soff + 16].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
                if is64:
                    _addr, sec_sz, file_off = unpack_at(e + "QQI", slice_bytes, soff + 32, format=FMT, field="section_64")
                else:
                    _addr, sec_sz, file_off = unpack_at(e + "III", slice_bytes, soff + 32, format=FMT, field="section_32")
                full_name = f"{segname}/{sectname}"
                in_bounds = file_off + sec_sz <= len(slice_bytes)
                blob = slice_bytes[file_off : file_off + sec_sz] if (sec_sz and in_bounds) else b""
                if sec_sz and in_bounds:
                    sections[full_name] = blob
                section_meta.append({
                    "name": full_name,
                    "offset": base + file_off,
                    "size": sec_sz,
                    "data": blob if in_bounds else None,
                    "reason": None if in_bounds else "section bytes extend past Mach-O slice",
                })
        cursor += cmdsize

    return {
        "class": bits,
        "cpu_type": CPU_TYPES.get(cputype, f"0x{cputype:x}"),
        "cpu_subtype": cpusubtype,
        "file_type": filetype,
        "pie": bool(flags & MH_PIE),
        "allow_stack_execution": bool(flags & MH_ALLOW_STACK_EXECUTION),
        "no_heap_execution": bool(flags & MH_NO_HEAP_EXECUTION),
        "nx": not bool(flags & MH_ALLOW_STACK_EXECUTION),
        "encrypted": encrypted,
        "cryptid": cryptid,
        "flags": f"0x{flags:08x}",
        "uuid": uuid_str,
        "id_dylib": id_dylib,
        "dylibs": dylibs,
        "rpaths": rpaths,
        "entry_point": entry_point,
        "code_signature": code_sig or {"present": False, "verified": None},
        "symbol_count": symbol_count,
        "symbols_truncated": symbols_truncated,
        "symbols_omitted": symbols_omitted,
        "symbols_error": symbols_error,
        "_symbols": symbols,
        "_sections": sections,
        "_section_meta": section_meta,
    }


def _fat_unaccounted_bytes(data_len: int, header_end: int, ranges: list[tuple[int, int, int]]) -> tuple[int, int | None]:
    """Measure bytes outside FAT header/table, declared slices, and expected alignment padding (#15534)."""
    if not ranges:
        rem = max(0, data_len - header_end)
        return rem, (header_end if rem > 0 else None)
    covered: list[tuple[int, int]] = [(0, header_end)]
    for f_off, f_sz, _align in ranges:
        covered.append((f_off, min(data_len, f_off + f_sz)))
    covered.sort()
    merged: list[list[int]] = []
    for s, e in covered:
        if not merged or s > merged[-1][1]:
            merged.append([s, e])
        else:
            merged[-1][1] = max(merged[-1][1], e)
    unaccounted = 0
    first_off: int | None = None
    cursor = 0
    for s, e in merged:
        if s > cursor:
            if first_off is None:
                first_off = cursor
            unaccounted += s - cursor
        cursor = max(cursor, e)
    if cursor < data_len:
        if first_off is None:
            first_off = cursor
        unaccounted += data_len - cursor
    return unaccounted, first_off


def parse_macho(data: bytes, max_records: int) -> dict[str, Any]:
    require_bytes(data, 0, 4, format=FMT, field="magic")
    magic_be = int.from_bytes(data[:4], "big")
    if magic_be in FAT_MAGICS:
        is_fat64 = magic_be in (FAT_MAGIC_64, FAT_CIGAM_64)
        (nfat,) = unpack_at(">I", data, 4, format=FMT, field="fat_header.nfat_arch")
        if nfat == 0 or nfat > max_records:
            if nfat > max_records:
                raise BudgetExceededError("max_records", max_records, nfat)
            raise TargetFailure("malformed", "universal Mach-O has 0 slices", format=FMT, field="nfat_arch")
        stride = 32 if is_fat64 else 20
        table_end = 8 + nfat * stride
        require_bytes(data, 8, nfat * stride, format=FMT, field="fat_arch_table")
        slices: list[dict[str, Any]] = []
        slice_errors: list[dict[str, Any]] = []
        slice_ranges: list[tuple[int, int, int]] = []
        for i in range(nfat):
            off = 8 + i * stride
            if is_fat64:
                _ct, _cs, f_off, f_sz, align, _res = unpack_at(">IIQQII", data, off, format=FMT, field=f"fat_arch_64[{i}]")
            else:
                _ct, _cs, f_off, f_sz, align = unpack_at(">IIIII", data, off, format=FMT, field=f"fat_arch[{i}]")
            if f_off > len(data):
                slice_errors.append({"slice_index": i, "failure_kind": "malformed", "reason": f"FAT slice {i} offset outside file"})
                continue
            if f_off + f_sz > len(data):
                slice_errors.append({
                    "slice_index": i,
                    "failure_kind": "truncated",
                    "reason": f"FAT slice {i} truncated",
                    "available_bytes": len(data) - f_off,
                    "required_bytes": f_sz,
                })
                slice_ranges.append((f_off, len(data) - f_off, align))
                continue
            slice_ranges.append((f_off, f_sz, align))
            try:
                slices.append(_parse_thin_slice(data, f_off, f_sz, max_records))
            except TargetFailure as exc:
                slice_errors.append({"slice_index": i, "failure_kind": exc.failure_kind, "reason": exc.reason})
        unaccounted, first_unacc = _fat_unaccounted_bytes(len(data), table_end, slice_ranges)
        return {
            "universal": True,
            "slice_count": len(slices),
            "declared_slice_count": nfat,
            "slices": slices,
            "slice_errors": slice_errors,
            "fat_unaccounted_bytes": unaccounted,
            "first_unaccounted_offset": first_unacc,
        }
    if is_macho_magic(data):
        sl = _parse_thin_slice(data, 0, len(data), max_records)
        return {
            "universal": False,
            "slice_count": 1,
            "declared_slice_count": 1,
            "slices": [sl],
            "slice_errors": [],
            "fat_unaccounted_bytes": 0,
            "first_unaccounted_offset": None,
        }
    raise TargetFailure("unrecognized", "missing Mach-O or FAT magic", format=FMT)


def section_bytes(parsed: dict[str, Any], seg_and_sect: str) -> tuple[str, bytes | None, str | None]:
    for sl in parsed.get("slices", []):
        secs = sl.get("_sections") or {}
        if seg_and_sect in secs:
            return "found", secs[seg_and_sect], None
    return "absent", None, None


def _strip_private_slice_keys(sl: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in sl.items() if not k.startswith("_")}


def hardening_facet(parsed: dict[str, Any]) -> dict[str, Any]:
    clean_slices = [_strip_private_slice_keys(sl) for sl in parsed["slices"]]
    any_encrypted = any(s["encrypted"] for s in clean_slices)
    all_pie = all(s["pie"] for s in clean_slices) if clean_slices else False
    all_nx = all(s["nx"] for s in clean_slices) if clean_slices else False
    slice_errors = parsed.get("slice_errors") or []
    unaccounted = int(parsed.get("fat_unaccounted_bytes") or 0)
    if slice_errors:
        cov = CoverageDeclaration(scope="container-entries", status="partial", truncated=True, omitted_count=len(slice_errors))
    elif unaccounted > 0:
        cov = CoverageDeclaration(scope="container-entries", status="unknown", truncated=False, omitted_count=0)
    else:
        cov = CoverageDeclaration.complete()
    data: dict[str, Any] = {
        "format": "macho",
        "universal": parsed["universal"],
        "slice_count": parsed["slice_count"],
        "declared_slice_count": parsed.get("declared_slice_count", parsed["slice_count"]),
        "pie": all_pie,
        "nx": all_nx,
        "any_encrypted": any_encrypted,
        "slices": clean_slices,
    }
    if slice_errors:
        data["slice_errors"] = slice_errors
    if unaccounted > 0:
        data["fat_unaccounted_bytes"] = unaccounted
        data["first_unaccounted_offset"] = parsed.get("first_unaccounted_offset")
    return make_facet("hardening", data, coverage=cov)


def load_commands_facet(parsed: dict[str, Any]) -> dict[str, Any]:
    """Summarize Mach-O dylibs, rpaths, UUID, entry point, code-signature bounds, and LC_SYMTAB symbols."""
    slice_summaries: list[dict[str, Any]] = []
    any_truncated = False
    omitted_total = 0
    errors = list(parsed.get("slice_errors") or [])
    for idx, sl in enumerate(parsed.get("slices") or []):
        syms = sl.get("_symbols") or []
        if sl.get("symbols_truncated"):
            any_truncated = True
            omitted_total += int(sl.get("symbols_omitted") or 0)
        if sl.get("symbols_error"):
            omitted_total += int(sl.get("symbol_count") or 0)
        slice_summaries.append({
            "slice_index": idx,
            "cpu_type": sl.get("cpu_type"),
            "uuid": sl.get("uuid"),
            "id_dylib": sl.get("id_dylib"),
            "dylibs": sl.get("dylibs") or [],
            "rpaths": sl.get("rpaths") or [],
            "entry_point": sl.get("entry_point"),
            "code_signature": sl.get("code_signature"),
            "symbol_count": sl.get("symbol_count", 0),
            "symbols_error": sl.get("symbols_error"),
            "symbols": syms,
        })
    total_items = sum(len(s["dylibs"]) + len(s["symbols"]) + (1 if s["uuid"] else 0) for s in slice_summaries)
    if errors or any_truncated or any(s["symbols_error"] for s in slice_summaries):
        cov = CoverageDeclaration(
            scope="container-entries",
            status="partial",
            truncated=any_truncated or bool(errors),
            omitted_count=omitted_total + len(errors),
        )
    else:
        cov = CoverageDeclaration.complete()
    return make_facet(
        "macho_load_commands",
        {
            "universal": parsed.get("universal", False),
            "slice_count": len(slice_summaries),
            "slices": slice_summaries,
            "limitations": [
                "LC_CODE_SIGNATURE records offset/size/bounds only; cryptographic trust is never verified",
            ],
        },
        coverage=cov,
        item_count=total_items,
    )
