"""Passive DWARF v2-v5 Compilation Unit (CU) & root DIE header extractor for ELF/PE/Mach-O."""

from __future__ import annotations

import struct
import zlib
from typing import Any

from ._bin_elf import parse_elf, section_bytes as elf_section_bytes
from ._bin_macho import is_macho_magic, parse_macho, section_bytes as macho_section_bytes
from ._bin_pe import parse_pe, section_bytes as pe_section_bytes
from .envelope import CoverageDeclaration, FacetAvailability, make_facet, make_signature
from .io_guard import TargetFailure

_DW_TAG_COMPILE_UNIT = 0x11
_DW_ATTR_NAMES = {
    0x03: "name",
    0x10: "stmt_list",
    0x11: "low_pc",
    0x12: "high_pc",
    0x13: "language",
    0x1B: "comp_dir",
    0x25: "producer",
}

_DW_LANGUAGES = {
    0x0001: "C89",
    0x0002: "C",
    0x0004: "C_plus_plus",
    0x000C: "C99",
    0x0013: "Python",
    0x0016: "Go",
    0x001C: "Rust",
    0x001D: "C11",
    0x001E: "Swift",
    0x0021: "C_plus_plus_14",
    0x0022: "C_plus_plus_17",
    0x002A: "C_plus_plus_20",
}

SHF_COMPRESSED = 0x800


