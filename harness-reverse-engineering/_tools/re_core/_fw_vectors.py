"""Passive firmware vector table parser (ARM Cortex-M & RISC-V mtvec/CLIC) + CMSIS-SVD IRQ binder."""

from __future__ import annotations

import struct
from collections import defaultdict
from typing import Any

from ._pkg_archives import safe_parse_xml
from .envelope import CoverageDeclaration, FacetAvailability, make_facet, make_signature
from .io_guard import TargetFailure

_CORTEX_M_ARCHES: dict[str, dict[str, Any]] = {
    "armv6-m": {"reserved": {7, 8, 9, 10, 13}, "min_vtor_align": 128},
    "cortex-m0": {"reserved": {7, 8, 9, 10, 13}, "min_vtor_align": 128},
    "armv7-m": {"reserved": {7, 8, 9, 10, 13}, "min_vtor_align": 128},
    "cortex-m3": {"reserved": {7, 8, 9, 10, 13}, "min_vtor_align": 128},
    "armv7e-m": {"reserved": {7, 8, 9, 10, 13}, "min_vtor_align": 128},
    "cortex-m4": {"reserved": {7, 8, 9, 10, 13}, "min_vtor_align": 128},
    "cortex-m7": {"reserved": {7, 8, 9, 10, 13}, "min_vtor_align": 128},
    "armv8-m.base": {"reserved": {7, 8, 9, 10, 13}, "min_vtor_align": 128},
    "cortex-m23": {"reserved": {7, 8, 9, 10, 13}, "min_vtor_align": 128},
    "armv8-m.main": {"reserved": {8, 9, 10, 13}, "min_vtor_align": 128},
    "cortex-m33": {"reserved": {8, 9, 10, 13}, "min_vtor_align": 128},
    "armv8.1-m.main": {"reserved": {8, 9, 10, 13}, "min_vtor_align": 128},
}

_RISCV_ARCHES = frozenset({
    "riscv32-mtvec",
    "riscv64-mtvec",
    "riscv32-clic",
    "riscv64-clic",
    "rv32-mtvec",
    "rv64-mtvec",
    "rv32-clic",
    "rv64-clic",
})

_CORTEX_M_SYSTEM_EXCEPTIONS = {
    0: "Initial_MSP",
    1: "Reset",
    2: "NMI",
    3: "HardFault",
    4: "MemManage",
    5: "BusFault",
    6: "UsageFault",
    7: "SecureFault",
    11: "SVCall",
    12: "DebugMonitor",
    14: "PendSV",
    15: "SysTick",
}


def parse_cmsis_svd(svd_bytes: bytes) -> dict[int, list[str]]:
    """Safely parse CMSIS-SVD XML and map external IRQ numbers -> interrupt names."""
    root = safe_parse_xml(svd_bytes, format="cmsis-svd", field="svd_xml")
    mapping: dict[int, list[str]] = defaultdict(list)
    for irq_elem in root.iter():
        tag = irq_elem.tag.split("}")[-1]
        if tag != "interrupt":
            continue
        name = None
        val_txt = None
        for child in irq_elem:
            ctag = child.tag.split("}")[-1]
            if ctag == "name" and child.text:
                name = child.text.strip()
            elif ctag == "value" and child.text:
                val_txt = child.text.strip()
        if not name or not val_txt:
            continue
        try:
            irq_num = int(val_txt, 0)
        except ValueError:
            continue
        if irq_num >= 0 and name not in mapping[irq_num]:
            mapping[irq_num].append(name)
    return dict(mapping)


def _sign_extend(val: int, bits: int) -> int:
    sign = 1 << (bits - 1)
    return (val ^ sign) - sign


