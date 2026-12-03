"""Passive native unwind / function-boundary extractors: ELF .eh_frame, PE .pdata, Mach-O LC_FUNCTION_STARTS."""

from __future__ import annotations

import struct
from typing import Any

from ._bin_elf import ET_REL, PT_DYNAMIC, PT_LOAD, parse_elf, section_blob, section_bytes as elf_section_bytes
from ._bin_pe import DIR_EXCEPTION, PE_MACHINES, parse_pe, rva_to_offset
from .envelope import CoverageDeclaration, FacetAvailability, make_facet, make_signature
from .io_guard import TargetFailure, unpack_at

PT_GNU_EH_FRAME = 0x6474E550
DT_PLTGOT = 3

# DW_EH_PE_* format lower 4 bits
DW_EH_PE_OMIT = 0xFF
DW_EH_PE_ABSPTR = 0x00
DW_EH_PE_ULEB128 = 0x01
DW_EH_PE_UDATA2 = 0x02
DW_EH_PE_UDATA4 = 0x03
DW_EH_PE_UDATA8 = 0x04
DW_EH_PE_SLEB128 = 0x09
DW_EH_PE_SDATA2 = 0x0A
DW_EH_PE_SDATA4 = 0x0B
DW_EH_PE_SDATA8 = 0x0C

# DW_EH_PE_* application upper 4 bits
DW_EH_PE_PCREL = 0x10
DW_EH_PE_TEXTREL = 0x20
DW_EH_PE_DATAREL = 0x30
DW_EH_PE_FUNCREL = 0x40
DW_EH_PE_INDIRECT = 0x80

LC_FUNCTION_STARTS = 0x26
LC_SEGMENT = 0x1
LC_SEGMENT_64 = 0x19


def _uleb128(data: bytes, pos: int, limit: int) -> tuple[int | None, int]:
    res = 0
    shift = 0
    count = 0
    while pos < limit and count < 10:
        b = data[pos]
        pos += 1
        count += 1
        if count == 10 and (b > 1):
            return None, pos
        res |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            return res, pos
        shift += 7
    return None, pos


def _sleb128(data: bytes, pos: int, limit: int) -> tuple[int | None, int]:
    res = 0
    shift = 0
    count = 0
    b = 0
    while pos < limit and count < 10:
        b = data[pos]
        pos += 1
        count += 1
        res |= (b & 0x7F) << shift
        shift += 7
        if (b & 0x80) == 0:
            if shift < 64 and (b & 0x40):
                res |= -(1 << shift)
            elif shift >= 64:
                # 64-bit sign check
                if b & 0x40:
                    res -= 1 << shift
                res = ((res + (1 << 63)) % (1 << 64)) - (1 << 63)
            return res, pos
    return None, pos


