"""Passive firmware & embedded forensics orchestrator."""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

from ._fw_arch import (
    DEFAULT_ARCH_SCAN_BYTES,
    MAX_ARCH_SCAN_BYTES,
    MIN_ARCH_SCAN_BYTES,
    scan_firmware_arch_bytes,
)
from ._fw_containers import (
    UF2_MAGIC_START0,
    UF2_MAGIC_START1,
    has_uefi_nvram_store,
    inspect_image4_bytes,
    inspect_intel_hex_text,
    inspect_srec_text,
    inspect_uefi_fv_bytes,
    inspect_uefi_nvram_bytes,
    inspect_uf2_bytes,
)
from ._fw_dtb import DTBO_MAGIC, FDT_MAGIC, inspect_devicetree_bytes
from ._fw_vectors import inspect_vector_table_bytes
from .envelope import build_envelope, make_artifact
from .io_guard import Budgets, TargetFailure, bounded_read_bytes, sanitize_path, sha256_file


def _envelope_for(
    path: Path,
    raw: bytes,
    kind: str,
    magic_summary: str,
    facets: list[dict[str, Any]],
    signatures: list[dict[str, Any]],
    *,
    tool: str,
    operation: str,
    budgets: Budgets,
) -> dict[str, Any]:
    digest = sha256_file(path, max_bytes=budgets.max_bytes, operation=operation)
    artifact = make_artifact(sanitize_path(path), digest, len(raw), kind, magic_summary)
    facets_map = {f["name"]: f for f in facets}
    return build_envelope(
        artifact=artifact,
        facets=facets_map,
        signatures=signatures,
        tool=tool,
        budgets=budgets,
    )


def inspect_devicetree(path: str | Path, *, operation: str = "devicetree", budgets: Budgets | None = None) -> dict[str, Any]:
    """Inspect a Devicetree FDT (.dtb) or Android DTBO image."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation=operation)
    kind, summary, facets, sigs = inspect_devicetree_bytes(raw, max_records=b.max_records)
    return _envelope_for(p, raw, kind, summary, facets, sigs, tool="firmware_forensics.dtb", operation=operation, budgets=b)


def inspect_vector_table(
    path: str | Path,
    *,
    arch: str,
    base_address: int = 0,
    table_offset: int = 0,
    max_entries: int = 64,
    svd_xml_path: str | Path | None = None,
    operation: str = "vectors",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Inspect an ARM Cortex-M or RISC-V firmware vector table."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation=operation)
    svd_bytes = bounded_read_bytes(Path(svd_xml_path), b.max_member_bytes, operation="read_svd") if svd_xml_path else None
    kind, summary, facets, sigs = inspect_vector_table_bytes(
        raw,
        arch=arch,
        base_address=base_address,
        table_offset=table_offset,
        max_entries=min(max_entries, b.max_records),
        svd_bytes=svd_bytes,
    )
    return _envelope_for(p, raw, kind, summary, facets, sigs, tool="firmware_forensics.vectors", operation=operation, budgets=b)


def inspect_image4(path: str | Path, *, operation: str = "image4", budgets: Budgets | None = None) -> dict[str, Any]:
    """Inspect an Apple Image4 (IMG4 / IM4P / IM4M) DER container."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation=operation)
    kind, summary, facets, sigs = inspect_image4_bytes(raw)
    return _envelope_for(p, raw, kind, summary, facets, sigs, tool="firmware_forensics.image4", operation=operation, budgets=b)