def _decode_riscv_mtvec_slot(word: int, slot_pc: int) -> dict[str, Any]:
    """Decode JAL, C.J (low 16 bits), or unknown 32-bit instruction in an mtvec table."""
    low16 = word & 0xFFFF
    opcode = word & 0x7F
    if opcode == 0x6F:
        # JAL rd, imm[20|10:1|11|19:12]
        imm20 = (word >> 31) & 1
        imm10_1 = (word >> 21) & 0x3FF
        imm11 = (word >> 20) & 1
        imm19_12 = (word >> 12) & 0xFF
        imm = (imm20 << 20) | (imm19_12 << 12) | (imm11 << 11) | (imm10_1 << 1)
        offset = _sign_extend(imm, 21)
        rd = (word >> 7) & 0x1F
        return {
            "kind": "jal",
            "rd": rd,
            "offset": offset,
            "target": f"0x{(slot_pc + offset) & 0xFFFFFFFFFFFFFFFF:x}",
        }
    # Compressed C.J: op == 0b01 (bits 1:0 == 1), funct3 == 0b101 (bits 15:13 == 5)
    if (low16 & 0x3) == 0x1 and ((low16 >> 13) & 0x7) == 0x5:
        b11 = (low16 >> 12) & 1
        b4 = (low16 >> 11) & 1
        b9_8 = (low16 >> 9) & 0x3
        b10 = (low16 >> 8) & 1
        b6 = (low16 >> 7) & 1
        b7 = (low16 >> 6) & 1
        b3_1 = (low16 >> 3) & 0x7
        b5 = (low16 >> 2) & 1
        imm = (b11 << 11) | (b10 << 10) | (b9_8 << 8) | (b7 << 7) | (b6 << 6) | (b5 << 5) | (b4 << 4) | (b3_1 << 1)
        offset = _sign_extend(imm, 12)
        return {
            "kind": "c.j",
            "offset": offset,
            "target": f"0x{(slot_pc + offset) & 0xFFFFFFFFFFFFFFFF:x}",
        }
    return {"kind": "unknown", "raw": f"0x{word:08x}", "target": None}