def _decode_eh_ptr(
    blob: bytes,
    pos: int,
    limit: int,
    enc: int,
    *,
    endian: str,
    addr_size: int,
    section_vaddr: int,
    datarel_base: int | None,
    pcrel_override: int | None = None,
) -> tuple[int | None, int]:
    if enc == DW_EH_PE_OMIT:
        return None, pos
    fmt = enc & 0x0F
    app = enc & 0x70
    if fmt == DW_EH_PE_ULEB128:
        raw, nxt = _uleb128(blob, pos, limit)
    elif fmt == DW_EH_PE_SLEB128:
        raw, nxt = _sleb128(blob, pos, limit)
    elif fmt == DW_EH_PE_UDATA2:
        if pos + 2 > limit:
            return None, limit
        raw, nxt = struct.unpack_from(endian + "H", blob, pos)[0], pos + 2
    elif fmt == DW_EH_PE_SDATA2:
        if pos + 2 > limit:
            return None, limit
        raw, nxt = struct.unpack_from(endian + "h", blob, pos)[0], pos + 2
    elif fmt == DW_EH_PE_UDATA4:
        if pos + 4 > limit:
            return None, limit
        raw, nxt = struct.unpack_from(endian + "I", blob, pos)[0], pos + 4
    elif fmt == DW_EH_PE_SDATA4:
        if pos + 4 > limit:
            return None, limit
        raw, nxt = struct.unpack_from(endian + "i", blob, pos)[0], pos + 4
    elif fmt == DW_EH_PE_UDATA8:
        if pos + 8 > limit:
            return None, limit
        raw, nxt = struct.unpack_from(endian + "Q", blob, pos)[0], pos + 8
    elif fmt == DW_EH_PE_SDATA8:
        if pos + 8 > limit:
            return None, limit
        raw, nxt = struct.unpack_from(endian + "q", blob, pos)[0], pos + 8
    elif fmt == DW_EH_PE_ABSPTR:
        if pos + addr_size > limit:
            return None, limit
        raw = int.from_bytes(blob[pos : pos + addr_size], "little" if endian == "<" else "big")
        nxt = pos + addr_size
    else:
        return None, limit

    if raw is None:
        return None, nxt
    if enc & DW_EH_PE_INDIRECT:
        # Never dereference indirect pointer targets blindly in static mode
        return None, nxt
    if app == 0:
        return raw, nxt
    if app == DW_EH_PE_PCREL:
        pc_at_field = pcrel_override if pcrel_override is not None else (section_vaddr + pos)
        return pc_at_field + raw, nxt
    if app == DW_EH_PE_DATAREL:
        if datarel_base is None:
            return None, nxt
        return datarel_base + raw, nxt
    return None, nxt


