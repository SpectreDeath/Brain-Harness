"""Passive ELF adapter for ``binary_forensics`` (private; stdlib only).

Parses ELF32/ELF64 in either byte order from an in-memory ``bytes`` object using only
truncation-safe helpers. Nothing is ever executed, mapped, or loaded.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .envelope import CoverageDeclaration, FacetAvailability, make_facet
from .io_guard import BudgetExceededError, TargetFailure, require_bytes, unpack_at

FMT = "elf"

ET_REL, ET_EXEC, ET_DYN, ET_CORE = 1, 2, 3, 4
PT_LOAD, PT_DYNAMIC, PT_INTERP, PT_NOTE = 1, 2, 3, 4
PT_GNU_PROPERTY, PT_GNU_STACK, PT_GNU_RELRO = 0x6474E553, 0x6474E551, 0x6474E552
SHT_SYMTAB, SHT_STRTAB, SHT_RELA, SHT_NOTE, SHT_NOBITS, SHT_REL, SHT_DYNSYM = 2, 3, 4, 7, 8, 9, 11
_SYM_BIND = {0: "LOCAL", 1: "GLOBAL", 2: "WEAK", 10: "GNU_UNIQUE"}
_SYM_TYPE = {0: "NOTYPE", 1: "OBJECT", 2: "FUNC", 3: "SECTION", 4: "FILE", 5: "COMMON", 6: "TLS", 10: "GNU_IFUNC"}
_SYM_VIS = {0: "DEFAULT", 1: "INTERNAL", 2: "HIDDEN", 3: "PROTECTED"}
PF_X = 1
DT_NEEDED, DT_STRTAB, DT_STRSZ, DT_SONAME, DT_RPATH = 1, 5, 10, 14, 15
DT_BIND_NOW, DT_RUNPATH, DT_FLAGS, DT_FLAGS_1 = 24, 29, 30, 0x6FFFFFFB
DF_BIND_NOW, DF_1_NOW, DF_1_PIE = 0x8, 0x1, 0x08000000
NT_GNU_ABI_TAG, NT_GNU_BUILD_ID, NT_GNU_PROPERTY_TYPE_0 = 1, 3, 5
GNU_PROPERTY_X86_FEATURE_1_AND, GNU_PROPERTY_AARCH64_FEATURE_1_AND = 0xC0000002, 0xC0000000
X86_IBT, X86_SHSTK, AARCH64_BTI, AARCH64_PAC = 1, 2, 1, 2
MODULE_SIG_MARKER = b"~Module signature appended~\n"

MACHINES = {
    3: "x86", 62: "x86_64", 40: "arm", 183: "aarch64", 8: "mips", 20: "ppc", 21: "ppc64",
    243: "riscv", 22: "s390", 2: "sparc", 43: "sparcv9", 258: "loongarch", 4: "m68k", 42: "sh",
}
ET_NAMES = {1: "ET_REL", 2: "ET_EXEC", 3: "ET_DYN", 4: "ET_CORE"}
ABI_OS = {0: "Linux", 1: "GNU/Hurd", 2: "Solaris", 3: "FreeBSD", 4: "NetBSD", 5: "Syllable", 6: "NaCl"}
_UNSET = object()


@dataclass
class ElfImage:
    data: bytes
    bits: int
    endian: str
    e_type: int
    machine: int
    entry: int
    segments: list[dict[str, int]]
    sections: list[dict[str, Any]]
    has_phdrs: bool
    has_shdrs: bool
    names_resolved: bool
    max_records: int
    _dyn: Any = field(default=_UNSET, repr=False)
    _notes: Any = field(default=_UNSET, repr=False)


def _check_range(data: bytes, offset: int, size: int, label: str) -> None:
    """Out-of-file start offset => malformed; starts inside but ends outside => truncated."""
    if offset < 0 or size < 0 or offset > len(data):
        raise TargetFailure("malformed", f"{label} offset lies outside the file", format=FMT, field=label, offset=offset)
    if offset + size > len(data):
        raise TargetFailure(
            "truncated", f"file ends inside {label}", format=FMT, field=label, offset=offset,
            available_bytes=len(data) - offset, required_bytes=size,
        )


def _cstr(blob: bytes, offset: int, label: str) -> str:
    if offset < 0 or offset >= len(blob):
        raise TargetFailure("malformed", f"{label} string offset lies outside its string table", format=FMT, field=label, offset=offset)
    end = blob.find(b"\x00", offset, offset + 4096)
    if end < 0:
        raise TargetFailure("malformed", f"{label} string is unterminated", format=FMT, field=label, offset=offset)
    return blob[offset:end].decode("utf-8", errors="replace")


def parse_elf(data: bytes, max_records: int) -> ElfImage:
    ident = require_bytes(data, 0, 16, format=FMT, field="e_ident")
    if bytes(ident[:4]) != b"\x7fELF":
        raise TargetFailure("unrecognized", "missing ELF magic", format=FMT)
    cls, ei_data = ident[4], ident[5]
    if cls not in (1, 2):
        raise TargetFailure("malformed", f"invalid EI_CLASS {cls}", format=FMT, field="EI_CLASS", offset=4)
    if ei_data not in (1, 2):
        raise TargetFailure("malformed", f"invalid EI_DATA {ei_data}", format=FMT, field="EI_DATA", offset=5)
    e = "<" if ei_data == 1 else ">"
    bits = 32 if cls == 1 else 64
    fmt = e + ("HHIQQQIHHHHHH" if bits == 64 else "HHIIIIIHHHHHH")
    (e_type, machine, _ver, entry, phoff, shoff, _flags, _ehsize,
     phentsize, phnum, shentsize, shnum, shstrndx) = unpack_at(fmt, data, 16, format=FMT, field="elf_header")

    segments: list[dict[str, int]] = []
    if phnum:
        if phentsize < (56 if bits == 64 else 32):
            raise TargetFailure("malformed", "e_phentsize is smaller than a program header", format=FMT, field="e_phentsize")
        if phnum > max_records:
            raise BudgetExceededError("max_records", max_records, phnum)
        if phoff == 0:
            raise TargetFailure("malformed", "e_phnum is set but e_phoff is zero", format=FMT, field="e_phoff")
        _check_range(data, phoff, phentsize * phnum, "program header table")
        for i in range(phnum):
            off = phoff + i * phentsize
            if bits == 64:
                t, fl, po, va, _pa, fs, ms, al = unpack_at(e + "IIQQQQQQ", data, off, format=FMT, field="program_header")
            else:
                t, po, va, _pa, fs, ms, fl, al = unpack_at(e + "IIIIIIII", data, off, format=FMT, field="program_header")
            if t in (PT_LOAD, PT_DYNAMIC, PT_NOTE, PT_GNU_PROPERTY, PT_INTERP) and fs:
                _check_range(data, po, fs, f"program header {i} segment")
            segments.append({"type": t, "flags": fl, "offset": po, "vaddr": va, "filesz": fs, "memsz": ms, "align": al})

    sections: list[dict[str, Any]] = []
    names_resolved = False
    if shoff:
        if shentsize < (64 if bits == 64 else 40):
            raise TargetFailure("malformed", "e_shentsize is smaller than a section header", format=FMT, field="e_shentsize")
        _check_range(data, shoff, shentsize, "section header table")

        def read_sh(index: int) -> dict[str, Any]:
            off = shoff + index * shentsize
            if bits == 64:
                n, t, fl, ad, po, sz, ln, inf, al, es = unpack_at(e + "IIQQQQIIQQ", data, off, format=FMT, field="section_header")
            else:
                n, t, fl, ad, po, sz, ln, inf, al, es = unpack_at(e + "IIIIIIIIII", data, off, format=FMT, field="section_header")
            return {"name_off": n, "type": t, "flags": fl, "addr": ad, "offset": po, "size": sz, "link": ln, "info": inf, "align": al, "entsize": es, "name": None}

        sh0 = read_sh(0)
        count = shnum or sh0["size"]
        if count > max_records:
            raise BudgetExceededError("max_records", max_records, count)
        if count:
            _check_range(data, shoff, shentsize * count, "section header table")
            sections = [sh0] + [read_sh(i) for i in range(1, count)]
            for i, sec in enumerate(sections):
                if sec["type"] not in (0, SHT_NOBITS):
                    _check_range(data, sec["offset"], sec["size"], f"section {i} data")
            strndx = shstrndx if shstrndx != 0xFFFF else sh0["link"]
            if strndx:
                if strndx >= count or sections[strndx]["type"] != SHT_STRTAB:
                    raise TargetFailure("malformed", "e_shstrndx does not name a string table section", format=FMT, field="e_shstrndx")
                blob = bytes(data[sections[strndx]["offset"]: sections[strndx]["offset"] + sections[strndx]["size"]])
                for sec in sections:
                    sec["name"] = _cstr(blob, sec["name_off"], "section name")
                names_resolved = True
    return ElfImage(
        data=data, bits=bits, endian=e, e_type=e_type, machine=machine, entry=entry, segments=segments,
        sections=sections, has_phdrs=bool(segments), has_shdrs=bool(sections), names_resolved=names_resolved,
        max_records=max_records,
    )


def section_blob(img: ElfImage, sec: dict[str, Any]) -> bytes:
    if sec["type"] == SHT_NOBITS:
        return b""
    return bytes(img.data[sec["offset"]: sec["offset"] + sec["size"]])


def va_to_offset(img: ElfImage, va: int) -> int | None:
    for seg in img.segments:
        if seg["type"] == PT_LOAD and seg["vaddr"] <= va < seg["vaddr"] + seg["filesz"]:
            return seg["offset"] + (va - seg["vaddr"])
    return None


def section_bytes(img: ElfImage, name: str) -> tuple[str, bytes | None, str | None]:
    """('found'|'absent'|'unknown', bytes, reason) for a named section."""
    if not img.has_shdrs:
        return "unknown", None, "ELF has no section header table, so named sections cannot be located"
    if not img.names_resolved:
        return "unknown", None, "ELF section names are unresolved (no section header string table)"
    for sec in img.sections:
        if sec["name"] == name:
            return "found", section_blob(img, sec), None
    return "absent", None, None


def describe(img: ElfImage) -> dict[str, Any]:
    return {
        "format": "elf", "class": img.bits, "endianness": "little" if img.endian == "<" else "big",
        "e_type": ET_NAMES.get(img.e_type, f"0x{img.e_type:x}"), "machine": MACHINES.get(img.machine, f"0x{img.machine:x}"),
        "entry": img.entry, "program_headers": len(img.segments), "section_headers": len(img.sections),
    }


# --------------------------------------------------------------------------- dynamic section


def _dynamic(img: ElfImage) -> dict[str, Any] | None:
    if img._dyn is not _UNSET:
        return img._dyn
    seg = next((s for s in img.segments if s["type"] == PT_DYNAMIC), None)
    if seg is None:
        img._dyn = None
        return None
    entsize = 16 if img.bits == 64 else 8
    count = seg["filesz"] // entsize
    if count > img.max_records:
        raise BudgetExceededError("max_records", img.max_records, count)
    fmt = img.endian + ("QQ" if img.bits == 64 else "II")
    tags: list[tuple[int, int]] = []
    for i in range(count):
        tag, val = unpack_at(fmt, img.data, seg["offset"] + i * entsize, format=FMT, field="dynamic_entry")
        if tag == 0:
            break
        tags.append((tag, val))
    first = {}
    for tag, val in tags:
        first.setdefault(tag, val)
    strtab: bytes | None = None
    reason: str | None = None
    if DT_STRTAB in first:
        off = va_to_offset(img, first[DT_STRTAB])
        if off is None:
            reason = "DT_STRTAB address is not covered by any PT_LOAD segment"
        else:
            size = first.get(DT_STRSZ, len(img.data) - off)
            _check_range(img.data, off, size, "DT_STRTAB")
            strtab = bytes(img.data[off: off + size])
    else:
        reason = "dynamic section has no DT_STRTAB entry"
    result = {
        "tags": tags, "first": first, "strtab": strtab, "strtab_reason": reason,
        "flags": first.get(DT_FLAGS, 0), "flags_1": first.get(DT_FLAGS_1, 0),
        "bind_now": DT_BIND_NOW in first or bool(first.get(DT_FLAGS, 0) & DF_BIND_NOW) or bool(first.get(DT_FLAGS_1, 0) & DF_1_NOW),
    }
    img._dyn = result
    return result


def _split_path(value: str) -> list[str]:
    return [p for p in value.split(":") if p]


def dynamic_facet(img: ElfImage) -> dict[str, Any]:
    if img.e_type in (ET_REL, ET_CORE):
        return make_facet("elf_dynamic", availability=FacetAvailability(False, f"{ET_NAMES[img.e_type]} files carry no PT_DYNAMIC dynamic-linking metadata"))
    if not img.has_phdrs:
        return make_facet("elf_dynamic", availability=FacetAvailability(False, "ELF has no program header table, so PT_DYNAMIC cannot be located"))
    dyn = _dynamic(img)
    interp = None
    for seg in img.segments:
        if seg["type"] == PT_INTERP:
            interp = _cstr(bytes(img.data[seg["offset"]: seg["offset"] + seg["filesz"]]), 0, "PT_INTERP") if seg["filesz"] else ""
            break
    if dyn is None:
        return make_facet(
            "elf_dynamic", {"needed": [], "soname": None, "rpath": [], "runpath": [], "interp": interp, "dynamic_entries": 0},
            item_count=0,
        )
    needed: list[str] = []
    soname = None
    rpath: list[str] = []
    runpath: list[str] = []
    unresolved = 0
    strtab = dyn["strtab"]
    for tag, val in dyn["tags"]:
        if tag in (DT_NEEDED, DT_SONAME, DT_RPATH, DT_RUNPATH):
            if strtab is None:
                unresolved += 1
                continue
            text = _cstr(strtab, val, "dynamic string")
            if tag == DT_NEEDED:
                needed.append(text)
            elif tag == DT_SONAME:
                soname = text
            elif tag == DT_RPATH:
                rpath.extend(_split_path(text))
            else:
                runpath.extend(_split_path(text))
    data = {
        "needed": needed, "soname": soname, "rpath": rpath, "runpath": runpath, "interp": interp,
        "flags": dyn["flags"], "flags_1": dyn["flags_1"], "bind_now": dyn["bind_now"],
        "dynamic_entries": len(dyn["tags"]),
    }
    if unresolved:
        data["strings_unresolved_reason"] = dyn["strtab_reason"]
        return make_facet("elf_dynamic", data, coverage=CoverageDeclaration.partial(unresolved, truncated=False), item_count=len(dyn["tags"]))
    return make_facet("elf_dynamic", data, item_count=len(dyn["tags"]))


# --------------------------------------------------------------------------- notes


def _parse_notes(blob: bytes, endian: str, align: int, source: str, limit: int) -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    off = 0
    while off + 12 <= len(blob):
        namesz, descsz, ntype = unpack_at(endian + "III", blob, off, format=FMT, field="note_header")
        name_start = off + 12
        name_end = name_start + namesz
        desc_start = name_start + ((namesz + align - 1) // align) * align
        desc_end = desc_start + descsz
        if name_end > len(blob) or desc_end > len(blob):
            raise TargetFailure("malformed", "note entry extends past its note segment", format=FMT, field="note", offset=off)
        if len(notes) >= limit:
            raise BudgetExceededError("max_records", limit, limit + 1)
        name = bytes(blob[name_start:name_end]).rstrip(b"\x00").decode("utf-8", errors="replace")
        notes.append({"name": name, "type": ntype, "desc": bytes(blob[desc_start:desc_end]), "source": source})
        off = desc_start + ((descsz + align - 1) // align) * align
    return notes


def _collect_notes(img: ElfImage) -> tuple[list[dict[str, Any]], bool]:
    """Return (notes, complete). Complete means the table that holds notes was fully walked."""
    if img._notes is not _UNSET:
        return img._notes
    notes: list[dict[str, Any]] = []
    seen: set[tuple[str, int, bytes]] = set()
    for seg in img.segments:
        if seg["type"] == PT_NOTE and seg["filesz"]:
            align = 8 if seg["align"] == 8 else 4
            for n in _parse_notes(bytes(img.data[seg["offset"]: seg["offset"] + seg["filesz"]]), img.endian, align, "PT_NOTE", img.max_records):
                key = (n["name"], n["type"], n["desc"])
                if key not in seen:
                    seen.add(key)
                    notes.append(n)
    for sec in img.sections:
        if sec["type"] == SHT_NOTE:
            align = 8 if sec["align"] == 8 else 4
            for n in _parse_notes(section_blob(img, sec), img.endian, align, "SHT_NOTE", img.max_records):
                key = (n["name"], n["type"], n["desc"])
                if key not in seen:
                    seen.add(key)
                    notes.append(n)
    complete = (img.e_type == ET_REL and img.has_shdrs) or (img.e_type != ET_REL and img.has_phdrs) or (img.has_shdrs and img.has_phdrs)
    img._notes = (notes, complete)
    return img._notes


def _gnu_properties(desc: bytes, endian: str, bits: int) -> dict[str, Any]:
    align = 8 if bits == 64 else 4
    off = 0
    out: dict[str, Any] = {"x86_feature_1_and": None, "aarch64_feature_1_and": None, "raw": {}}
    while off + 8 <= len(desc):
        pr_type, datasz = unpack_at(endian + "II", desc, off, format=FMT, field="gnu_property")
        off += 8
        if off + datasz > len(desc):
            raise TargetFailure("malformed", "GNU property entry extends past its note", format=FMT, field="gnu_property")
        body = bytes(desc[off: off + datasz])
        out["raw"][f"0x{pr_type:08x}"] = body.hex()
        if datasz >= 4 and pr_type == GNU_PROPERTY_X86_FEATURE_1_AND:
            out["x86_feature_1_and"] = int.from_bytes(body[:4], "little" if endian == "<" else "big")
        elif datasz >= 4 and pr_type == GNU_PROPERTY_AARCH64_FEATURE_1_AND:
            out["aarch64_feature_1_and"] = int.from_bytes(body[:4], "little" if endian == "<" else "big")
        off += ((datasz + align - 1) // align) * align
    return out


def notes_facet(img: ElfImage) -> dict[str, Any]:
    notes, complete = _collect_notes(img)
    if not complete:
        return make_facet("elf_notes", availability=FacetAvailability(False, "ELF has no program header or section header table to locate note records"))
    listing: list[dict[str, Any]] = []
    build_id = abi_tag = android = None
    props = None
    for n in notes:
        listing.append({"name": n["name"], "type": n["type"], "descsz": len(n["desc"]), "source": n["source"]})
        if n["name"] == "GNU" and n["type"] == NT_GNU_BUILD_ID:
            build_id = n["desc"].hex()
        elif n["name"] == "GNU" and n["type"] == NT_GNU_ABI_TAG and len(n["desc"]) >= 16:
            os_id, major, minor, patch = unpack_at(img.endian + "IIII", n["desc"], 0, format=FMT, field="abi_tag")
            abi_tag = {"os": ABI_OS.get(os_id, f"0x{os_id:x}"), "version": f"{major}.{minor}.{patch}"}
        elif n["name"] == "GNU" and n["type"] == NT_GNU_PROPERTY_TYPE_0:
            props = _gnu_properties(n["desc"], img.endian, img.bits)
        elif n["name"] == "Android" and n["type"] == 1 and len(n["desc"]) >= 4:
            android = {"sdk_version": unpack_at(img.endian + "I", n["desc"], 0, format=FMT, field="android_ident")[0]}
            if len(n["desc"]) >= 4 + 128:
                android["ndk_version"] = n["desc"][4:68].split(b"\x00")[0].decode("utf-8", errors="replace")
                android["ndk_build_number"] = n["desc"][68:132].split(b"\x00")[0].decode("utf-8", errors="replace")
    data = {"notes": listing, "build_id": build_id, "abi_tag": abi_tag, "android": android, "gnu_properties": props}
    return make_facet("elf_notes", data, item_count=len(listing))


# --------------------------------------------------------------------------- hardening


def _string_table_blobs(img: ElfImage) -> list[bytes]:
    blobs: list[bytes] = []
    for sec in img.sections:
        if sec["type"] in (SHT_DYNSYM, SHT_SYMTAB) and sec["link"] < len(img.sections):
            link = img.sections[sec["link"]]
            if link["type"] == SHT_STRTAB:
                blobs.append(section_blob(img, link))
    if not blobs and img.has_phdrs:
        dyn = _dynamic(img)
        if dyn is not None and dyn["strtab"] is not None:
            blobs.append(dyn["strtab"])
    return blobs


def hardening_facet(img: ElfImage) -> dict[str, Any]:
    unknown: dict[str, str] = {}
    dyn = _dynamic(img) if img.has_phdrs else None
    has_interp = any(s["type"] == PT_INTERP for s in img.segments)
    pie = img.e_type == ET_DYN
    if pie:
        pie_kind = "executable" if (has_interp or (dyn and dyn["flags_1"] & DF_1_PIE)) else "shared-object"
    else:
        pie_kind = None
    nx: bool | None = None
    relro: str | None = None
    if not img.has_phdrs:
        unknown["nx"] = "no program header table (relocatable or stripped-header object)"
        unknown["relro"] = "no program header table (relocatable or stripped-header object)"
    else:
        stack = next((s for s in img.segments if s["type"] == PT_GNU_STACK), None)
        if stack is None:
            unknown["nx"] = "PT_GNU_STACK is absent; stack executability falls back to the platform default"
        else:
            nx = not bool(stack["flags"] & PF_X)
        has_relro = any(s["type"] == PT_GNU_RELRO for s in img.segments)
        bind_now = bool(dyn and dyn["bind_now"])
        relro = "none" if not has_relro else ("full" if bind_now else "partial")
    canary: bool | None = None
    blobs = _string_table_blobs(img)
    if blobs:
        canary = any(
            b"\x00" + sym + b"\x00" in b"\x00" + blob + b"\x00" for blob in blobs for sym in (b"__stack_chk_fail", b"__stack_chk_guard")
        )
    else:
        unknown["stack_canary"] = "no dynamic or static symbol string table is available to inspect"
    notes, complete = _collect_notes(img)
    flags: dict[str, bool | None] = {"cet_ibt": None, "cet_shstk": None, "bti": None, "pac": None}
    not_applicable: list[str] = []
    props = None
    for n in notes:
        if n["name"] == "GNU" and n["type"] == NT_GNU_PROPERTY_TYPE_0:
            props = _gnu_properties(n["desc"], img.endian, img.bits)
    if not complete:
        for key in flags:
            unknown[key] = "no note tables are available to inspect"
    else:
        x86_feature = (props or {}).get("x86_feature_1_and") or 0
        arm_feature = (props or {}).get("aarch64_feature_1_and") or 0
        if img.machine in (3, 62):
            flags["cet_ibt"], flags["cet_shstk"] = bool(x86_feature & X86_IBT), bool(x86_feature & X86_SHSTK)
            not_applicable += ["bti", "pac"]
        elif img.machine == 183:
            flags["bti"], flags["pac"] = bool(arm_feature & AARCH64_BTI), bool(arm_feature & AARCH64_PAC)
            not_applicable += ["cet_ibt", "cet_shstk"]
        else:
            not_applicable += list(flags)
    data = {
        **describe(img), "pie": pie, "pie_kind": pie_kind, "nx": nx, "relro": relro,
        "bind_now": bool(dyn and dyn["bind_now"]) if img.has_phdrs else None, "stack_canary": canary,
        "gnu_property_note_present": props is not None if complete else None, **flags,
        "not_applicable": not_applicable, "unknown_fields": unknown,
        "limitations": ["stack_canary is a symbol-string heuristic (__stack_chk_fail/__stack_chk_guard), not proof about every function"],
    }
    cov = CoverageDeclaration.partial(len(unknown), truncated=False) if unknown else None
    return make_facet("hardening", data, coverage=cov)


# --------------------------------------------------------------------------- kernel module


def _parse_modinfo(blob: bytes, limit: int) -> tuple[dict[str, Any], int]:
    info: dict[str, Any] = {}
    count = 0
    for raw in blob.split(b"\x00"):
        if not raw:
            continue
        key, sep, value = raw.partition(b"=")
        if not sep:
            continue
        count += 1
        if count > limit:
            raise BudgetExceededError("max_records", limit, count)
        k, v = key.decode("utf-8", errors="replace"), value.decode("utf-8", errors="replace")
        if k in info:
            if not isinstance(info[k], list):
                info[k] = [info[k]]
            info[k].append(v)
        else:
            info[k] = v
    return info, count


def _module_signature(data: bytes) -> dict[str, Any] | None:
    if not data.endswith(MODULE_SIG_MARKER):
        return None
    end = len(data) - len(MODULE_SIG_MARKER)
    if end < 12:
        raise TargetFailure("malformed", "module signature marker present but the trailer struct is cut off", format=FMT, field="module_signature")
    algo, hash_algo, id_type, signer_len, key_id_len, _p0, _p1, _p2, sig_len = unpack_at(">BBBBBBBBI", data, end - 12, format=FMT, field="module_signature")
    if sig_len > end - 12:
        raise TargetFailure("malformed", "module signature length exceeds the file", format=FMT, field="module_signature.sig_len")
    return {
        "present": True, "algo": algo, "hash": hash_algo, "id_type": id_type, "id_type_name": {0: "PGP", 1: "X509", 2: "PKCS#7"}.get(id_type, "unknown"),
        "signer_name_len": signer_len, "key_id_len": key_id_len, "signature_len": sig_len,
        "verified": None, "note": "trailer metadata only; the signature is never verified by this tool",
    }


def kernel_module_facet(img: ElfImage) -> dict[str, Any]:
    if img.e_type != ET_REL:
        return make_facet("kernel_module", availability=FacetAvailability(False, "Linux kernel modules are ET_REL objects; this ELF is not relocatable"))
    if not img.has_shdrs or not img.names_resolved:
        return make_facet("kernel_module", availability=FacetAvailability(False, "relocatable ELF has no resolvable section header names to find .modinfo/__versions"))
    by_name = {s["name"]: s for s in img.sections}
    modinfo_sec = by_name.get(".modinfo")
    versions_sec = by_name.get("__versions")
    this_module = any("this_module" in (s["name"] or "") for s in img.sections)
    is_ko = modinfo_sec is not None or this_module
    signature = _module_signature(img.data)
    if not is_ko and signature is None:
        return make_facet("kernel_module", {"is_kernel_module": False}, item_count=0)
    modinfo: dict[str, Any] = {}
    pairs = 0
    if modinfo_sec is not None:
        modinfo, pairs = _parse_modinfo(section_blob(img, modinfo_sec), img.max_records)
    versions: list[dict[str, Any]] = []
    if versions_sec is not None:
        word = 8 if img.bits == 64 else 4
        blob = section_blob(img, versions_sec)
        n = len(blob) // 64
        if n > img.max_records:
            raise BudgetExceededError("max_records", img.max_records, n)
        for i in range(n):
            entry = blob[i * 64:(i + 1) * 64]
            crc = int.from_bytes(entry[:word], "little" if img.endian == "<" else "big")
            versions.append({"name": entry[word:].split(b"\x00")[0].decode("utf-8", errors="replace"), "crc": f"0x{crc:0{word * 2}x}"})
    data = {
        "is_kernel_module": is_ko, "modinfo": modinfo, "modinfo_pairs": pairs, "vermagic": modinfo.get("vermagic"),
        "license": modinfo.get("license"), "depends": modinfo.get("depends"),
        "has_modinfo": modinfo_sec is not None, "has_versions": versions_sec is not None, "versions": versions,
        "has_this_module": this_module, "module_signature": signature if signature else {"present": False},
        "limitations": ["compressed modules (.ko.xz/.zst/.gz) must be decompressed first; signature is never verified"],
    }
    return make_facet("kernel_module", data, item_count=1)


# --------------------------------------------------------------------------- symbols & relocations


def _read_sym_entries(img: ElfImage, sec: dict[str, Any]) -> tuple[list[dict[str, Any]], int, int]:
    """Parse one SHT_SYMTAB or SHT_DYNSYM section. Returns (entries, omitted, unresolved)."""
    min_ent = 24 if img.bits == 64 else 16
    entsize = sec["entsize"] or min_ent
    if entsize < min_ent:
        raise TargetFailure("malformed", f"ELF symbol table entsize {entsize} < {min_ent}", format=FMT, field="sh_entsize")
    blob = section_blob(img, sec)
    count = len(blob) // entsize
    strtab: bytes | None = None
    if 0 < sec["link"] < len(img.sections) and img.sections[sec["link"]]["type"] == SHT_STRTAB:
        strtab = section_blob(img, img.sections[sec["link"]])
    table_name = sec.get("name") or ("dynsym" if sec["type"] == SHT_DYNSYM else "symtab")
    sym_fmt = img.endian + ("IBBHQQ" if img.bits == 64 else "IIIBBH")
    entries: list[dict[str, Any]] = []
    omitted = 0
    unresolved = 0
    for i in range(count):
        off = i * entsize
        if img.bits == 64:
            st_name, st_info, st_other, st_shndx, st_val, st_sz = unpack_at(sym_fmt, blob, off, format=FMT, field="Elf64_Sym")
        else:
            st_name, st_val, st_sz, st_info, st_other, st_shndx = unpack_at(sym_fmt, blob, off, format=FMT, field="Elf32_Sym")
        if i == 0 and st_name == 0 and st_val == 0 and st_shndx == 0:
            continue  # STN_UNDEF
        if len(entries) >= img.max_records:
            omitted += 1
            continue
        if strtab is None:
            name = ""
            if st_name:
                unresolved += 1
        elif st_name >= len(strtab):
            name = ""
            unresolved += 1
        else:
            end = strtab.find(b"\x00", st_name)
            name = strtab[st_name : end if end >= 0 else len(strtab)].decode("utf-8", errors="replace")
        entries.append({
            "index": i,
            "table": table_name,
            "name": name,
            "bind": _SYM_BIND.get(st_info >> 4, str(st_info >> 4)),
            "type": _SYM_TYPE.get(st_info & 0x0F, str(st_info & 0x0F)),
            "visibility": _SYM_VIS.get(st_other & 0x03, str(st_other & 0x03)),
            "shndx": st_shndx,
            "value": st_val,
            "size": st_sz,
        })
    return entries, omitted, unresolved


def symbols_facet(img: ElfImage) -> dict[str, Any]:
    """Extract SHT_SYMTAB and SHT_DYNSYM symbol records with honest coverage tracking."""
    if not img.has_shdrs:
        return make_facet("elf_symbols", availability=FacetAvailability(False, "ELF has no section header table, so SHT_SYMTAB/SHT_DYNSYM cannot be located"))
    sym_secs = [s for s in img.sections if s["type"] in (SHT_SYMTAB, SHT_DYNSYM)]
    if not sym_secs:
        return make_facet("elf_symbols", {"tables": [], "symbol_count": 0, "symbols": []}, coverage=CoverageDeclaration.complete(), item_count=0)
    all_syms: list[dict[str, Any]] = []
    tables: list[str] = []
    omitted_total = 0
    unresolved_total = 0
    for sec in sym_secs:
        tables.append(sec.get("name") or f"type_{sec['type']}")
        entries, omitted, unresolved = _read_sym_entries(img, sec)
        remaining = max(0, img.max_records - len(all_syms))
        if len(entries) > remaining:
            omitted_total += (len(entries) - remaining) + omitted
            entries = entries[:remaining]
        else:
            omitted_total += omitted
        unresolved_total += unresolved
        all_syms.extend(entries)
    if omitted_total > 0 or unresolved_total > 0:
        cov = CoverageDeclaration.partial(omitted_total + unresolved_total, truncated=omitted_total > 0)
    else:
        cov = CoverageDeclaration.complete()
    return make_facet(
        "elf_symbols",
        {
            "tables": tables,
            "symbol_count": len(all_syms),
            "omitted_count": omitted_total,
            "unresolved_count": unresolved_total,
            "symbols": all_syms,
        },
        coverage=cov,
        item_count=len(all_syms),
    )


def _sym_names_for_section(img: ElfImage, sym_sec_idx: int) -> dict[int, str]:
    if sym_sec_idx <= 0 or sym_sec_idx >= len(img.sections):
        return {}
    sec = img.sections[sym_sec_idx]
    if sec["type"] not in (SHT_SYMTAB, SHT_DYNSYM):
        return {}
    entries, _omitted, _unres = _read_sym_entries(img, sec)
    return {e["index"]: e["name"] for e in entries}


def relocations_facet(img: ElfImage) -> dict[str, Any]:
    """Extract SHT_RELA and SHT_REL relocation records with linked symbol resolution."""
    if not img.has_shdrs:
        return make_facet("elf_relocations", availability=FacetAvailability(False, "ELF has no section header table, so SHT_RELA/SHT_REL cannot be located"))
    rel_secs = [s for s in img.sections if s["type"] in (SHT_RELA, SHT_REL)]
    if not rel_secs:
        return make_facet("elf_relocations", {"sections": [], "relocation_count": 0, "relocations": []}, coverage=CoverageDeclaration.complete(), item_count=0)
    sym_cache: dict[int, dict[int, str]] = {}
    relocs: list[dict[str, Any]] = []
    sec_names: list[str] = []
    omitted_total = 0
    unresolved_total = 0
    for sec in rel_secs:
        is_rela = sec["type"] == SHT_RELA
        if img.bits == 64:
            min_ent = 24 if is_rela else 16
            fmt = img.endian + ("QQq" if is_rela else "QQ")
        else:
            min_ent = 12 if is_rela else 8
            fmt = img.endian + ("IIi" if is_rela else "II")
        entsize = sec["entsize"] or min_ent
        if entsize < min_ent:
            raise TargetFailure("malformed", f"ELF relocation entsize {entsize} < {min_ent}", format=FMT, field="sh_entsize")
        sec_name = sec.get("name") or ("rela" if is_rela else "rel")
        sec_names.append(sec_name)
        link_idx = sec["link"]
        if link_idx not in sym_cache:
            sym_cache[link_idx] = _sym_names_for_section(img, link_idx)
        sym_map = sym_cache[link_idx]
        blob = section_blob(img, sec)
        count = len(blob) // entsize
        for i in range(count):
            if len(relocs) >= img.max_records:
                omitted_total += 1
                continue
            vals = unpack_at(fmt, blob, i * entsize, format=FMT, field="Elf_Rel")
            r_offset, r_info = vals[0], vals[1]
            r_addend = vals[2] if is_rela else None
            if img.bits == 64:
                sym_idx = r_info >> 32
                rel_type = r_info & 0xFFFFFFFF
            else:
                sym_idx = r_info >> 8
                rel_type = r_info & 0xFF
            sym_name = sym_map.get(sym_idx) if sym_idx else ""
            if sym_idx and sym_name is None:
                unresolved_total += 1
            relocs.append({
                "section": sec_name,
                "kind": "RELA" if is_rela else "REL",
                "offset": r_offset,
                "type": rel_type,
                "sym_index": sym_idx,
                "symbol": sym_name or "",
                "addend": r_addend,
            })
    if omitted_total > 0 or unresolved_total > 0:
        cov = CoverageDeclaration.partial(omitted_total + unresolved_total, truncated=omitted_total > 0)
    else:
        cov = CoverageDeclaration.complete()
    return make_facet(
        "elf_relocations",
        {
            "sections": sec_names,
            "relocation_count": len(relocs),
            "omitted_count": omitted_total,
            "unresolved_count": unresolved_total,
            "relocations": relocs,
        },
        coverage=cov,
        item_count=len(relocs),
    )