def inspect_uefi_nvram(path: str | Path, *, operation: str = "uefi_nvram", budgets: Budgets | None = None) -> dict[str, Any]:
    """Inspect TianoCore EDK2 variable stores and AMI NVAR chains in UEFI images."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation=operation)
    kind, summary, facets, sigs = inspect_uefi_nvram_bytes(raw, max_records=b.max_records)
    return _envelope_for(p, raw, kind, summary, facets, sigs, tool="firmware_forensics.nvram", operation=operation, budgets=b)


def inspect_firmware_image(path: str | Path, *, operation: str = "firmware_image", budgets: Budgets | None = None) -> dict[str, Any]:
    """Auto-detect and inspect DTB/DTBO, Image4, UEFI _FVH, UF2, Intel HEX, or Motorola S-Record."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation=operation)

    if len(raw) >= 4:
        be32 = struct.unpack_from(">I", raw, 0)[0]
        if be32 in (FDT_MAGIC, DTBO_MAGIC):
            kind, summary, facets, sigs = inspect_devicetree_bytes(raw, max_records=b.max_records)
            return _envelope_for(p, raw, kind, summary, facets, sigs, tool="firmware_forensics.image", operation=operation, budgets=b)

    if len(raw) >= 6 and raw[0] == 0x30 and (b"IMG4" in raw[:32] or b"IM4P" in raw[:32] or b"IM4M" in raw[:32]):
        kind, summary, facets, sigs = inspect_image4_bytes(raw)
        return _envelope_for(p, raw, kind, summary, facets, sigs, tool="firmware_forensics.image", operation=operation, budgets=b)

    if len(raw) >= 72 and raw[40:44] == b"_FVH":
        kind, summary, facets, sigs = inspect_uefi_fv_bytes(raw, max_records=b.max_records)
        return _envelope_for(p, raw, kind, summary, facets, sigs, tool="firmware_forensics.image", operation=operation, budgets=b)

    if len(raw) >= 512 and struct.unpack_from("<II", raw, 0) == (UF2_MAGIC_START0, UF2_MAGIC_START1):
        kind, summary, facets, sigs = inspect_uf2_bytes(raw, max_records=b.max_records)
        return _envelope_for(p, raw, kind, summary, facets, sigs, tool="firmware_forensics.image", operation=operation, budgets=b)

    if has_uefi_nvram_store(raw):
        kind, summary, facets, sigs = inspect_uefi_nvram_bytes(raw, max_records=b.max_records)
        return _envelope_for(p, raw, kind, summary, facets, sigs, tool="firmware_forensics.image", operation=operation, budgets=b)

    head = raw[:512].lstrip()
    if head.startswith(b":"):
        kind, summary, facets, sigs = inspect_intel_hex_text(raw.decode("ascii", errors="replace"), max_records=b.max_records)
        return _envelope_for(p, raw, kind, summary, facets, sigs, tool="firmware_forensics.image", operation=operation, budgets=b)
    if head.startswith(b"S") and len(head) >= 2 and chr(head[1]).isdigit():
        kind, summary, facets, sigs = inspect_srec_text(raw.decode("ascii", errors="replace"), max_records=b.max_records)
        return _envelope_for(p, raw, kind, summary, facets, sigs, tool="firmware_forensics.image", operation=operation, budgets=b)

    raise TargetFailure(
        "unrecognized",
        "Could not match Devicetree, Image4, UEFI _FVH, UF2, Intel HEX, or Motorola S-Record header",
        format="firmware",
        path=sanitize_path(p),
    )


def inspect_firmware_arch_candidates(
    path: str | Path,
    *,
    max_scan_bytes: int = DEFAULT_ARCH_SCAN_BYTES,
    operation: str = "arch_candidates",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Run passive firmware CPU, endianness, and load-base candidate detectors on a binary image."""
    if not (MIN_ARCH_SCAN_BYTES <= max_scan_bytes <= MAX_ARCH_SCAN_BYTES):
        raise TargetFailure(
            "selection",
            f"max_scan_bytes {max_scan_bytes} must be between {MIN_ARCH_SCAN_BYTES} and {MAX_ARCH_SCAN_BYTES}",
            format="firmware-arch-candidates",
            field="max_scan_bytes",
        )
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation=operation)
    kind, summary, facets, sigs = scan_firmware_arch_bytes(
        raw,
        max_scan_bytes=max_scan_bytes,
        max_records=b.max_records,
    )
    return _envelope_for(
        p,
        raw,
        kind,
        summary,
        facets,
        sigs,
        tool="firmware_forensics.arch_candidates",
        operation=operation,
        budgets=b,
    )
