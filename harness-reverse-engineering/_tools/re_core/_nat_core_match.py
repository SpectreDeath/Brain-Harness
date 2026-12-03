"""Passive ELF core-dump forensics (recorded-crashes) & stripped cross-build function matching."""

from __future__ import annotations

import hashlib
import struct
from typing import Any

from ._bin_elf import PT_NOTE, parse_elf
from ._nat_unwind import extract_elf_unwind, extract_macho_function_starts, extract_pe_unwind
from .io_guard import TargetFailure, sanitize_path

ET_CORE = 4
NT_PRSTATUS = 1
NT_PRPSINFO = 3
NT_AUXV = 6
NT_FILE = 0x46494C45

_LINUX_SIGNALS = {
    4: "SIGILL",
    5: "SIGTRAP",
    6: "SIGABRT",
    7: "SIGBUS",
    8: "SIGFPE",
    11: "SIGSEGV",
    31: "SIGSYS",
}


def inspect_elf_core_bytes(data: bytes, *, max_records: int = 10_000) -> dict[str, Any]:
    """Parse Linux ELF ET_CORE PT_NOTE notes (NT_PRSTATUS, NT_PRPSINFO, NT_FILE, NT_AUXV)."""
    img = parse_elf(data, max_records)
    if img.e_type != ET_CORE:
        raise TargetFailure("selection", f"Expected ET_CORE (4), got e_type={img.e_type}", format="elf-core")

    e = img.endian
    word_fmt = e + ("Q" if img.bits == 64 else "I")
    word_sz = 8 if img.bits == 64 else 4

    mapped_files: list[dict[str, Any]] = []
    prpsinfo: dict[str, Any] | None = None
    signals: list[dict[str, Any]] = []
    auxv_count = 0
    note_counts: dict[str, int] = {}

    for seg in img.segments:
        if seg["type"] != PT_NOTE:
            continue
        blob = img.data[seg["offset"] : seg["offset"] + seg["filesz"]]
        pos = 0
        while pos + 12 <= len(blob):
            namesz, descsz, ntype = struct.unpack_from(e + "III", blob, pos)
            pos += 12
            name_pad = (namesz + 3) & ~3
            desc_pad = (descsz + 3) & ~3
            if pos + name_pad + desc_pad > len(blob):
                break
            name = blob[pos : pos + namesz].rstrip(b"\x00").decode("utf-8", errors="replace")
            desc = blob[pos + name_pad : pos + name_pad + descsz]
            pos += name_pad + desc_pad
            key = f"{name}:0x{ntype:x}"
            note_counts[key] = note_counts.get(key, 0) + 1

            if name == "CORE" and ntype == NT_FILE and len(desc) >= 2 * word_sz:
                cnt, _page_sz = struct.unpack_from(word_fmt + word_fmt[-1], desc, 0)
                hdr_off = 2 * word_sz
                tbl_sz = min(cnt, max_records) * 3 * word_sz
                str_off = hdr_off + cnt * 3 * word_sz
                if str_off <= len(desc):
                    str_cur = str_off
                    for i in range(min(cnt, max_records)):
                        start_va, end_va, foff = struct.unpack_from(e + (word_fmt[-1] * 3), desc, hdr_off + i * 3 * word_sz)
                        nul = desc.find(b"\x00", str_cur)
                        fname = desc[str_cur:nul].decode("utf-8", errors="replace") if nul >= 0 else ""
                        str_cur = (nul + 1) if nul >= 0 else len(desc)
                        mapped_files.append({
                            "start": f"0x{start_va:x}",
                            "end": f"0x{end_va:x}",
                            "file_offset": foff,
                            "path": sanitize_path(fname) if fname else "",
                        })
            elif name == "CORE" and ntype == NT_PRSTATUS and len(desc) >= 16:
                si_signo = struct.unpack_from(e + "i", desc, 0)[0]
                cursig_off = 12
                cursig = struct.unpack_from(e + "H", desc, cursig_off)[0] if cursig_off + 2 <= len(desc) else si_signo
                sig = cursig or si_signo
                signals.append({"signal": sig, "name": _LINUX_SIGNALS.get(sig, f"SIG_{sig}")})
            elif name == "CORE" and ntype == NT_PRPSINFO and len(desc) >= 48:
                # Extract printable command/args slice without machine path leaks
                tail = desc[24:].split(b"\x00")
                tokens = [sanitize_path(t.decode("utf-8", errors="replace")) for t in tail if t and all(0x20 <= b <= 0x7E for b in t)]
                prpsinfo = {"tokens": tokens[:8]}
            elif name == "CORE" and ntype == NT_AUXV:
                auxv_count += len(desc) // (2 * word_sz)

    primary_sig = next((s["name"] for s in signals if s["signal"] > 0), "unclassified")
    return {
        "container": "elf-core",
        "bits": img.bits,
        "crash_classification": primary_sig,
        "signals": signals,
        "prpsinfo": prpsinfo,
        "mapped_file_count": len(mapped_files),
        "mapped_files": mapped_files,
        "auxv_entries": auxv_count,
        "note_counts": note_counts,
    }


