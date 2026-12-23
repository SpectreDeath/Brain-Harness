"""Deep, stdlib-only static binary forensics module for ELF, PE, Mach-O, and Go/Rust SBOMs.

Small public interface:
  inspect_binary(path, *, operation="inspect", budgets=None)
  analyze_hardening(path, *, budgets=None)
  analyze_pe_forensics(path, *, budgets=None)
  analyze_elf_forensics(path, *, budgets=None)
  extract_binary_sbom(path, *, budgets=None)
  to_cyclonedx(sbom_facet_or_envelope)
"""

from __future__ import annotations

from collections import Counter
import math
import os
from pathlib import Path
from typing import Any

from . import _bin_elf, _bin_evm, _bin_macho, _bin_pe, _bin_sbom, _bin_wasm
from .envelope import (
    CoverageDeclaration,
    FacetAvailability,
    build_envelope,
    make_artifact,
    make_facet,
    make_signature,
    sha256_hex,
)
from .io_guard import Budgets, TargetFailure, bounded_read_bytes

PLUGIN = "re_core.binary_forensics"


def _shannon_entropy(data: bytes | memoryview) -> float:
    n = len(data)
    if n == 0:
        return 0.0
    counts = Counter(data)
    return round(-sum((c / n) * math.log2(c / n) for c in counts.values()), 4)


def _section_entropy_facet(entries: list[dict[str, Any]], *, max_records: int, unavailable_reason: str | None = None) -> dict[str, Any]:
    """Compute per-section Shannon entropy [0.0, 8.0] with honest coverage for unbacked/omitted sections."""
    if unavailable_reason:
        return make_facet("section_entropy", availability=FacetAvailability(False, unavailable_reason))
    rows: list[dict[str, Any]] = []
    omitted = 0
    high_count = 0
    max_ent = 0.0
    for idx, sec in enumerate(entries):
        if idx >= max_records:
            omitted += 1
            continue
        blob = sec.get("data")
        sz = int(sec.get("size") or 0)
        if blob is None:
            omitted += 1
            rows.append({
                "name": sec.get("name") or f"sec_{idx}",
                "offset": int(sec.get("offset") or 0),
                "size": sz,
                "entropy": None,
                "packed_suspect": None,
                "reason": sec.get("reason") or "section bytes unavailable",
            })
            continue
        ent = _shannon_entropy(blob)
        packed = len(blob) >= 64 and ent >= 7.2
        if packed:
            high_count += 1
        if ent > max_ent:
            max_ent = ent
        rows.append({
            "name": sec.get("name") or f"sec_{idx}",
            "offset": int(sec.get("offset") or 0),
            "size": len(blob),
            "entropy": ent,
            "packed_suspect": packed,
        })
    truncated = len(entries) > max_records
    cov = CoverageDeclaration.partial(omitted, truncated=truncated) if (omitted or truncated) else CoverageDeclaration.complete()
    return make_facet(
        "section_entropy",
        {
            "section_count": len(rows),
            "max_entropy": max_ent,
            "high_entropy_section_count": high_count,
            "packed_suspect": high_count > 0,
            "sections": rows,
        },
        coverage=cov,
        item_count=len(rows),
    )


def _detect_format(data: bytes) -> str:
    if data.startswith(b"\x7fELF"):
        return "elf"
    if data.startswith(b"MZ"):
        return "pe"
    if _bin_macho.is_macho_magic(data):
        return "macho"
    if data.startswith(b"\x00asm\x01\x00\x00\x00"):
        return "wasm"
    raise TargetFailure(
        "unrecognized",
        "bytes do not match ELF, PE, Mach-O, or WebAssembly magic headers",
        format="binary",
        related_operations=["inspect", "hardening", "sbom"],
    )


def _read_and_detect(path: str | os.PathLike[str], operation: str, budgets: Budgets | None) -> tuple[Path, bytes, str, Budgets]:
    b = budgets or Budgets()
    p = Path(path)
    data = bounded_read_bytes(p, b.max_bytes, operation=operation)
    fmt = _detect_format(data)
    return p, data, fmt, b


