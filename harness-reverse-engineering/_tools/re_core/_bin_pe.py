"""Passive PE32/PE32+ adapter for ``binary_forensics`` (private; stdlib only).

Parses DOS/PE headers, hardening flags, sections, import & delay-load tables,
pefile-compatible imphash, overlay detection, and WIN_CERTIFICATE security entries.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
from typing import Any

from .envelope import CoverageDeclaration, FacetAvailability, make_facet
from .io_guard import BudgetExceededError, TargetFailure, require_bytes, unpack_at

FMT = "pe"

IMAGE_FILE_DLL = 0x2000
IMAGE_DLLCHARACTERISTICS_HIGH_ENTROPY_VA = 0x0020
IMAGE_DLLCHARACTERISTICS_DYNAMIC_BASE = 0x0040
IMAGE_DLLCHARACTERISTICS_FORCE_INTEGRITY = 0x0080
IMAGE_DLLCHARACTERISTICS_NX_COMPAT = 0x0100
IMAGE_DLLCHARACTERISTICS_NO_SEH = 0x0400
IMAGE_DLLCHARACTERISTICS_GUARD_CF = 0x4000

PE_MACHINES = {
    0x014C: "x86",
    0x8664: "x86_64",
    0x01C0: "arm",
    0x01C4: "armnt",
    0xAA64: "aarch64",
}

DIR_EXPORT, DIR_IMPORT, DIR_RESOURCE, DIR_EXCEPTION, DIR_SECURITY = 0, 1, 2, 3, 4
DIR_DELAY_IMPORT, DIR_CLR = 13, 14

WIN_CERT_TYPE_NAMES = {
    0x0001: "X509",
    0x0002: "PKCS_SIGNED_DATA",
    0x0003: "RESERVED_1",
    0x0004: "TS_STACK_SIGNED",
}

_PRINTABLE_RX = re.compile(rb"[A-Za-z0-9][A-Za-z0-9 .,_@:/+()-]{3,80}")


@dataclass
class PeImage:
    data: bytes
    bits: int  # 32 or 64
    machine: int
    characteristics: int
    dll_characteristics: int
    image_base: int
    entry_rva: int
    size_of_headers: int
    sections: list[dict[str, Any]]
    data_dirs: list[tuple[int, int]]  # (rva_or_fileoff, size)
    max_records: int


def _check_range(data: bytes, offset: int, size: int, label: str) -> None:
    if offset < 0 or size < 0 or offset > len(data):
        raise TargetFailure("malformed", f"{label} offset lies outside the file", format=FMT, field=label, offset=offset)
    if offset + size > len(data):
        raise TargetFailure(
            "truncated", f"file ends inside {label}", format=FMT, field=label, offset=offset,
            available_bytes=len(data) - offset, required_bytes=size,
        )


def _cstr(data: bytes, offset: int, label: str, max_len: int = 512) -> str:
    if offset < 0 or offset >= len(data):
        raise TargetFailure("malformed", f"{label} offset lies outside the file", format=FMT, field=label, offset=offset)
    end = data.find(b"\x00", offset, min(len(data), offset + max_len))
    if end < 0:
        raise TargetFailure("malformed", f"{label} string is unterminated", format=FMT, field=label, offset=offset)
    return data[offset:end].decode("utf-8", errors="replace")


def parse_pe(data: bytes, max_records: int) -> PeImage:
    require_bytes(data, 0, 64, format=FMT, field="dos_header")
    if data[:2] != b"MZ":
        raise TargetFailure("unrecognized", "missing MZ magic", format=FMT)
    (e_lfanew,) = unpack_at("<I", data, 0x3C, format=FMT, field="e_lfanew")
    if e_lfanew < 64 or e_lfanew > len(data):
        raise TargetFailure("malformed", "e_lfanew points outside the file", format=FMT, field="e_lfanew", offset=0x3C)
    sig = bytes(require_bytes(data, e_lfanew, 4, format=FMT, field="pe_signature"))
    if sig != b"PE\x00\x00":
        raise TargetFailure("unrecognized", "MZ image has no PE\\0\\0 signature (DOS MZ/NE/LE)", format=FMT, offset=e_lfanew)

    coff_off = e_lfanew + 4
    machine, num_sections, _ts, _sym, _nsym, opt_size, characteristics = unpack_at(
        "<HHIIIHH", data, coff_off, format=FMT, field="coff_header"
    )
    if num_sections > max_records:
        raise BudgetExceededError("max_records", max_records, num_sections)
    opt_off = coff_off + 20
    require_bytes(data, opt_off, max(opt_size, 2), format=FMT, field="optional_header")
    (opt_magic,) = unpack_at("<H", data, opt_off, format=FMT, field="optional_magic")
    if opt_magic == 0x010B:
        bits = 32
        if opt_size < 96:
            raise TargetFailure("malformed", "PE32 optional header too small", format=FMT, field="SizeOfOptionalHeader")
        entry_rva = unpack_at("<I", data, opt_off + 16, format=FMT, field="AddressOfEntryPoint")[0]
        image_base = unpack_at("<I", data, opt_off + 28, format=FMT, field="ImageBase")[0]
        size_of_headers = unpack_at("<I", data, opt_off + 60, format=FMT, field="SizeOfHeaders")[0]
        dll_chars, = unpack_at("<H", data, opt_off + 70, format=FMT, field="DllCharacteristics")
        num_rva_sizes, = unpack_at("<I", data, opt_off + 92, format=FMT, field="NumberOfRvaAndSizes")
        dd_off = opt_off + 96
    elif opt_magic == 0x020B:
        bits = 64
        if opt_size < 112:
            raise TargetFailure("malformed", "PE32+ optional header too small", format=FMT, field="SizeOfOptionalHeader")
        entry_rva = unpack_at("<I", data, opt_off + 16, format=FMT, field="AddressOfEntryPoint")[0]
        image_base = unpack_at("<Q", data, opt_off + 24, format=FMT, field="ImageBase")[0]
        size_of_headers = unpack_at("<I", data, opt_off + 60, format=FMT, field="SizeOfHeaders")[0]
        dll_chars, = unpack_at("<H", data, opt_off + 70, format=FMT, field="DllCharacteristics")
        num_rva_sizes, = unpack_at("<I", data, opt_off + 108, format=FMT, field="NumberOfRvaAndSizes")
        dd_off = opt_off + 112
    else:
        raise TargetFailure("malformed", f"unknown PE optional magic 0x{opt_magic:04x}", format=FMT, field="optional_magic", offset=opt_off)

    max_dd = min(num_rva_sizes, 16, max((opt_off + opt_size - dd_off) // 8, 0))
    data_dirs: list[tuple[int, int]] = []
    for i in range(max_dd):
        rva, sz = unpack_at("<II", data, dd_off + i * 8, format=FMT, field=f"data_directory[{i}]")
        data_dirs.append((rva, sz))

    sec_off = opt_off + opt_size
    if num_sections:
        _check_range(data, sec_off, num_sections * 40, "section table")
    sections: list[dict[str, Any]] = []
    for i in range(num_sections):
        off = sec_off + i * 40
        raw_name = bytes(require_bytes(data, off, 8, format=FMT, field=f"section[{i}].name"))
        vsize, va, rsize, roff, _pr, _pl, _nr, _nl, schars = unpack_at(
            "<IIIIIIHHI", data, off + 8, format=FMT, field=f"section[{i}]"
        )
        if rsize and roff:
            _check_range(data, roff, rsize, f"section[{i}] raw data")
        sections.append({
            "name": raw_name.split(b"\x00", 1)[0].decode("utf-8", errors="replace"),
            "virtual_size": vsize,
            "virtual_address": va,
            "raw_size": rsize,
            "raw_offset": roff,
            "characteristics": schars,
        })

    return PeImage(
        data=data, bits=bits, machine=machine, characteristics=characteristics,
        dll_characteristics=dll_chars, image_base=image_base, entry_rva=entry_rva,
        size_of_headers=size_of_headers, sections=sections, data_dirs=data_dirs, max_records=max_records,
    )


def _dir(img: PeImage, index: int) -> tuple[int, int]:
    return img.data_dirs[index] if index < len(img.data_dirs) else (0, 0)


def rva_to_offset(img: PeImage, rva: int) -> int | None:
    if rva < 0:
        return None
    if img.sections:
        first_va = min((s["virtual_address"] for s in img.sections if s["virtual_address"]), default=0)
        if rva < min(img.size_of_headers or first_va, len(img.data)):
            return rva
    elif rva < len(img.data):
        return rva
    for sec in img.sections:
        va = sec["virtual_address"]
        span = max(sec["virtual_size"], sec["raw_size"])
        if va <= rva < va + span:
            delta = rva - va
            if delta < sec["raw_size"]:
                return sec["raw_offset"] + delta
            return None
    return None


def section_bytes(img: PeImage, name: str) -> tuple[str, bytes | None, str | None]:
    for sec in img.sections:
        if sec["name"] == name:
            off, sz = sec["raw_offset"], sec["raw_size"]
            _check_range(img.data, off, sz, f"section {name}")
            return "found", img.data[off : off + sz], None
    return "absent", None, None


def describe(img: PeImage) -> dict[str, Any]:
    clr_rva, clr_sz = _dir(img, DIR_CLR)
    return {
        "format": "pe",
        "class": img.bits,
        "machine": PE_MACHINES.get(img.machine, f"0x{img.machine:04x}"),
        "is_dll": bool(img.characteristics & IMAGE_FILE_DLL),
        "is_managed_clr": clr_rva > 0 and clr_sz > 0,
        "image_base": f"0x{img.image_base:x}",
        "entry_rva": f"0x{img.entry_rva:x}",
        "section_count": len(img.sections),
    }


def hardening_facet(img: PeImage) -> dict[str, Any]:
    dc = img.dll_characteristics
    sec_rva, sec_sz = _dir(img, DIR_SECURITY)
    data = {
        **describe(img),
        "aslr": bool(dc & IMAGE_DLLCHARACTERISTICS_DYNAMIC_BASE),
        "high_entropy_va": bool(dc & IMAGE_DLLCHARACTERISTICS_HIGH_ENTROPY_VA),
        "dep_nx": bool(dc & IMAGE_DLLCHARACTERISTICS_NX_COMPAT),
        "cfg": bool(dc & IMAGE_DLLCHARACTERISTICS_GUARD_CF),
        "force_integrity": bool(dc & IMAGE_DLLCHARACTERISTICS_FORCE_INTEGRITY),
        "no_seh": bool(dc & IMAGE_DLLCHARACTERISTICS_NO_SEH),
        "authenticode_present": sec_rva > 0 and sec_sz > 0,
        "dll_characteristics": f"0x{dc:04x}",
    }
    return make_facet("hardening", data)


def _read_thunk_entries(img: PeImage, ilt_rva: int, iat_rva: int, dll_name: str, seen: int) -> tuple[list[dict[str, Any]], int, int]:
    """Read ILT (or IAT fallback) entries for one DLL. Returns (funcs, new_seen, unresolved)."""
    thunk_rva = ilt_rva or iat_rva
    if not thunk_rva:
        return [], seen, 0
    off = rva_to_offset(img, thunk_rva)
    if off is None:
        return [], seen, 1

    step = 8 if img.bits == 64 else 4
    fmt = "<Q" if img.bits == 64 else "<I"
    ord_flag = (1 << 63) if img.bits == 64 else (1 << 31)
    funcs: list[dict[str, Any]] = []
    unresolved = 0
    cursor = off
    iat_cursor = iat_rva

    while True:
        (val,) = unpack_at(fmt, img.data, cursor, format=FMT, field=f"import_thunk({dll_name})")
        if val == 0:
            break
        seen += 1
        if seen > img.max_records:
            raise BudgetExceededError("max_records", img.max_records, seen)
        if val & ord_flag:
            ordinal = val & 0xFFFF
            funcs.append({"name": None, "ordinal": ordinal, "hint": None, "iat_rva": f"0x{iat_cursor:x}" if iat_cursor else None})
        else:
            name_rva = val & 0x7FFFFFFF
            name_off = rva_to_offset(img, name_rva)
            if name_off is None:
                unresolved += 1
                funcs.append({"name": None, "ordinal": None, "hint": None, "iat_rva": f"0x{iat_cursor:x}" if iat_cursor else None, "unresolved_rva": f"0x{name_rva:x}"})
            else:
                (hint,) = unpack_at("<H", img.data, name_off, format=FMT, field="IMAGE_IMPORT_BY_NAME.Hint")
                fname = _cstr(img.data, name_off + 2, "import function name")
                funcs.append({"name": fname, "ordinal": None, "hint": hint, "iat_rva": f"0x{iat_cursor:x}" if iat_cursor else None})
        cursor += step
        if iat_cursor:
            iat_cursor += step
    return funcs, seen, unresolved


def _compute_imphash(entries: list[dict[str, Any]]) -> str:
    """Compute pefile-compatible MD5 imphash (dll_stem.func_or_ordN).

    Documented limitation: standard pefile maps special ordinals for ws2_32, wsock32,
    and oleaut32 to well-known names; this pure-stdlib reader formats ordinals as ``ord<N>``.
    """
    tokens: list[str] = []
    for dll_entry in entries:
        dll_raw = dll_entry["dll"].lower()
        stem = dll_raw.rsplit(".", 1)[0] if "." in dll_raw else dll_raw
        for fn in dll_entry["functions"]:
            if fn.get("name"):
                tokens.append(f"{stem}.{fn['name'].lower()}")
            elif fn.get("ordinal") is not None:
                tokens.append(f"{stem}.ord{fn['ordinal']}")
    return hashlib.md5(",".join(tokens).encode("ascii", errors="replace")).hexdigest()


def imports_facet(img: PeImage) -> dict[str, Any]:
    imp_rva, imp_sz = _dir(img, DIR_IMPORT)
    del_rva, del_sz = _dir(img, DIR_DELAY_IMPORT)
    entries: list[dict[str, Any]] = []
    delay_entries: list[dict[str, Any]] = []
    seen = 0
    unresolved = 0

    if imp_rva and imp_sz:
        off = rva_to_offset(img, imp_rva)
        if off is None:
            return make_facet("pe_imports", availability=FacetAvailability(False, "Import Directory RVA does not map into any PE section"))
        cursor = off
        while True:
            ilt_rva, _ts, _fwd, name_rva, iat_rva = unpack_at("<IIIII", img.data, cursor, format=FMT, field="IMAGE_IMPORT_DESCRIPTOR")
            if ilt_rva == 0 and name_rva == 0 and iat_rva == 0:
                break
            name_off = rva_to_offset(img, name_rva)
            if name_off is None:
                raise TargetFailure("malformed", "import descriptor DLL Name RVA unmapped", format=FMT, field="import.Name", offset=cursor)
            dll_name = _cstr(img.data, name_off, "import DLL name")
            funcs, seen, unres = _read_thunk_entries(img, ilt_rva, iat_rva, dll_name, seen)
            unresolved += unres
            entries.append({"dll": dll_name, "iat_rva": f"0x{iat_rva:x}", "functions": funcs})
            cursor += 20

    if del_rva and del_sz:
        off = rva_to_offset(img, del_rva)
        if off is None:
            unresolved += 1
        else:
            cursor = off
            while True:
                attrs, dll_rva, _hmod, iat_rva, int_rva, _biat, _uiat, _ts = unpack_at(
                    "<IIIIIIII", img.data, cursor, format=FMT, field="ImgDelayDescr"
                )
                if attrs == 0 and dll_rva == 0 and iat_rva == 0:
                    break
                # Pre-VC7 delay descriptors sometimes used VAs instead of RVAs (attrs & 1 == 0)
                norm_dll = dll_rva if (attrs & 1 or dll_rva < img.image_base) else dll_rva - img.image_base
                norm_iat = iat_rva if (attrs & 1 or iat_rva < img.image_base) else iat_rva - img.image_base
                norm_int = int_rva if (attrs & 1 or int_rva < img.image_base) else int_rva - img.image_base
                name_off = rva_to_offset(img, norm_dll)
                if name_off is None:
                    unresolved += 1
                    break
                dll_name = _cstr(img.data, name_off, "delay-import DLL name")
                funcs, seen, unres = _read_thunk_entries(img, norm_int, norm_iat, dll_name, seen)
                unresolved += unres
                delay_entries.append({"dll": dll_name, "iat_rva": f"0x{norm_iat:x}", "functions": funcs})
                cursor += 32

    all_for_hash = entries + delay_entries
    imphash = _compute_imphash(entries) if entries else None
    data = {
        "imports": entries,
        "delay_imports": delay_entries,
        "import_dll_count": len(entries),
        "delay_dll_count": len(delay_entries),
        "total_imported_symbols": seen,
        "imphash": imphash,
        "limitations": [
            "pefile-compatible imphash formats ordinals as ord<N> without ws2_32/wsock32/oleaut32 ordinal lookup tables",
        ] if all_for_hash else [],
    }
    cov = CoverageDeclaration.partial(unresolved, truncated=False) if unresolved else None
    return make_facet("pe_imports", data, coverage=cov, item_count=len(all_for_hash))


def exports_facet(img: PeImage) -> dict[str, Any]:
    """Parse IMAGE_EXPORT_DIRECTORY including named, ordinal-only, and forwarded exports."""
    exp_rva, exp_sz = _dir(img, DIR_EXPORT)
    if not exp_rva or not exp_sz:
        return make_facet(
            "pe_exports",
            {"dll_name": None, "ordinal_base": None, "export_count": 0, "forwarded_count": 0, "exports": []},
            coverage=CoverageDeclaration.complete(),
            item_count=0,
        )
    off = rva_to_offset(img, exp_rva)
    if off is None:
        return make_facet("pe_exports", availability=FacetAvailability(False, "Export Directory RVA does not map into any PE section"))

    _chars, _ts, _maj, _min, name_rva, ord_base, num_funcs, num_names, funcs_rva, names_rva, ords_rva = unpack_at(
        "<IIHHIIIIIII", img.data, off, format=FMT, field="IMAGE_EXPORT_DIRECTORY"
    )
    if num_funcs > img.max_records:
        raise BudgetExceededError("max_records", img.max_records, num_funcs)
    if num_names > img.max_records:
        raise BudgetExceededError("max_records", img.max_records, num_names)

    unresolved = 0
    dll_name: str | None = None
    if name_rva:
        name_off = rva_to_offset(img, name_rva)
        if name_off is None:
            unresolved += 1
        else:
            dll_name = _cstr(img.data, name_off, "export DLL name")

    # Map function index -> list of exported names
    names_by_idx: dict[int, list[str]] = {}
    if num_names and names_rva and ords_rva:
        n_off = rva_to_offset(img, names_rva)
        o_off = rva_to_offset(img, ords_rva)
        if n_off is None or o_off is None:
            unresolved += num_names
        else:
            for i in range(num_names):
                (nrva,) = unpack_at("<I", img.data, n_off + i * 4, format=FMT, field="AddressOfNames")
                (ord_idx,) = unpack_at("<H", img.data, o_off + i * 2, format=FMT, field="AddressOfNameOrdinals")
                no = rva_to_offset(img, nrva)
                if no is None or ord_idx >= num_funcs:
                    unresolved += 1
                    continue
                names_by_idx.setdefault(ord_idx, []).append(_cstr(img.data, no, "export name"))
    elif num_names:
        unresolved += num_names

    exports: list[dict[str, Any]] = []
    forwarded_count = 0
    if num_funcs and funcs_rva:
        f_off = rva_to_offset(img, funcs_rva)
        if f_off is None:
            unresolved += num_funcs
        else:
            exp_end = exp_rva + exp_sz
            for idx in range(num_funcs):
                (fn_rva,) = unpack_at("<I", img.data, f_off + idx * 4, format=FMT, field="AddressOfFunctions")
                if fn_rva == 0:
                    continue
                forwarder: str | None = None
                if exp_rva <= fn_rva < exp_end:
                    fwd_off = rva_to_offset(img, fn_rva)
                    if fwd_off is not None:
                        forwarder = _cstr(img.data, fwd_off, "export forwarder")
                        forwarded_count += 1
                    else:
                        unresolved += 1
                bound_names = names_by_idx.get(idx)
                if bound_names:
                    for nm in bound_names:
                        exports.append({"ordinal": ord_base + idx, "name": nm, "rva": f"0x{fn_rva:x}", "forwarder": forwarder})
                else:
                    exports.append({"ordinal": ord_base + idx, "name": None, "rva": f"0x{fn_rva:x}", "forwarder": forwarder})
    elif num_funcs:
        unresolved += num_funcs

    cov = CoverageDeclaration.partial(unresolved, truncated=False) if unresolved else CoverageDeclaration.complete()
    return make_facet(
        "pe_exports",
        {
            "dll_name": dll_name,
            "ordinal_base": ord_base,
            "declared_functions": num_funcs,
            "declared_names": num_names,
            "export_count": len(exports),
            "forwarded_count": forwarded_count,
            "exports": exports,
        },
        coverage=cov,
        item_count=len(exports),
    )


def overlay_and_certs_facet(img: PeImage) -> tuple[dict[str, Any], dict[str, Any]]:
    sec_off, sec_sz = _dir(img, DIR_SECURITY)
    max_sec_end = max((s["raw_offset"] + s["raw_size"] for s in img.sections if s["raw_size"]), default=img.size_of_headers)
    # Security directory uses raw file offset (not RVA)
    cert_entries: list[dict[str, Any]] = []
    if sec_off and sec_sz:
        _check_range(img.data, sec_off, sec_sz, "WIN_CERTIFICATE table")
        cursor = sec_off
        end = sec_off + sec_sz
        while cursor + 8 <= end:
            dw_len, w_rev, w_type = unpack_at("<IHH", img.data, cursor, format=FMT, field="WIN_CERTIFICATE")
            if dw_len < 8 or cursor + dw_len > end:
                raise TargetFailure("malformed", "WIN_CERTIFICATE dwLength invalid", format=FMT, field="WIN_CERTIFICATE.dwLength", offset=cursor)
            blob = img.data[cursor + 8 : cursor + dw_len]
            if len(cert_entries) >= img.max_records:
                raise BudgetExceededError("max_records", img.max_records, len(cert_entries) + 1)
            strings = []
            for m in _PRINTABLE_RX.finditer(blob[:65536]):
                s = m.group(0).decode("ascii", errors="ignore").strip()
                if len(s) >= 4 and s not in strings:
                    strings.append(s)
                if len(strings) >= 12:
                    break
            cert_entries.append({
                "offset": cursor,
                "length": dw_len,
                "revision": f"0x{w_rev:04x}",
                "certificate_type": WIN_CERT_TYPE_NAMES.get(w_type, f"0x{w_type:04x}"),
                "sha256": hashlib.sha256(blob).hexdigest(),
                "extracted_strings": strings,
            })
            # WIN_CERTIFICATE entries are 8-byte aligned
            cursor += (dw_len + 7) & ~7

    certs_facet = make_facet(
        "pe_certificates",
        {
            "certificates": cert_entries,
            "verified": None,
            "limitations": [
                "WIN_CERTIFICATE strings are bounded heuristic ASCII scans of PKCS#7 blobs; cryptographic trust is never verified",
            ],
        },
        item_count=len(cert_entries),
    )

    overlay_end = len(img.data)
    if sec_off and sec_sz and sec_off >= max_sec_end and sec_off + sec_sz == len(img.data):
        overlay_end = sec_off
    overlay_size = max(overlay_end - max_sec_end, 0)
    overlay_data = {
        "present": overlay_size > 0,
        "offset": max_sec_end if overlay_size > 0 else None,
        "size_bytes": overlay_size,
        "sha256": hashlib.sha256(img.data[max_sec_end:overlay_end]).hexdigest() if overlay_size > 0 else None,
    }
    overlay_facet = make_facet("pe_overlay", overlay_data, item_count=1 if overlay_size > 0 else 0)
    return certs_facet, overlay_facet
