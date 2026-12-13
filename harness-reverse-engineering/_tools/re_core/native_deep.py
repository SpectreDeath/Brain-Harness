"""Passive Phase 7 native deep forensics orchestrator (unwind, Rich, LoadConfig, initializers, core dumps, drivers)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ._nat_core_match import inspect_elf_core_bytes, match_functions_bytes
from ._nat_meta import extract_kernel_driver_deep, extract_native_initializers, extract_pe_load_config, extract_pe_rich_header
from ._nat_uniffi import inspect_uniffi_bytes
from ._nat_unwind import extract_elf_unwind, extract_macho_function_starts, extract_pe_unwind
from .envelope import CoverageDeclaration, build_envelope, make_artifact, make_facet, make_signature
from .io_guard import Budgets, TargetFailure, bounded_read_bytes, sanitize_path, sha256_file


def _wrap(path: Path, raw: bytes, kind: str, summary: str, facets: dict[str, dict[str, Any]], sigs: list[dict[str, Any]], tool: str, budgets: Budgets) -> dict[str, Any]:
    digest = sha256_file(path, max_bytes=budgets.max_bytes, operation=tool)
    art = make_artifact(sanitize_path(path), digest, len(raw), kind, summary)
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool=tool, budgets=budgets)


def inspect_unwind_ranges(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Extract ELF .eh_frame, PE .pdata, or Mach-O LC_FUNCTION_STARTS unwind ranges."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="unwind")
    if len(raw) >= 4 and raw[:4] == b"\x7fELF":
        res = extract_elf_unwind(raw, max_ranges=b.max_records)
        cov = CoverageDeclaration.partial(scope="container-entries") if res["partial"] else CoverageDeclaration.complete(scope="container-entries")
        cnt = res["range_count"]
    elif len(raw) >= 2 and raw[:2] == b"MZ":
        res = extract_pe_unwind(raw, max_ranges=b.max_records)
        cov = CoverageDeclaration.partial(scope="container-entries") if res["partial"] else CoverageDeclaration.complete(scope="container-entries")
        cnt = res["range_count"]
    elif len(raw) >= 4 and int.from_bytes(raw[:4], "big") in (0xFEEDFACE, 0xCEFAEDFE, 0xFEEDFACF, 0xCFFAEDFE, 0xCAFEBABE, 0xBEBAFECA, 0xCAFEBABF, 0xBFBAFECA):
        res = extract_macho_function_starts(raw, max_ranges=b.max_records)
        cov = CoverageDeclaration.partial(scope="container-entries") if any(s.get("partial") for s in res["slices"]) else CoverageDeclaration.complete(scope="container-entries")
        cnt = sum(s.get("start_count", 0) for s in res["slices"])
    else:
        raise TargetFailure("unrecognized", "Unwind extraction requires ELF, PE, or Mach-O binary", format="binary")
    facets = {"unwind_ranges": make_facet("unwind_ranges", res, coverage=cov, item_count=cnt)}
    return _wrap(p, raw, f"{res['container']}-unwind", f"{res['container'].upper()} unwind ({cnt} entries)", facets, [make_signature("format", "unwind_ranges", {"container": res["container"], "count": cnt})], "binary_forensics.unwind", b)


def inspect_pe_rich_header(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Decode & verify MS PE Rich Header compiler toolchain records."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="pe_rich")
    res = extract_pe_rich_header(raw)
    facets = {"pe_rich_header": make_facet("pe_rich_header", res, item_count=res.get("entry_count", 0))}
    return _wrap(p, raw, "pe-rich-header", f"PE Rich Header (present={res['present']}, valid={res['checksum_valid']})", facets, [make_signature("format", "pe_rich_header", {"valid": res["checksum_valid"]})], "binary_forensics.rich_header", b)


def inspect_pe_load_config(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Extract PE IMAGE_LOAD_CONFIG_DIRECTORY CFG, SEH, and SecurityCookie metadata."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="pe_load_config")
    res = extract_pe_load_config(raw, max_records=b.max_records)
    facets = {"pe_load_config": make_facet("pe_load_config", res)}
    return _wrap(p, raw, "pe-load-config", f"PE Load Config (present={res['present']})", facets, [make_signature("format", "pe_load_config", {"flags": res.get("guard_flags", [])})], "binary_forensics.load_config", b)


def inspect_native_initializers(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Extract pre-main constructors, TLS callbacks, and module initializers across ELF/PE/Mach-O."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="initializers")
    res = extract_native_initializers(raw, max_records=b.max_records)
    facets = {"native_initializers": make_facet("native_initializers", res)}
    return _wrap(p, raw, f"{res['container']}-initializers", f"{res['container'].upper()} initializers (present={res['has_initializers']})", facets, [make_signature("format", "native_initializers", {"has_initializers": res["has_initializers"]})], "binary_forensics.initializers", b)


def inspect_kernel_driver_deep(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Inspect Linux .ko __ksymtab_gpl/aliases or Windows .sys WDM/KMDF/NDIS frameworks."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="driver_deep")
    res = extract_kernel_driver_deep(raw, max_records=b.max_records)
    facets = {"kernel_driver_deep": make_facet("kernel_driver_deep", res)}
    return _wrap(p, raw, res["driver_kind"], f"Kernel driver inspection ({res['driver_kind']})", facets, [make_signature("format", res["driver_kind"], {"is_driver": res["is_driver"]})], "binary_forensics.driver_info", b)


def inspect_elf_core_dump(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Inspect a Linux ELF ET_CORE core dump passively via PT_NOTE."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="core_dump")
    res = inspect_elf_core_bytes(raw, max_records=b.max_records)
    facets = {"elf_core_dump": make_facet("elf_core_dump", res)}
    return _wrap(p, raw, "elf-core-dump", f"ELF core dump ({res['crash_classification']})", facets, [make_signature("crash", res["crash_classification"], {"mapped_files": res["mapped_file_count"]})], "binary_forensics.core_dump", b)


def compare_native_functions(left_path: str | Path, right_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Match stripped native function boundaries and prologue hashes across two builds."""
    b = budgets or Budgets()
    lp, rp = Path(left_path), Path(right_path)
    lraw = bounded_read_bytes(lp, b.max_bytes, operation="match_left")
    rraw = bounded_read_bytes(rp, b.max_bytes, operation="match_right")
    res = match_functions_bytes(lraw, rraw, max_records=b.max_records)
    facets = {"function_matching": make_facet("function_matching", res)}
    return _wrap(lp, lraw, "native-function-match", f"Function match ({res['matched_count']}/{max(res['left_count'], res['right_count'])}, sim={res['similarity_ratio']})", facets, [make_signature("diff", "function_match", {"matched": res["matched_count"], "similarity": res["similarity_ratio"]})], "binary_forensics.match_functions", b)


def inspect_uniffi_library(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Passively inspect UniFFI FFI exports, contract versions, checksums, and uniffi_meta records (#17215)."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="uniffi")
    res = inspect_uniffi_bytes(raw, max_records=b.max_records)
    fd = res["facet"].get("data") or {}
    sigs = [make_signature("uniffi", res["kind"], {"namespaces": fd.get("namespaces", []), "exports": fd.get("export_count", 0)})]
    return _wrap(p, raw, res["kind"], res["summary"], {"uniffi_library": res["facet"]}, sigs, "native_deep.uniffi", b)