def _uleb128(data: bytes, pos: int, limit: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while pos < limit:
        b = data[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            return result, pos
        shift += 7
        if shift > 63:
            raise TargetFailure("malformed", "ULEB128 overflow in DWARF", format="dwarf", offset=pos)
    raise TargetFailure("truncated", "Truncated ULEB128 in DWARF", format="dwarf", offset=pos)


def _sleb128(data: bytes, pos: int, limit: int) -> tuple[int, int]:
    result = 0
    shift = 0
    b = 0
    while pos < limit:
        b = data[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        shift += 7
        if (b & 0x80) == 0:
            if shift < 64 and (b & 0x40):
                result |= -(1 << shift)
            return result, pos
        if shift > 63:
            raise TargetFailure("malformed", "SLEB128 overflow in DWARF", format="dwarf", offset=pos)
    raise TargetFailure("truncated", "Truncated SLEB128 in DWARF", format="dwarf", offset=pos)


def _decompress_dwarf_section(raw: bytes, *, is_zdebug: bool, elf_compressed: bool, is_64: bool, endian: str, cap: int) -> bytes:
    if is_zdebug:
        if len(raw) < 12 or raw[:4] != b"ZLIB":
            raise TargetFailure("malformed", "Invalid .zdebug_ section prefix (expected ZLIB)", format="dwarf")
        uncompressed_size = struct.unpack_from(">Q", raw, 4)[0]
        if uncompressed_size > cap:
            raise TargetFailure("malformed", f"DWARF zdebug size {uncompressed_size} exceeds cap {cap}", format="dwarf")
        decomp = zlib.decompressobj()
        out = decomp.decompress(raw[12:], cap + 1)
        if len(out) > cap:
            raise TargetFailure("malformed", f"DWARF decompressed output exceeds cap {cap}", format="dwarf")
        return out + decomp.flush()
    if elf_compressed:
        hdr_fmt = f"{endian}IIQ" if is_64 else f"{endian}III"
        hdr_sz = struct.calcsize(hdr_fmt)
        if len(raw) < hdr_sz:
            raise TargetFailure("truncated", "Truncated ELF SHF_COMPRESSED header", format="dwarf")
        ch_type, ch_size = (struct.unpack_from(hdr_fmt, raw, 0)[0], struct.unpack_from(hdr_fmt, raw, 0)[1] if not is_64 else struct.unpack_from(hdr_fmt, raw, 0)[1])
        # Wait: Elf64_Chdr is (ch_type:4, ch_reserved:4, ch_size:8, ch_addralign:8)
        if is_64:
            if len(raw) < 24:
                raise TargetFailure("truncated", "Truncated Elf64_Chdr header", format="dwarf")
            ch_type, _resv, ch_size, _align = struct.unpack_from(f"{endian}IIQQ", raw, 0)
            payload_off = 24
        else:
            if len(raw) < 12:
                raise TargetFailure("truncated", "Truncated Elf32_Chdr header", format="dwarf")
            ch_type, ch_size, _align = struct.unpack_from(f"{endian}III", raw, 0)
            payload_off = 12
        if ch_type != 1:
            raise TargetFailure("unsupported", f"Unsupported ELF compression type {ch_type}", format="dwarf")
        if ch_size > cap:
            raise TargetFailure("malformed", f"DWARF compressed section size {ch_size} exceeds cap {cap}", format="dwarf")
        decomp = zlib.decompressobj()
        out = decomp.decompress(raw[payload_off:], cap + 1)
        if len(out) > cap:
            raise TargetFailure("malformed", f"DWARF decompressed output exceeds cap {cap}", format="dwarf")
        return out + decomp.flush()
    return raw


def _extract_sections(data: bytes, max_records: int, cap: int) -> tuple[str, str, dict[str, bytes], str | None]:
    """Return (container_kind, endian, sections_dict, debuglink_name)."""
    if len(data) >= 4 and data[:4] == b"\x7fELF":
        img = parse_elf(data, max_records)
        sec_map = {s["name"]: s for s in img.sections}
        is_64 = img.bits == 64
        out: dict[str, bytes] = {}
        cum_decomp = 0
        for base_name in ("debug_info", "debug_abbrev", "debug_str", "debug_line_str"):
            dot_name = f".{base_name}"
            z_name = f".z{base_name}"
            state, raw, _reason = elf_section_bytes(img, dot_name)
            is_z = False
            sec_meta = sec_map.get(dot_name)
            if state != "found":
                state, raw, _reason = elf_section_bytes(img, z_name)
                is_z = True
                sec_meta = sec_map.get(z_name)
            if state == "found" and raw is not None:
                elf_comp = bool(sec_meta and (sec_meta.get("flags", 0) & SHF_COMPRESSED))
                inflated = _decompress_dwarf_section(
                    raw, is_zdebug=is_z, elf_compressed=elf_comp, is_64=is_64, endian=img.endian, cap=cap - cum_decomp
                )
                cum_decomp += len(inflated)
                out[base_name] = inflated
        dbg_link: str | None = None
        st_dl, raw_dl, _ = elf_section_bytes(img, ".gnu_debuglink")
        if st_dl == "found" and raw_dl:
            nul = raw_dl.find(b"\x00")
            if nul > 0:
                dbg_link = raw_dl[:nul].decode("utf-8", errors="replace")
        return "elf", img.endian, out, dbg_link

    if len(data) >= 2 and data[:2] == b"MZ":
        img = parse_pe(data, max_records)
        out = {}
        for base_name in ("debug_info", "debug_abbrev", "debug_str", "debug_line_str"):
            st, raw, _ = pe_section_bytes(img, f".{base_name}")
            if st == "found" and raw is not None:
                out[base_name] = raw
        return "pe", "<", out, None

    if is_macho_magic(data):
        parsed = parse_macho(data, max_records)
        endian = "<"
        if parsed.get("slices"):
            endian = parsed["slices"][0].get("endian", "<")
        out = {}
        for base_name in ("debug_info", "debug_abbrev", "debug_str", "debug_line_str"):
            st, raw, _ = macho_section_bytes(parsed, f"__DWARF/__{base_name}")
            if st == "found" and raw is not None:
                out[base_name] = raw
        return "macho", endian, out, None

    raise TargetFailure("unrecognized", "DWARF inspection supports ELF, PE, and Mach-O containers", format="dwarf")


def _parse_abbrev_table(abbrev_blob: bytes, offset: int) -> dict[int, tuple[int, bool, list[tuple[int, int, int | None]]]]:
    if offset < 0 or offset >= len(abbrev_blob):
        return {}
    table: dict[int, tuple[int, bool, list[tuple[int, int, int | None]]]] = {}
    pos = offset
    limit = len(abbrev_blob)
    while pos < limit and len(table) < 4096:
        code, pos = _uleb128(abbrev_blob, pos, limit)
        if code == 0:
            break
        tag, pos = _uleb128(abbrev_blob, pos, limit)
        if pos >= limit:
            break
        has_children = abbrev_blob[pos] != 0
        pos += 1
        attrs: list[tuple[int, int, int | None]] = []
        while pos < limit:
            attr_name, pos = _uleb128(abbrev_blob, pos, limit)
            attr_form, pos = _uleb128(abbrev_blob, pos, limit)
            if attr_name == 0 and attr_form == 0:
                break
            implicit_val = None
            if attr_form == 0x21:  # DW_FORM_implicit_const
                implicit_val, pos = _sleb128(abbrev_blob, pos, limit)
            attrs.append((attr_name, attr_form, implicit_val))
        table[code] = (tag, has_children, attrs)
        if code == 1 and tag == _DW_TAG_COMPILE_UNIT:
            # Usually root DIE is abbrev 1, keep scanning up to small cap just in case
            pass
    return table


def _read_cstr_at(blob: bytes, off: int) -> str | None:
    if off < 0 or off >= len(blob):
        return None
    end = blob.find(b"\x00", off)
    if end < 0:
        end = min(len(blob), off + 1024)
    return blob[off:end].decode("utf-8", errors="replace")


def _read_attr_value(
    info: bytes,
    pos: int,
    limit: int,
    form: int,
    implicit_val: int | None,
    *,
    endian: str,
    dwarf64: bool,
    addr_size: int,
    dbg_str: bytes,
    dbg_line_str: bytes,
) -> tuple[Any, int]:
    off_sz = 8 if dwarf64 else 4
    off_fmt = f"{endian}Q" if dwarf64 else f"{endian}I"
    if form == 0x08:  # DW_FORM_string
        nul = info.find(b"\x00", pos, limit)
        if nul < 0:
            raise TargetFailure("truncated", "Unterminated DW_FORM_string", format="dwarf", offset=pos)
        return info[pos:nul].decode("utf-8", errors="replace"), nul + 1
    if form == 0x0E:  # DW_FORM_strp
        str_off = struct.unpack_from(off_fmt, info, pos)[0]
        return _read_cstr_at(dbg_str, str_off), pos + off_sz
    if form == 0x1F:  # DW_FORM_line_strp
        str_off = struct.unpack_from(off_fmt, info, pos)[0]
        return _read_cstr_at(dbg_line_str, str_off), pos + off_sz
    if form == 0x01:  # DW_FORM_addr
        val = int.from_bytes(info[pos : pos + addr_size], "little" if endian == "<" else "big")
        return f"0x{val:x}", pos + addr_size
    if form == 0x0B:  # DW_FORM_data1
        return info[pos], pos + 1
    if form == 0x05:  # DW_FORM_data2
        return struct.unpack_from(f"{endian}H", info, pos)[0], pos + 2
    if form == 0x06:  # DW_FORM_data4
        return struct.unpack_from(f"{endian}I", info, pos)[0], pos + 4
    if form == 0x07:  # DW_FORM_data8
        return struct.unpack_from(f"{endian}Q", info, pos)[0], pos + 8
    if form == 0x0F:  # DW_FORM_udata
        return _uleb128(info, pos, limit)
    if form == 0x0D:  # DW_FORM_sdata
        return _sleb128(info, pos, limit)
    if form == 0x17:  # DW_FORM_sec_offset
        return struct.unpack_from(off_fmt, info, pos)[0], pos + off_sz
    if form == 0x0C:  # DW_FORM_flag
        return bool(info[pos]), pos + 1
    if form == 0x19:  # DW_FORM_flag_present
        return True, pos
    if form == 0x21:  # DW_FORM_implicit_const
        return implicit_val, pos
    if form == 0x0A:  # DW_FORM_block1
        n = info[pos]
        return None, pos + 1 + n
    if form == 0x03:  # DW_FORM_block2
        n = struct.unpack_from(f"{endian}H", info, pos)[0]
        return None, pos + 2 + n
    if form == 0x04:  # DW_FORM_block4
        n = struct.unpack_from(f"{endian}I", info, pos)[0]
        return None, pos + 4 + n
    if form in (0x09, 0x18):  # DW_FORM_block, DW_FORM_exprloc
        n, nxt = _uleb128(info, pos, limit)
        return None, nxt + n
    if form in (0x1A, 0x1B, 0x23, 0x25, 0x26):  # strx* / addrx* indexed forms (ULEB128 index)
        idx, nxt = _uleb128(info, pos, limit)
        return f"idx:{idx}", nxt
    # Unknown form: abort reading further attributes for this CU
    return "__UNSUPPORTED_FORM__", limit


def inspect_dwarf_bytes(data: bytes, *, max_records: int = 10_000, cap: int = 16 * 1024 * 1024) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse DWARF v2-v5 compile units from ELF, PE, or Mach-O bytes."""
    container, endian, sections, debuglink = _extract_sections(data, max_records, cap)
    dbg_info = sections.get("debug_info")
    dbg_abbrev = sections.get("debug_abbrev", b"")
    dbg_str = sections.get("debug_str", b"")
    dbg_line_str = sections.get("debug_line_str", b"")

    if not dbg_info:
        reason = "No .debug_info section found"
        if debuglink:
            reason += f" (.gnu_debuglink points to {debuglink!r})"
        facets = [
            make_facet("dwarf_summary", {"container": container, "unit_count": 0, "gnu_debuglink": debuglink}),
            make_facet("dwarf_units", [], availability=FacetAvailability(False, reason)),
        ]
        sigs = [make_signature("format", f"{container}_without_dwarf", {"gnu_debuglink": debuglink})]
        return f"{container}-no-dwarf", f"{container.upper()} (no .debug_info)", facets, sigs

    units: list[dict[str, Any]] = []
    pos = 0
    total_len = len(dbg_info)
    truncated = False
    abbrev_cache: dict[int, dict[int, tuple[int, bool, list[tuple[int, int, int | None]]]]] = {}

    while pos + 4 <= total_len:
        if len(units) >= max_records:
            truncated = True
            break
        unit_off = pos
        len32 = struct.unpack_from(f"{endian}I", dbg_info, pos)[0]
        if len32 == 0xFFFFFFFF:
            if pos + 12 > total_len:
                raise TargetFailure("truncated", "Truncated DWARF64 unit header", format="dwarf", offset=unit_off)
            unit_len = struct.unpack_from(f"{endian}Q", dbg_info, pos + 4)[0]
            hdr_pos = pos + 12
            dwarf64 = True
        else:
            unit_len = len32
            hdr_pos = pos + 4
            dwarf64 = False
        unit_end = hdr_pos + unit_len
        if unit_len == 0 or unit_end > total_len:
            raise TargetFailure("truncated", f"DWARF CU at offset {unit_off} extends past .debug_info", format="dwarf", offset=unit_off)

        version = struct.unpack_from(f"{endian}H", dbg_info, hdr_pos)[0]
        if version < 2 or version > 5:
            raise TargetFailure("unsupported", f"Unsupported DWARF version {version}", format="dwarf", offset=unit_off)

        off_sz = 8 if dwarf64 else 4
        off_fmt = f"{endian}Q" if dwarf64 else f"{endian}I"
        cur = hdr_pos + 2
        unit_type = None
        if version == 5:
            unit_type = dbg_info[cur]
            addr_size = dbg_info[cur + 1]
            abbrev_off = struct.unpack_from(off_fmt, dbg_info, cur + 2)[0]
            die_pos = cur + 2 + off_sz
            if unit_type in (0x02, 0x05, 0x06):  # type / split_compile / skeleton
                die_pos += 8
        else:
            abbrev_off = struct.unpack_from(off_fmt, dbg_info, cur)[0]
            addr_size = dbg_info[cur + off_sz]
            die_pos = cur + off_sz + 1

        cu_attrs: dict[str, Any] = {}
        if dbg_abbrev and die_pos < unit_end:
            if abbrev_off not in abbrev_cache:
                abbrev_cache[abbrev_off] = _parse_abbrev_table(dbg_abbrev, abbrev_off)
            table = abbrev_cache[abbrev_off]
            abbrev_code, die_pos = _uleb128(dbg_info, die_pos, unit_end)
            if abbrev_code and abbrev_code in table:
                _tag, _hc, attr_defs = table[abbrev_code]
                for attr_id, form_id, imp in attr_defs:
                    if die_pos > unit_end:
                        break
                    val, next_pos = _read_attr_value(
                        dbg_info,
                        die_pos,
                        unit_end,
                        form_id,
                        imp,
                        endian=endian,
                        dwarf64=dwarf64,
                        addr_size=addr_size,
                        dbg_str=dbg_str,
                        dbg_line_str=dbg_line_str,
                    )
                    if val == "__UNSUPPORTED_FORM__":
                        break
                    die_pos = next_pos
                    aname = _DW_ATTR_NAMES.get(attr_id)
                    if aname and val is not None:
                        if aname == "language" and isinstance(val, int):
                            cu_attrs["language"] = _DW_LANGUAGES.get(val, f"0x{val:x}")
                        else:
                            cu_attrs[aname] = val

        units.append({
            "offset": unit_off,
            "version": version,
            "dwarf64": dwarf64,
            "unit_type": unit_type,
            "address_size": addr_size,
            "unit_length": unit_len,
            "name": cu_attrs.get("name"),
            "comp_dir": cu_attrs.get("comp_dir"),
            "producer": cu_attrs.get("producer"),
            "language": cu_attrs.get("language"),
        })
        pos = unit_end

    cov = CoverageDeclaration.partial(scope="container-entries") if truncated else CoverageDeclaration.complete(scope="container-entries")
    versions = sorted({u["version"] for u in units})
    langs = sorted({str(u["language"]) for u in units if u.get("language")})
    facets = [
        make_facet("dwarf_summary", {
            "container": container,
            "unit_count": len(units),
            "versions": versions,
            "languages": langs,
            "gnu_debuglink": debuglink,
        }),
        make_facet("dwarf_units", units, coverage=cov, item_count=len(units)),
    ]
    sigs = [make_signature("format", "dwarf_debug_info", {"container": container, "units": len(units), "versions": versions})]
    return f"{container}-dwarf", f"{container.upper()} DWARF ({len(units)} CUs, v{versions})", facets, sigs