def _collect_fn_fingerprints(data: bytes, max_records: int) -> tuple[str, list[dict[str, Any]]]:
    """Extract normalized function address/size/prologue hashes across ELF, PE, Mach-O."""
    if len(data) >= 4 and data[:4] == b"\x7fELF":
        img = parse_elf(data, max_records)
        unw = extract_elf_unwind(data, max_ranges=max_records)
        out: list[dict[str, Any]] = []
        for idx, r in enumerate(unw["ranges"][:max_records]):
            va = r["start"]
            sz = r["size"]
            foff = next((s["offset"] + (va - s["vaddr"]) for s in img.segments if s["type"] == 1 and s["vaddr"] <= va < s["vaddr"] + s["filesz"]), None)
            pro = data[foff : foff + min(16, sz or 16)] if foff is not None else b""
            out.append({
                "id": f"fn_{idx}",
                "address": r["start_hex"],
                "size": sz,
                "prologue_hash": hashlib.sha256(pro).hexdigest()[:16] if pro else None,
            })
        return "elf", out

    if len(data) >= 2 and data[:2] == b"MZ":
        from ._bin_pe import parse_pe, rva_to_offset

        img = parse_pe(data, max_records)
        unw = extract_pe_unwind(data, max_ranges=max_records)
        out = []
        for idx, r in enumerate(unw["ranges"][:max_records]):
            brva = int(r["begin_rva"], 16)
            foff = rva_to_offset(img, brva)
            pro = data[foff : foff + 16] if foff is not None else b""
            out.append({
                "id": f"fn_{idx}",
                "address": r["begin_rva"],
                "size": r.get("size"),
                "prologue_hash": hashlib.sha256(pro).hexdigest()[:16] if pro else None,
            })
        return "pe", out

    fn = extract_macho_function_starts(data, max_ranges=max_records)
    starts = fn["slices"][0]["starts"] if fn["slices"] else []
    out = [{"id": f"fn_{idx}", "address": s["address_hex"], "size": None, "prologue_hash": None} for idx, s in enumerate(starts[:max_records])]
    return "macho", out


def match_functions_bytes(left_data: bytes, right_data: bytes, *, max_records: int = 10_000) -> dict[str, Any]:
    """Compare stripped function signatures (prologue hash + size) across two builds."""
    l_fmt, l_fns = _collect_fn_fingerprints(left_data, max_records)
    r_fmt, r_fns = _collect_fn_fingerprints(right_data, max_records)

    r_by_key: dict[tuple[Any, Any], list[dict[str, Any]]] = {}
    for rf in r_fns:
        key = (rf["prologue_hash"], rf["size"]) if rf["prologue_hash"] else (rf["address"], rf["size"])
        r_by_key.setdefault(key, []).append(rf)

    matched: list[dict[str, Any]] = []
    left_only: list[dict[str, Any]] = []
    used_r: set[int] = set()
    for lf in l_fns:
        key = (lf["prologue_hash"], lf["size"]) if lf["prologue_hash"] else (lf["address"], lf["size"])
        cands = r_by_key.get(key) or []
        hit = next((c for c in cands if id(c) not in used_r), None)
        if hit is not None:
            used_r.add(id(hit))
            matched.append({"left": lf["address"], "right": hit["address"], "size": lf["size"], "prologue_hash": lf["prologue_hash"]})
        else:
            left_only.append(lf)

    right_only = [rf for rf in r_fns if id(rf) not in used_r]
    denom = max(len(l_fns), len(r_fns), 1)
    return {
        "left_format": l_fmt,
        "right_format": r_fmt,
        "left_count": len(l_fns),
        "right_count": len(r_fns),
        "matched_count": len(matched),
        "similarity_ratio": round(len(matched) / denom, 4),
        "matched": matched[:500],
        "left_only": left_only[:200],
        "right_only": right_only[:200],
    }