def inspect_vector_table_bytes(
    data: bytes,
    *,
    arch: str,
    base_address: int = 0,
    table_offset: int = 0,
    max_entries: int = 64,
    svd_bytes: bytes | None = None,
) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Decode Cortex-M or RISC-V firmware vector tables into canonical facets."""
    norm_arch = arch.strip().lower()
    if norm_arch not in _CORTEX_M_ARCHES and norm_arch not in _RISCV_ARCHES:
        raise TargetFailure(
            "selection",
            f"Unsupported vector table architecture {arch!r}",
            format="vector_table",
        )
    if table_offset < 0 or table_offset >= len(data):
        raise TargetFailure("selection", f"table_offset {table_offset} out of bounds for {len(data)} bytes", format="vector_table", offset=table_offset)
    if max_entries <= 0:
        raise TargetFailure("selection", f"max_entries must be positive, got {max_entries}", format="vector_table")

    irq_names: dict[int, list[str]] = parse_cmsis_svd(svd_bytes) if svd_bytes else {}
    entries: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []
    handlers_to_slots: dict[str, list[str]] = defaultdict(list)

    if norm_arch in _CORTEX_M_ARCHES:
        profile = _CORTEX_M_ARCHES[norm_arch]
        avail_slots = (len(data) - table_offset) // 4
        if avail_slots < 2:
            raise TargetFailure("truncated", "Cortex-M vector table needs at least 8 bytes (MSP + Reset)", format="vector_table", offset=table_offset)
        count = min(avail_slots, max_entries)
        reserved_slots = profile["reserved"]
        for idx in range(count):
            raw = struct.unpack_from("<I", data, table_offset + idx * 4)[0]
            if idx in reserved_slots:
                slot_name = f"Reserved_{idx}"
                kind = "reserved"
            elif idx in _CORTEX_M_SYSTEM_EXCEPTIONS:
                slot_name = _CORTEX_M_SYSTEM_EXCEPTIONS[idx]
                kind = "initial_sp" if idx == 0 else "system_exception"
            else:
                irq_num = idx - 16
                bound = irq_names.get(irq_num)
                slot_name = f"IRQ{irq_num}" + (f" ({'/'.join(bound)})" if bound else "")
                kind = "external_irq"

            slot_flags: list[str] = []
            if idx == 0:
                if raw == 0 or raw == 0xFFFFFFFF:
                    slot_flags.append("invalid_initial_sp")
                elif raw & 0x7:
                    slot_flags.append("misaligned_sp_8byte")
            elif kind == "reserved":
                if raw != 0:
                    slot_flags.append("nonzero_reserved")
            else:
                if raw != 0 and raw != 0xFFFFFFFF:
                    if (raw & 1) == 0:
                        slot_flags.append("missing_thumb_bit")
                    handlers_to_slots[f"0x{raw & ~1:08x}"].append(slot_name)

            for fl in slot_flags:
                anomalies.append({"index": idx, "slot": slot_name, "issue": fl, "raw": f"0x{raw:08x}"})

            entries.append({
                "index": idx,
                "name": slot_name,
                "kind": kind,
                "raw": f"0x{raw:08x}",
                "target": f"0x{raw & ~1:08x}" if idx > 0 and raw not in (0, 0xFFFFFFFF) else None,
                "thumb_bit": bool(raw & 1) if idx > 0 else None,
                "flags": slot_flags,
            })

        table_vaddr = base_address + table_offset
        pow2_align = 1
        need = count * 4
        while pow2_align < need:
            pow2_align <<= 1
        req_align = max(profile["min_vtor_align"], pow2_align)
        vtor_aligned = (table_vaddr % req_align) == 0
        if not vtor_aligned:
            anomalies.append({
                "index": 0,
                "slot": "VTOR",
                "issue": "vtor_misaligned",
                "required_alignment": req_align,
                "address": f"0x{table_vaddr:08x}",
            })
        shared_handlers = {addr: slots for addr, slots in handlers_to_slots.items() if len(slots) > 1}
        summary = {
            "arch": norm_arch,
            "table_offset": table_offset,
            "base_address": f"0x{base_address:x}",
            "table_vaddr": f"0x{table_vaddr:x}",
            "vtor_required_alignment": req_align,
            "vtor_aligned": vtor_aligned,
            "entry_count": count,
            "svd_irqs_bound": sum(1 for e in entries if e["kind"] == "external_irq" and "(" in e["name"]),
        }
        kind_out = "cortex-m-vector-table"
        magic_sum = f"{norm_arch} vector table ({count} slots)"
    else:
        is_clic = norm_arch.endswith("-clic")
        is_64 = "64" in norm_arch
        word_size = 8 if (is_clic and is_64) else 4
        avail_slots = (len(data) - table_offset) // word_size
        if avail_slots < 1:
            raise TargetFailure("truncated", "RISC-V vector table contains zero complete entries", format="vector_table", offset=table_offset)
        count = min(avail_slots, max_entries)
        fmt = "<Q" if word_size == 8 else "<I"
        for idx in range(count):
            off = table_offset + idx * word_size
            raw = struct.unpack_from(fmt, data, off)[0]
            slot_pc = base_address + off
            if is_clic:
                target = f"0x{raw:x}" if raw else None
                decoded = {"kind": "clic_pointer", "target": target}
            else:
                decoded = _decode_riscv_mtvec_slot(raw, slot_pc)
                target = decoded["target"]
            if target:
                handlers_to_slots[target].append(f"cause_{idx}")
            entries.append({
                "index": idx,
                "name": f"cause_{idx}",
                "kind": decoded["kind"],
                "pc": f"0x{slot_pc:x}",
                "raw": f"0x{raw:0{word_size * 2}x}",
                "target": target,
            })
        shared_handlers = {addr: slots for addr, slots in handlers_to_slots.items() if len(slots) > 1}
        summary = {
            "arch": norm_arch,
            "mode": "clic" if is_clic else "mtvec-vectored",
            "table_offset": table_offset,
            "base_address": f"0x{base_address:x}",
            "entry_count": count,
        }
        kind_out = "riscv-vector-table"
        magic_sum = f"{norm_arch} vector table ({count} slots)"

    cov = CoverageDeclaration.partial(scope="container-entries") if avail_slots > count else CoverageDeclaration.complete(scope="container-entries")
    facets = [
        make_facet("vector_summary", summary),
        make_facet("vectors", entries, coverage=cov, item_count=len(entries)),
        make_facet("shared_handlers", shared_handlers, item_count=len(shared_handlers)),
        make_facet("anomalies", anomalies, item_count=len(anomalies)),
        make_facet("svd_bindings", irq_names, availability=FacetAvailability(True) if svd_bytes else FacetAvailability(False, "No CMSIS-SVD file provided")),
    ]
    sigs = [make_signature("format", kind_out, {"arch": norm_arch, "entry_count": count})]
    if anomalies:
        sigs.append(make_signature("anomaly", "vector_table_anomalies", {"count": len(anomalies)}))
    return kind_out, magic_sum, facets, sigs