def analyze_hardening(path: str | os.PathLike[str], *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Inspect ELF, PE, or Mach-O binary mitigations (PIE/ASLR, NX/DEP, RELRO, CFG, CET/BTI, cryptid)."""
    p, data, fmt, b = _read_and_detect(path, "hardening", budgets)
    sha = sha256_hex(data)
    facets: dict[str, dict[str, Any]] = {}
    sigs: list[dict[str, Any]] = []

    if fmt == "elf":
        img = _bin_elf.parse_elf(data, b.max_records)
        h = _bin_elf.hardening_facet(img)
        facets["hardening"] = h
        kind, summary, mime = "elf", "ELF Binary", "application/x-executable"
    elif fmt == "pe":
        img = _bin_pe.parse_pe(data, b.max_records)
        h = _bin_pe.hardening_facet(img)
        facets["hardening"] = h
        kind = "pe_managed" if h["data"]["is_managed_clr"] else "pe_native"
        summary = "Windows PE32/PE32+ Binary"
        mime = "application/x-msdownload"
    elif fmt == "macho":
        parsed = _bin_macho.parse_macho(data, b.max_records)
        h = _bin_macho.hardening_facet(parsed)
        facets["hardening"] = h
        kind, summary, mime = "macho", "Mach-O Binary", "application/x-mach-binary"
    else:
        raise TargetFailure("unsupported", f"hardening inspection is not applicable to {fmt}", operation="hardening", path=p, format=fmt)

    sigs.append(make_signature("binary_hardening", kind, {"pie": h["data"].get("pie", h["data"].get("aslr")), "nx": h["data"].get("nx", h["data"].get("dep_nx"))}))
    artifact = make_artifact(str(p), sha, len(data), kind, summary, mime_type=mime)
    return build_envelope(artifact=artifact, facets=facets, signatures=sigs, tool="binary_hardening", plugin=PLUGIN, budgets=b)


def analyze_pe_forensics(path: str | os.PathLike[str], *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Inspect PE imports, delay imports, imphash, overlay, and WIN_CERTIFICATE entries."""
    p, data, fmt, b = _read_and_detect(path, "pe-forensics", budgets)
    if fmt != "pe":
        raise TargetFailure("unrecognized", f"expected PE binary, got {fmt}", operation="pe-forensics", path=p, format="pe")
    img = _bin_pe.parse_pe(data, b.max_records)
    h = _bin_pe.hardening_facet(img)
    imp = _bin_pe.imports_facet(img)
    exp = _bin_pe.exports_facet(img)
    certs, overlay = _bin_pe.overlay_and_certs_facet(img)
    pe_sec_entries = [
        {
            "name": s["name"],
            "offset": s["raw_offset"],
            "size": s["raw_size"],
            "data": img.data[s["raw_offset"] : s["raw_offset"] + s["raw_size"]] if s["raw_size"] else b"",
        }
        for s in img.sections
    ]
    ent = _section_entropy_facet(pe_sec_entries, max_records=b.max_records)

    sigs: list[dict[str, Any]] = []
    if imp.get("data") and imp["data"].get("imphash"):
        sigs.append(make_signature("pe_imphash", imp["data"]["imphash"], {"dll_count": imp["data"]["import_dll_count"]}))
    for entry in (imp.get("data") or {}).get("imports") or []:
        sigs.append(make_signature("pe_import_dll", entry["dll"], {"count": len(entry["functions"])}))
    for ex in ((exp.get("data") or {}).get("exports") or [])[:64]:
        if ex.get("name"):
            sigs.append(make_signature("pe_export", ex["name"], {"ordinal": ex["ordinal"]}))

    kind = "pe_managed" if h["data"]["is_managed_clr"] else "pe_native"
    artifact = make_artifact(str(p), sha256_hex(data), len(data), kind, "Windows PE32/PE32+ Binary", mime_type="application/x-msdownload")
    return build_envelope(
        artifact=artifact,
        facets={
            "hardening": h,
            "pe_imports": imp,
            "pe_exports": exp,
            "pe_certificates": certs,
            "pe_overlay": overlay,
            "section_entropy": ent,
        },
        signatures=sigs,
        tool="pe_forensics",
        plugin=PLUGIN,
        budgets=b,
    )


def analyze_macho_forensics(path: str | os.PathLike[str], *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Inspect Mach-O hardening, dylibs, rpaths, UUID, LC_MAIN, code-signature bounds, LC_SYMTAB, and section entropy."""
    p, data, fmt, b = _read_and_detect(path, "macho-forensics", budgets)
    if fmt != "macho":
        raise TargetFailure("unrecognized", f"expected Mach-O binary, got {fmt}", operation="macho-forensics", path=p, format="macho")
    parsed = _bin_macho.parse_macho(data, b.max_records)
    h = _bin_macho.hardening_facet(parsed)
    lc = _bin_macho.load_commands_facet(parsed)
    sec_entries: list[dict[str, Any]] = []
    for idx, sl in enumerate(parsed.get("slices") or []):
        for s in sl.get("_section_meta") or []:
            label = f"slice{idx}:{s['name']}" if parsed.get("universal") else s["name"]
            sec_entries.append({**s, "name": label})
    ent = _section_entropy_facet(sec_entries, max_records=b.max_records)

    sigs: list[dict[str, Any]] = []
    for sl in (lc.get("data") or {}).get("slices") or []:
        if sl.get("uuid"):
            sigs.append(make_signature("macho_uuid", sl["uuid"], {"cpu_type": sl.get("cpu_type")}))
        for d in sl.get("dylibs") or []:
            sigs.append(make_signature("macho_dylib", d["name"], {"kind": d["kind"]}))

    artifact = make_artifact(str(p), sha256_hex(data), len(data), "macho", "Mach-O Binary", mime_type="application/x-mach-binary")
    return build_envelope(
        artifact=artifact,
        facets={"hardening": h, "macho_load_commands": lc, "section_entropy": ent},
        signatures=sigs,
        tool="macho_forensics",
        plugin=PLUGIN,
        budgets=b,
    )


def analyze_elf_forensics(path: str | os.PathLike[str], *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Inspect ELF dynamic deps, DT_SONAME/RPATH/RUNPATH, PT_NOTE/SHT_NOTE, and .ko module metadata."""
    p, data, fmt, b = _read_and_detect(path, "elf-forensics", budgets)
    if fmt != "elf":
        raise TargetFailure("unrecognized", f"expected ELF binary, got {fmt}", operation="elf-forensics", path=p, format="elf")
    img = _bin_elf.parse_elf(data, b.max_records)
    h = _bin_elf.hardening_facet(img)
    dyn = _bin_elf.dynamic_facet(img)
    notes = _bin_elf.notes_facet(img)
    ko = _bin_elf.kernel_module_facet(img)
    syms = _bin_elf.symbols_facet(img)
    relocs = _bin_elf.relocations_facet(img)
    elf_sec_entries = [
        {
            "name": s["name"] or f"sh_{idx}",
            "offset": s["offset"],
            "size": s["size"],
            "data": _bin_elf.section_blob(img, s) if s["type"] != _bin_elf.SHT_NOBITS else b"",
        }
        for idx, s in enumerate(img.sections)
        if s["type"] != 0
    ]
    ent = _section_entropy_facet(
        elf_sec_entries,
        max_records=b.max_records,
        unavailable_reason=None if img.has_shdrs else "ELF has no section header table, so per-section entropy cannot be computed",
    )

    sigs: list[dict[str, Any]] = []
    for lib in (dyn.get("data") or {}).get("needed") or []:
        sigs.append(make_signature("elf_needed", lib, {}))
    if (notes.get("data") or {}).get("build_id"):
        sigs.append(make_signature("elf_build_id", notes["data"]["build_id"], {}))

    artifact = make_artifact(str(p), sha256_hex(data), len(data), "elf", "ELF Binary", mime_type="application/x-executable")
    return build_envelope(
        artifact=artifact,
        facets={
            "hardening": h,
            "elf_dynamic": dyn,
            "elf_notes": notes,
            "kernel_module": ko,
            "elf_symbols": syms,
            "elf_relocations": relocs,
            "section_entropy": ent,
        },
        signatures=sigs,
        tool="elf_forensics",
        plugin=PLUGIN,
        budgets=b,
    )


def extract_binary_sbom(path: str | os.PathLike[str], *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Extract Go buildinfo and Rust cargo-auditable `.dep-v0` SBOM data from ELF/PE/Mach-O/WASM."""
    p, data, fmt, b = _read_and_detect(path, "sbom", budgets)
    go_hint: bytes | None = None
    dep_v0: bytes | None = None
    unavail_reason: str | None = None

    if fmt == "elf":
        img = _bin_elf.parse_elf(data, b.max_records)
        _, go_hint, _ = _bin_elf.section_bytes(img, ".go.buildinfo")
        st, dep_v0, reason = _bin_elf.section_bytes(img, ".dep-v0")
        if st == "unknown" and go_hint is None and _bin_sbom.GO_MAGIC not in data:
            unavail_reason = reason
    elif fmt == "pe":
        img = _bin_pe.parse_pe(data, b.max_records)
        _, dep_v0, _ = _bin_pe.section_bytes(img, ".dep-v0")
    elif fmt == "macho":
        parsed = _bin_macho.parse_macho(data, b.max_records)
        _, dep_v0, _ = _bin_macho.section_bytes(parsed, "__DATA/.dep-v0")
    elif fmt == "wasm":
        dep_v0 = _bin_sbom.extract_wasm_custom_section(data, ".dep-v0")

    go_info = _bin_sbom.extract_go_buildinfo(data, section_hint=go_hint)
    rust_info = _bin_sbom.parse_cargo_auditable(dep_v0, max_bytes=min(b.max_bytes, _bin_sbom.DEFAULT_DECOMPRESS_CAP)) if dep_v0 is not None else None
    toolchains = _bin_sbom.detect_toolchain_markers(data)
    facet = _bin_sbom.sbom_facet(go_info=go_info, rust_info=rust_info, toolchains=toolchains, unavailable_reason=None if toolchains else unavail_reason)

    sigs: list[dict[str, Any]] = []
    if go_info:
        for dep in go_info.get("dependencies") or []:
            sigs.append(make_signature("go_dep", dep["name"], {"version": dep.get("version", "")}))
    if rust_info:
        for pkg in rust_info.get("packages") or []:
            sigs.append(make_signature("cargo_pkg", pkg["name"], {"version": pkg.get("version", "")}))
    for tc in toolchains:
        sigs.append(make_signature("compiler_toolchain", tc["toolchain"], {"markers": tc["markers"]}))

    artifact = make_artifact(str(p), sha256_hex(data), len(data), fmt, f"{fmt.upper()} Binary")
    return build_envelope(artifact=artifact, facets={"sbom": facet}, signatures=sigs, tool="binary_sbom", plugin=PLUGIN, budgets=b)


def to_cyclonedx(sbom_facet_or_envelope: dict[str, Any]) -> dict[str, Any]:
    """Export a binary SBOM facet or envelope as CycloneDX 1.5 JSON."""
    return _bin_sbom.to_cyclonedx(sbom_facet_or_envelope)


def analyze_wasm_forensics(path: str | os.PathLike[str], *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Inspect a WebAssembly module passively: sections, custom metadata, imports, exports, and SBOM."""
    p, data, fmt, b = _read_and_detect(path, "wasm-forensics", budgets)
    if fmt != "wasm":
        raise TargetFailure("unrecognized", f"expected WebAssembly module, got {fmt}", operation="wasm-forensics", path=p, format="wasm")
    parsed = _bin_wasm.parse_wasm_module(data, b.max_records)
    facets = _bin_wasm.wasm_facets(parsed)
    sbom_env = extract_binary_sbom(p, budgets=b)
    facets["sbom"] = sbom_env["facets"]["sbom"]

    sigs: list[dict[str, Any]] = []
    seen_mods: set[str] = set()
    for imp in parsed["imports"]:
        if imp["module"] not in seen_mods:
            seen_mods.add(imp["module"])
            sigs.append(make_signature("wasm_import_module", imp["module"], {}))
    for exp in parsed["exports"][:64]:
        sigs.append(make_signature("wasm_export", exp["name"], {"kind": exp["kind"]}))
    for cust in parsed["custom_sections"][:32]:
        sigs.append(make_signature("wasm_custom_section", cust["name"], {"payload_size": cust["payload_size"]}))
    sigs.extend(sbom_env["signatures"])

    artifact = make_artifact(str(p), sha256_hex(data), len(data), "wasm", "WebAssembly Module", mime_type="application/wasm")
    return build_envelope(artifact=artifact, facets=facets, signatures=sigs, tool="wasm_forensics", plugin=PLUGIN, budgets=b)


def analyze_evm_bytecode(path: str | os.PathLike[str], *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Passively scan raw or hex EVM bytecode for PUSH4 dispatcher selectors, security opcodes, and CBOR metadata."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="evm-forensics")
    parsed = _bin_evm.parse_evm_bytecode(raw, b.max_records)
    facets = _bin_evm.evm_facets(parsed)

    sigs: list[dict[str, Any]] = []
    for sel in parsed["selectors"][:64]:
        sigs.append(make_signature("evm_selector", sel["selector"], {"pattern": sel["pattern"], "inferred": True}))
    for sec in parsed["security_opcodes"]:
        sigs.append(make_signature("evm_security_opcode", sec["opcode"], {"count": sec["count"]}))

    artifact = make_artifact(
        str(p),
        sha256_hex(raw),
        len(raw),
        "evm_bytecode",
        "Ethereum Virtual Machine Bytecode",
        mime_type="application/octet-stream",
    )
    return build_envelope(artifact=artifact, facets=facets, signatures=sigs, tool="evm_bytecode", plugin=PLUGIN, budgets=b)


def inspect_binary(path: str | os.PathLike[str], *, operation: str = "inspect", budgets: Budgets | None = None) -> dict[str, Any]:
    """Unified entry point dispatching ELF, PE, Mach-O, or WASM forensics into one envelope."""
    p, data, fmt, b = _read_and_detect(path, operation, budgets)
    sha = sha256_hex(data)
    facets: dict[str, dict[str, Any]] = {}
    sigs: list[dict[str, Any]] = []

    if fmt == "elf":
        env_elf = analyze_elf_forensics(p, budgets=b)
        facets.update(env_elf["facets"])
        sigs.extend(env_elf["signatures"])
        kind, summary, mime = "elf", "ELF Binary", "application/x-executable"
    elif fmt == "pe":
        env_pe = analyze_pe_forensics(p, budgets=b)
        facets.update(env_pe["facets"])
        sigs.extend(env_pe["signatures"])
        kind = env_pe["artifact"]["detected_kind"]
        summary = "Windows PE32/PE32+ Binary"
        mime = "application/x-msdownload"
    elif fmt == "macho":
        env_macho = analyze_macho_forensics(p, budgets=b)
        facets.update(env_macho["facets"])
        sigs.extend(env_macho["signatures"])
        kind, summary, mime = "macho", "Mach-O Binary", "application/x-mach-binary"
    else:
        facets["hardening"] = make_facet("hardening", availability=FacetAvailability(False, "ELF/PE/Mach-O hardening flags do not apply to WASM"))
        env_wasm = analyze_wasm_forensics(p, budgets=b)
        facets.update(env_wasm["facets"])
        sigs.extend(env_wasm["signatures"])
        kind, summary, mime = "wasm", "WebAssembly Module", "application/wasm"

    if fmt != "wasm":
        sbom_env = extract_binary_sbom(p, budgets=b)
        facets["sbom"] = sbom_env["facets"]["sbom"]
        sigs.extend(sbom_env["signatures"])

    artifact = make_artifact(str(p), sha, len(data), kind, summary, mime_type=mime)
    return build_envelope(artifact=artifact, facets=facets, signatures=sigs, tool="binary_forensics", plugin=PLUGIN, budgets=b)