def _find_got_base(img: Any) -> tuple[int | None, str | None]:
    dyn_seg = next((s for s in img.segments if s["type"] == PT_DYNAMIC), None)
    if dyn_seg:
        entsize = 16 if img.bits == 64 else 8
        fmt = img.endian + ("QQ" if img.bits == 64 else "II")
        off, fsz = dyn_seg["offset"], dyn_seg["filesz"]
        for i in range(min(fsz // entsize, 4096)):
            if off + (i + 1) * entsize > len(img.data):
                break
            tag, val = struct.unpack_from(fmt, img.data, off + i * entsize)
            if tag == 0:
                break
            if tag == DT_PLTGOT and val:
                return val, "DT_PLTGOT"
    for sname in (".got.plt", ".got"):
        for s in img.sections:
            if s["name"] == sname and s["addr"]:
                return s["addr"], sname
    return None, None


def extract_elf_unwind(data: bytes, *, max_ranges: int = 10_000) -> dict[str, Any]:
    """Parse ELF .eh_frame & .eh_frame_hdr into sorted function unwind ranges + agreement status."""
    img = parse_elf(data, max_ranges)
    endian = img.endian
    addr_size = 8 if img.bits == 64 else 4
    got_base, got_src = _find_got_base(img)
    limitations: list[str] = []
    if got_src:
        limitations.append(f"DW_EH_PE_datarel resolved via {got_src} (0x{got_base:x})")

    eh_sec = next((s for s in img.sections if s["name"] == ".eh_frame"), None)
    hdr_sec = next((s for s in img.sections if s["name"] == ".eh_frame_hdr"), None)
    eh_phdr = next((p for p in img.segments if p["type"] == PT_GNU_EH_FRAME), None)

    eh_hdr_info: dict[str, Any] = {"status": "absent"}
    table_entries: list[tuple[int, int]] = []
    eh_frame_ptr_from_hdr: int | None = None

    # Parse .eh_frame_hdr if available
    hdr_blob: bytes | None = None
    hdr_vaddr = 0
    if hdr_sec is not None and hdr_sec["type"] != 8:  # != SHT_NOBITS
        if hdr_sec["offset"] + hdr_sec["size"] <= len(img.data):
            hdr_blob = section_blob(img, hdr_sec)
            hdr_vaddr = hdr_sec["addr"]
            eh_hdr_info["source"] = "section"
        else:
            eh_hdr_info["status"] = "incomplete"
            limitations.append(".eh_frame_hdr extends beyond file size")
    elif eh_phdr is not None and eh_phdr["offset"] + eh_phdr["filesz"] <= len(img.data):
        hdr_blob = img.data[eh_phdr["offset"] : eh_phdr["offset"] + eh_phdr["filesz"]]
        hdr_vaddr = eh_phdr["vaddr"]
        eh_hdr_info["source"] = "program"

    if hdr_blob is not None and len(hdr_blob) >= 4:
        ver, ptr_enc, cnt_enc, tbl_enc = hdr_blob[0], hdr_blob[1], hdr_blob[2], hdr_blob[3]
        eh_hdr_info["version"] = ver
        eh_hdr_info["encodings"] = {
            "eh_frame_ptr": f"0x{ptr_enc:02x}",
            "fde_count": f"0x{cnt_enc:02x}",
            "table": f"0x{tbl_enc:02x}",
        }
        cur = 4
        eh_frame_ptr_from_hdr, cur = _decode_eh_ptr(
            hdr_blob, cur, len(hdr_blob), ptr_enc, endian=endian, addr_size=addr_size, section_vaddr=hdr_vaddr, datarel_base=hdr_vaddr
        )
        eh_hdr_info["eh_frame_ptr"] = f"0x{eh_frame_ptr_from_hdr:x}" if eh_frame_ptr_from_hdr is not None else None
        fde_count, cur = _decode_eh_ptr(
            hdr_blob, cur, len(hdr_blob), cnt_enc, endian=endian, addr_size=addr_size, section_vaddr=hdr_vaddr, datarel_base=hdr_vaddr
        )
        if cnt_enc == DW_EH_PE_OMIT:
            fde_count = None
        elif fde_count is not None and fde_count > 0xFFFFFFFF:
            fde_count = None
            eh_hdr_info["status"] = "incomplete"
        eh_hdr_info["fde_count"] = fde_count
        if eh_hdr_info.get("status") != "incomplete":
            eh_hdr_info["status"] = "present"
        if fde_count and tbl_enc != DW_EH_PE_OMIT:
            cap_rows = min(int(fde_count), max_ranges)
            for _ in range(cap_rows):
                loc, ncur = _decode_eh_ptr(
                    hdr_blob, cur, len(hdr_blob), tbl_enc, endian=endian, addr_size=addr_size, section_vaddr=hdr_vaddr, datarel_base=hdr_vaddr
                )
                fde_p, cur = _decode_eh_ptr(
                    hdr_blob, ncur, len(hdr_blob), tbl_enc, endian=endian, addr_size=addr_size, section_vaddr=hdr_vaddr, datarel_base=hdr_vaddr
                )
                if loc is None or fde_p is None:
                    eh_hdr_info["status"] = "incomplete"
                    break
                table_entries.append((loc, fde_p))
            if int(fde_count) > cap_rows:
                eh_hdr_info["status"] = "incomplete"
                limitations.append(f".eh_frame_hdr search table truncated at max_ranges={max_ranges}")
        eh_hdr_info["table_entries"] = len(table_entries)

    # Locate .eh_frame bytes
    if eh_sec is None:
        return {
            "container": "elf",
            "eh_frame": {"status": "absent"},
            "eh_frame_hdr": eh_hdr_info,
            "eh_frame_hdr_agreement": "unavailable",
            "ranges": [],
            "limitations": limitations,
        }
    if eh_sec["type"] == 8 or eh_sec["offset"] > len(img.data):
        return {
            "container": "elf",
            "eh_frame": {"status": "incomplete", "location": None},
            "eh_frame_hdr": eh_hdr_info,
            "eh_frame_hdr_agreement": "unavailable",
            "ranges": [],
            "limitations": limitations + [".eh_frame is SHT_NOBITS or outside file"],
        }

    eh_off = eh_sec["offset"]
    avail = min(eh_sec["size"], len(img.data) - eh_off)
    eh_incomplete = avail < eh_sec["size"]
    eh_blob = img.data[eh_off : eh_off + avail]
    eh_vaddr = eh_sec["addr"]

    # Walk CIE and FDE records
    cie_by_off: dict[int, int] = {}  # record_offset -> FDE pointer encoding
    ranges: list[dict[str, Any]] = []
    pos = 0
    partial = eh_incomplete
    while pos + 4 <= len(eh_blob):
        rec_off = pos
        len32 = struct.unpack_from(endian + "I", eh_blob, pos)[0]
        if len32 == 0:
            break  # CIE/FDE terminator
        if len32 == 0xFFFFFFFF:
            if pos + 12 > len(eh_blob):
                partial = True
                break
            rec_len = struct.unpack_from(endian + "Q", eh_blob, pos + 4)[0]
            hdr_body = pos + 12
        else:
            rec_len = len32
            hdr_body = pos + 4
        rec_end = hdr_body + rec_len
        if rec_end > len(eh_blob) or hdr_body + 4 > rec_end:
            partial = True
            break

        cie_id = struct.unpack_from(endian + "I", eh_blob, hdr_body)[0]
        cur = hdr_body + 4
        if cie_id == 0:
            # CIE
            if cur >= rec_end:
                partial = True
                pos = rec_end
                continue
            _ver = eh_blob[cur]
            cur += 1
            nul = eh_blob.find(b"\x00", cur, rec_end)
            if nul < 0:
                partial = True
                pos = rec_end
                continue
            aug = eh_blob[cur:nul].decode("ascii", errors="replace")
            cur = nul + 1
            _code_align, cur = _uleb128(eh_blob, cur, rec_end)
            _data_align, cur = _sleb128(eh_blob, cur, rec_end)
            if _ver == 1:
                cur += 1
            else:
                _, cur = _uleb128(eh_blob, cur, rec_end)
            fde_enc = DW_EH_PE_ABSPTR
            if "z" in aug:
                aug_len, cur = _uleb128(eh_blob, cur, rec_end)
                if aug_len is None or cur + aug_len > rec_end:
                    partial = True
                    pos = rec_end
                    continue
                aug_end = cur + aug_len
                for ch in aug[1:]:
                    if cur >= aug_end:
                        break
                    if ch == "R":
                        fde_enc = eh_blob[cur]
                        cur += 1
                    elif ch == "L":
                        cur += 1
                    elif ch == "P":
                        p_enc = eh_blob[cur]
                        cur += 1
                        _, cur = _decode_eh_ptr(
                            eh_blob, cur, aug_end, p_enc, endian=endian, addr_size=addr_size, section_vaddr=eh_vaddr, datarel_base=got_base
                        )
            cie_by_off[rec_off] = fde_enc
        else:
            # FDE: cie_id is back-offset from hdr_body
            cie_off = hdr_body - cie_id
            fde_enc = cie_by_off.get(cie_off, DW_EH_PE_ABSPTR)
            pc_begin, ncur = _decode_eh_ptr(
                eh_blob, cur, rec_end, fde_enc, endian=endian, addr_size=addr_size, section_vaddr=eh_vaddr, datarel_base=got_base
            )
            pc_range, _ = _decode_eh_ptr(
                eh_blob, ncur, rec_end, fde_enc & 0x0F, endian=endian, addr_size=addr_size, section_vaddr=eh_vaddr, datarel_base=got_base
            )
            if pc_begin is None or pc_range is None or pc_range < 0:
                partial = True
                limitations.append(f"Omitted unresolved or negative FDE at .eh_frame+0x{rec_off:x}")
            elif len(ranges) < max_ranges:
                ranges.append({
                    "start": pc_begin,
                    "start_hex": f"0x{pc_begin:x}",
                    "size": pc_range,
                    "end_hex": f"0x{pc_begin + pc_range:x}",
                    "fde_vaddr": eh_vaddr + rec_off,
                })
            else:
                partial = True
        pos = rec_end

    agreement = "unavailable"
    if eh_hdr_info.get("status") == "present" and table_entries and not partial:
        sorted_fdes = sorted((r["start"], r["fde_vaddr"]) for r in ranges)
        sorted_tbl = sorted(table_entries)
        agreement = "agree" if sorted_fdes == sorted_tbl else "disagree"

    return {
        "container": "elf",
        "eh_frame": {
            "status": "incomplete" if eh_incomplete else "present",
            "source": "section",
            "location": {"offset": eh_off, "size": avail},
            "vaddr": f"0x{eh_vaddr:x}",
        },
        "eh_frame_hdr": eh_hdr_info,
        "eh_frame_hdr_agreement": agreement,
        "range_count": len(ranges),
        "ranges": ranges,
        "partial": partial,
        "limitations": limitations,
    }


def extract_pe_unwind(data: bytes, *, max_ranges: int = 10_000) -> dict[str, Any]:
    """Parse PE .pdata RUNTIME_FUNCTION + UNWIND_INFO exception directory."""
    img = parse_pe(data, max_ranges)
    if DIR_EXCEPTION >= len(img.data_dirs):
        return {"container": "pe", "status": "absent", "ranges": [], "limitations": []}
    exc_rva, exc_sz = img.data_dirs[DIR_EXCEPTION]
    if not exc_rva or not exc_sz:
        return {"container": "pe", "status": "absent", "ranges": [], "limitations": []}
    exc_off = rva_to_offset(img, exc_rva)
    if exc_off is None:
        return {"container": "pe", "status": "unknown", "ranges": [], "limitations": ["Exception directory RVA outside sections"]}

    mach = PE_MACHINES.get(img.machine, f"0x{img.machine:x}")
    stride = 8 if img.machine == 0xAA64 else 12
    avail_count = max(0, min(exc_sz, len(img.data) - exc_off) // stride)
    ranges: list[dict[str, Any]] = []
    partial = (avail_count * stride < exc_sz) or (avail_count > max_ranges)
    for i in range(min(avail_count, max_ranges)):
        off = exc_off + i * stride
        if stride == 8:
            begin_rva, unwind_word = struct.unpack_from("<II", img.data, off)
            ranges.append({
                "begin_rva": f"0x{begin_rva:x}",
                "end_rva": None,
                "unwind_data": f"0x{unwind_word:x}",
                "flag_packed": bool(unwind_word & 0x3),
            })
        else:
            begin_rva, end_rva, unwind_rva = struct.unpack_from("<III", img.data, off)
            u_info: dict[str, Any] | None = None
            u_off = rva_to_offset(img, unwind_rva)
            if u_off is not None and u_off + 4 <= len(img.data):
                ver_flags, prolog_sz, cnt_codes, frame_reg = img.data[u_off : u_off + 4]
                u_info = {
                    "version": ver_flags & 0x7,
                    "flags": ver_flags >> 3,
                    "prolog_size": prolog_sz,
                    "unwind_codes": cnt_codes,
                    "has_handler": bool((ver_flags >> 3) & 0x3),
                }
            ranges.append({
                "begin_rva": f"0x{begin_rva:x}",
                "end_rva": f"0x{end_rva:x}",
                "size": max(0, end_rva - begin_rva),
                "unwind_info_rva": f"0x{unwind_rva:x}",
                "unwind_info": u_info,
            })

    return {
        "container": "pe",
        "machine": mach,
        "status": "incomplete" if partial else "present",
        "range_count": len(ranges),
        "ranges": ranges,
        "partial": partial,
        "limitations": ["Truncated or capped at max_ranges"] if partial else [],
    }


def _macho_slice_fn_starts(slice_bytes: bytes, base_off: int, max_records: int) -> dict[str, Any]:
    magic_be = int.from_bytes(slice_bytes[:4], "big")
    e = ">" if magic_be in (0xFEEDFACE, 0xFEEDFACF) else "<"
    bits = 64 if magic_be in (0xFEEDFACF, 0xCFFAEDFE) else 32
    hdr_sz = 32 if bits == 64 else 28
    cputype, _sub, _ft, ncmds, sizeofcmds = struct.unpack_from(e + "IIIII", slice_bytes, 4)

    text_vmaddr = 0
    fn_dataoff = None
    fn_datasz = 0
    cursor = hdr_sz
    limit = min(len(slice_bytes), hdr_sz + sizeofcmds)
    for _ in range(ncmds):
        if cursor + 8 > limit:
            break
        cmd, cmdsize = struct.unpack_from(e + "II", slice_bytes, cursor)
        if cmdsize < 8:
            break
        if cmd in (LC_SEGMENT, LC_SEGMENT_64) and cursor + (32 if cmd == LC_SEGMENT_64 else 28) <= limit:
            segname = slice_bytes[cursor + 8 : cursor + 24].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
            if segname == "__TEXT":
                text_vmaddr = struct.unpack_from(e + ("Q" if cmd == LC_SEGMENT_64 else "I"), slice_bytes, cursor + 24)[0]
        elif cmd == LC_FUNCTION_STARTS and cmdsize >= 16:
            fn_dataoff, fn_datasz = struct.unpack_from(e + "II", slice_bytes, cursor + 8)
        cursor += cmdsize

    if fn_dataoff is None:
        return {"slice_offset": base_off, "bits": bits, "status": "absent", "starts": []}
    if fn_dataoff + fn_datasz > len(slice_bytes):
        return {"slice_offset": base_off, "bits": bits, "status": "incomplete", "starts": []}

    blob = slice_bytes[fn_dataoff : fn_dataoff + fn_datasz]
    pos = 0
    addr = text_vmaddr
    starts: list[dict[str, Any]] = []
    partial = False
    while pos < len(blob):
        delta, pos = _uleb128(blob, pos, len(blob))
        if delta is None or delta == 0:
            break
        addr += delta
        if len(starts) < max_records:
            starts.append({"address": addr, "address_hex": f"0x{addr:x}"})
        else:
            partial = True
            break
    return {
        "slice_offset": base_off,
        "bits": bits,
        "text_vmaddr": f"0x{text_vmaddr:x}",
        "status": "incomplete" if partial else "present",
        "start_count": len(starts),
        "starts": starts,
        "partial": partial,
    }


def extract_macho_function_starts(data: bytes, *, max_ranges: int = 10_000) -> dict[str, Any]:
    """Decode LC_FUNCTION_STARTS across thin or universal FAT Mach-O slices."""
    if len(data) < 4:
        raise TargetFailure("truncated", "Mach-O file too short", format="macho")
    magic_be = int.from_bytes(data[:4], "big")
    slices: list[dict[str, Any]] = []
    if magic_be in (0xCAFEBABE, 0xBEBAFECA, 0xCAFEBABF, 0xBFBAFECA):
        is64_fat = magic_be in (0xCAFEBABF, 0xBFBAFECA)
        e_fat = ">" if magic_be in (0xCAFEBABE, 0xCAFEBABF) else "<"
        nfat = struct.unpack_from(e_fat + "I", data, 4)[0]
        stride = 24 if is64_fat else 20
        for i in range(min(nfat, 64)):
            off = 8 + i * stride
            if off + stride > len(data):
                break
            if is64_fat:
                _, _, s_off, s_sz, _ = struct.unpack_from(e_fat + "IIQQI", data, off)
            else:
                _, _, s_off, s_sz, _ = struct.unpack_from(e_fat + "IIIII", data, off)
            if s_off + s_sz <= len(data):
                slices.append(_macho_slice_fn_starts(data[s_off : s_off + s_sz], s_off, max_ranges))
    else:
        slices.append(_macho_slice_fn_starts(data, 0, max_ranges))
    return {"container": "macho", "slice_count": len(slices), "slices": slices}
