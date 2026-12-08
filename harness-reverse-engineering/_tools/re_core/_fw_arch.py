"""Passive firmware CPU, endianness, and load-base candidate detector (stdlib only)."""

from __future__ import annotations

import math
import struct
from typing import Any
import zlib

from .envelope import CoverageDeclaration, make_facet, make_signature
from .io_guard import TargetFailure

MIN_ARCH_SCAN_BYTES = 64
DEFAULT_ARCH_SCAN_BYTES = 4 * 1024 * 1024
MAX_ARCH_SCAN_BYTES = 64 * 1024 * 1024

_UIMAGE_MAGIC = b"\x27\x05\x19\x56"
_ELF_MAGIC = b"\x7fELF"
_MAX_RETAINED_UIMAGE = 64
_MAX_RETAINED_ELF_TALLIES = 32
_MAX_RETAINED_VECTOR_TABLES = 8
_MAX_SAMPLE_LOCATIONS = 16
_MAX_VECTOR_SCAN_OFFSET = 65_536

# U-Boot image.h ih_arch codes -> (name, cpu_family, word_size, byte_order)
_UIMAGE_ARCH_TRAITS: dict[int, tuple[str, str, int | str, str]] = {
    2: ("arm", "arm", 32, "little"),
    3: ("m68k", "m68k", 32, "big"),
    4: ("microblaze", "microblaze", 32, "unknown"),
    5: ("mips", "mips", "unknown", "big"),
    7: ("powerpc", "powerpc", 32, "big"),
    9: ("sparc", "sparc", 32, "big"),
    10: ("x86", "x86", 32, "little"),
    13: ("nios2", "nios2", 32, "little"),
    14: ("sh", "sh", 32, "unknown"),
    22: ("arm64", "arm64", 64, "little"),
    23: ("xtensa", "xtensa", 32, "unknown"),
    24: ("arc", "arc", 32, "unknown"),
    26: ("riscv", "riscv", "unknown", "little"),
}

_ELF_MACHINE_FAMILY: dict[int, str] = {
    2: "sparc",
    3: "x86",
    4: "m68k",
    8: "mips",
    18: "sparc",
    20: "powerpc",
    21: "powerpc",
    40: "arm",
    42: "sh",
    43: "sparc64",
    62: "x86_64",
    93: "arc",
    94: "xtensa",
    113: "nios2",
    164: "hexagon",
    183: "arm64",
    185: "avr32",
    189: "microblaze",
    195: "arc",
    243: "riscv",
}
_SIXTY_FOUR_BIT_FAMILIES = frozenset({"x86_64", "arm64", "mips64", "sparc64"})

# ESP-IDF esp_chip_id_t -> (target, isa)
_ESP_CHIPS: dict[int, tuple[str, str]] = {
    0x0000: ("esp32", "xtensa"),
    0x0002: ("esp32s2", "xtensa"),
    0x0005: ("esp32c3", "riscv"),
    0x0009: ("esp32s3", "xtensa"),
    0x000C: ("esp32c2", "riscv"),
    0x000D: ("esp32c6", "riscv"),
    0x0010: ("esp32h2", "riscv"),
    0x0012: ("esp32p4", "riscv"),
    0x0014: ("esp32c61", "riscv"),
    0x0017: ("esp32c5", "riscv"),
    0x0019: ("esp32h21", "riscv"),
    0x001C: ("esp32h4", "riscv"),
    0x0020: ("esp32s31", "riscv"),
}
_ESP_PROBE_OFFSETS = (0x0000, 0x1000, 0x2000)
_ESP_SPI_SPEEDS = frozenset({0x0, 0x1, 0x2, 0xF})
_ESP8266_LOAD_REGIONS = ((0x3FFE_8000, 0x4000_0000), (0x4010_0000, 0x4011_0000), (0x4020_0000, 0x4030_0000))

_WORD32_SPACE = float(1 << 32)
_HALFWORD_SPACE = float(1 << 16)

_CENSUS_SPECS: tuple[dict[str, Any], ...] = (
    {
        "profile_id": "arm64-le",
        "cpu_family": "arm64",
        "isa_mode": "standard",
        "word_size": 64,
        "byte_order": "little",
        "alignment": 4,
        "prob": 131.0 / _WORD32_SPACE,
        "sigs": (("arm64_ret", "ret", 4), ("arm64_stp_fp_lr", "stp x29, x30, [sp, #-imm]!", 4), ("arm64_paciasp", "paciasp / autiasp", 4)),
    },
    {
        "profile_id": "arm-a32-le",
        "cpu_family": "arm",
        "isa_mode": "arm",
        "word_size": 32,
        "byte_order": "little",
        "alignment": 4,
        "prob": 65535.0 / _WORD32_SPACE,
        "sigs": (("arm_bx_lr", "bx lr", 4), ("arm_push_lr", "push {..., lr}", 4), ("arm_pop_pc", "pop {..., pc}", 4)),
    },
    {
        "profile_id": "arm-thumb-le",
        "cpu_family": "arm",
        "isa_mode": "thumb",
        "word_size": 32,
        "byte_order": "little",
        "alignment": 2,
        "prob": 63.0 / _HALFWORD_SPACE,
        "sigs": (("thumb_bx_lr", "bx lr", 2), ("thumb_push_lr", "push {..., lr}", 2), ("thumb_pop_pc", "pop {..., pc}", 2)),
    },
    {
        "profile_id": "mips-le",
        "cpu_family": "mips",
        "isa_mode": "standard",
        "word_size": "unknown",
        "byte_order": "little",
        "alignment": 4,
        "prob": 16384.0 / _WORD32_SPACE,
        "sigs": (("mips_le_jr_ra", "jr $ra", 4), ("mips_le_addiu_sp", "addiu $sp, $sp, -imm", 4), ("mips_le_sw_ra", "sw $ra, off($sp)", 4)),
    },
    {
        "profile_id": "mips-be",
        "cpu_family": "mips",
        "isa_mode": "standard",
        "word_size": "unknown",
        "byte_order": "big",
        "alignment": 4,
        "prob": 16384.0 / _WORD32_SPACE,
        "sigs": (("mips_be_jr_ra", "jr $ra", 4), ("mips_be_addiu_sp", "addiu $sp, $sp, -imm", 4), ("mips_be_sw_ra", "sw $ra, off($sp)", 4)),
    },
    {
        "profile_id": "powerpc-be",
        "cpu_family": "powerpc",
        "isa_mode": "standard",
        "word_size": "unknown",
        "byte_order": "big",
        "alignment": 4,
        "prob": 12289.0 / _WORD32_SPACE,
        "sigs": (("ppc_blr", "blr", 4), ("ppc_mflr_r0", "mflr r0", 4), ("ppc_stwu_r1", "stwu/stdu r1, -imm(r1)", 4)),
    },
    {
        "profile_id": "riscv-le",
        "cpu_family": "riscv",
        "isa_mode": "standard",
        "word_size": "unknown",
        "byte_order": "little",
        "alignment": 2,
        "prob": 98.0 / _HALFWORD_SPACE,
        "sigs": (("riscv_ret", "ret / c.jr ra", 2), ("riscv_addi_sp", "addi sp, sp, -imm / c.addi16sp", 2), ("riscv_sw_ra", "sw/sd ra, off(sp) / c.swsp ra", 2)),
    },
    {
        "profile_id": "x86_64-le",
        "cpu_family": "x86_64",
        "isa_mode": "standard",
        "word_size": 64,
        "byte_order": "little",
        "alignment": 1,
        "prob": 2.0001 / _HALFWORD_SPACE,
        "sigs": (("x64_prologue", "push rbp; mov rbp, rsp", 1), ("x64_endbr64", "endbr64", 1), ("x64_epilogue", "pop rbp; ret / leave; ret", 1)),
    },
    {
        "profile_id": "x86-le",
        "cpu_family": "x86",
        "isa_mode": "standard",
        "word_size": 32,
        "byte_order": "little",
        "alignment": 1,
        "prob": 2.004 / _HALFWORD_SPACE,
        "sigs": (("x86_prologue", "push ebp; mov ebp, esp", 1), ("x86_endbr32", "endbr32", 1), ("x86_epilogue", "pop ebp; ret / leave; ret", 1)),
    },
)


def _scan_uimage_headers(scan: bytes) -> dict[str, Any]:
    groups: dict[int, dict[str, Any]] = {}
    total = 0
    pos = 0
    limit = len(scan)
    while pos + 64 <= limit:
        hit = scan.find(_UIMAGE_MAGIC, pos)
        if hit < 0 or hit + 64 > limit:
            break
        pos = hit + 4
        if hit % 4 != 0:
            continue
        _mag, hcrc, _tm, psize, load, ep, _dcrc, _os, arch_id, _itype, _comp = struct.unpack_from(">7IBBBB", scan, hit)
        hdr_copy = bytearray(scan[hit : hit + 64])
        hdr_copy[4:8] = b"\x00\x00\x00\x00"
        if (zlib.crc32(hdr_copy) & 0xFFFFFFFF) != hcrc:
            continue
        total += 1
        traits = _UIMAGE_ARCH_TRAITS.get(arch_id)
        if traits is None:
            continue
        arch_name, cpu_family, word_size, byte_order = traits
        grp = groups.get(arch_id)
        if grp is None:
            grp = {
                "arch_id": arch_id,
                "arch_name": arch_name,
                "cpu_family": cpu_family,
                "word_size": word_size,
                "byte_order": byte_order,
                "load_address": f"0x{load:08x}",
                "entry_point": f"0x{ep:08x}",
                "payload_size": psize,
                "count": 0,
                "locations": [],
                "omitted_locations": 0,
            }
            groups[arch_id] = grp
        grp["count"] += 1
        if len(grp["locations"]) < _MAX_SAMPLE_LOCATIONS:
            grp["locations"].append({"start": hit, "end": hit + 64})
        else:
            grp["omitted_locations"] += 1

    group_list = list(groups.values())[:_MAX_RETAINED_UIMAGE]
    return {"examined_bytes": limit, "total": total, "omitted": max(0, len(groups) - len(group_list)), "groups": group_list}


def _scan_embedded_elves(scan: bytes, total_len: int) -> dict[str, Any]:
    buckets: dict[tuple[int, int, str], dict[str, Any]] = {}
    total_valid = 0
    pos = 0
    limit = len(scan)
    while pos + 52 <= limit:
        hit = scan.find(_ELF_MAGIC, pos)
        if hit < 0 or hit + 52 > limit:
            break
        pos = hit + 1
        ei_class = scan[hit + 4]
        ei_data = scan[hit + 5]
        ei_ver = scan[hit + 6]
        if ei_class not in (1, 2) or ei_data not in (1, 2) or ei_ver != 1:
            continue
        hdr_width = 64 if ei_class == 2 else 52
        if hit + hdr_width > total_len or hit + hdr_width > limit:
            continue
        endian = "<" if ei_data == 1 else ">"
        e_type, e_machine = struct.unpack_from(f"{endian}HH", scan, hit + 16)
        if e_machine == 0 or not (1 <= e_type <= 4):
            continue
        total_valid += 1
        byte_order = "little" if ei_data == 1 else "big"
        elf_class = 64 if ei_class == 2 else 32
        key = (e_machine, elf_class, byte_order)
        bucket = buckets.get(key)
        if bucket is None:
            family = _ELF_MACHINE_FAMILY.get(e_machine, "other")
            word_size = 64 if (family in _SIXTY_FOUR_BIT_FAMILIES or elf_class == 64 or e_machine == 21) else 32
            bucket = {
                "machine": e_machine,
                "cpu_family": family,
                "elf_class": elf_class,
                "word_size": word_size,
                "byte_order": byte_order,
                "count": 0,
                "locations": [],
                "omitted_locations": 0,
            }
            buckets[key] = bucket
        bucket["count"] += 1
        if len(bucket["locations"]) < _MAX_SAMPLE_LOCATIONS:
            bucket["locations"].append({"start": hit, "end": hit + hdr_width})
        else:
            bucket["omitted_locations"] += 1

    sorted_buckets = sorted(
        buckets.values(),
        key=lambda b: (-b["count"], b["machine"], b["elf_class"], 0 if b["byte_order"] == "little" else 1),
    )
    if len(sorted_buckets) == 0:
        consensus = "absent"
    elif len(sorted_buckets) == 1:
        consensus = "unanimous"
    else:
        top, second = sorted_buckets[0], sorted_buckets[1]
        consensus = "majority" if (top["count"] * 2 > total_valid and top["count"] > second["count"]) else "mixed"

    kept = sorted_buckets[:_MAX_RETAINED_ELF_TALLIES]
    return {
        "examined_bytes": limit,
        "total_valid": total_valid,
        "consensus": consensus,
        "tallies": kept,
        "omitted": max(0, len(sorted_buckets) - len(kept)),
    }


def _scan_esp_headers(scan: bytes) -> dict[str, Any]:
    matches: list[dict[str, Any]] = []
    limit = len(scan)
    for offset in _ESP_PROBE_OFFSETS:
        if offset + 24 > limit or scan[offset] != 0xE9:
            continue
        seg_count = scan[offset + 1]
        spi_mode = scan[offset + 2]
        spi_speed = scan[offset + 3] & 0x0F
        hash_appended = scan[offset + 23]
        if not (1 <= seg_count <= 16) or spi_mode > 5 or spi_speed not in _ESP_SPI_SPEEDS or hash_appended > 1:
            continue
        if offset + 32 <= limit:
            seg0_len = struct.unpack_from("<I", scan, offset + 28)[0]
            if seg0_len % 4 != 0:
                continue
        # Reject ESP8266 common-header layout whose first segment load address is at offset 8
        if offset + 16 <= limit:
            esp8266_load, esp8266_len = struct.unpack_from("<II", scan, offset + 8)
            if esp8266_len % 4 == 0 and any(lo <= esp8266_load < hi for lo, hi in _ESP8266_LOAD_REGIONS):
                continue
        chip_id = struct.unpack_from("<H", scan, offset + 12)[0]
        chip = _ESP_CHIPS.get(chip_id)
        if chip is None:
            continue
        target, isa = chip
        entry = struct.unpack_from("<I", scan, offset + 4)[0]
        matches.append({
            "file_offset": offset,
            "chip_id": chip_id,
            "target": target,
            "isa": isa,
            "entry_point": f"0x{entry:08x}",
        })
    examined = min(limit, max(_ESP_PROBE_OFFSETS) + 24)
    return {"examined_bytes": examined, "matches": matches}


def _probe_cortex_m_table(scan: bytes, offset: int, total_bytes: int) -> dict[str, Any] | None:
    sp, reset = struct.unpack_from("<II", scan, offset)
    if (sp & 3) != 0 or not (0x20000100 <= sp <= 0x40000000 or 0x10000100 <= sp <= 0x10040000):
        return None
    if (reset & 1) != 1 or reset == 0xFFFFFFFF:
        return None
    reset_code = reset & ~1
    if reset_code >= 0x40000000:
        return None
    reset_region = (reset_code >> 24) & 0xFF

    for res_idx in (8, 9, 10):
        word = struct.unpack_from("<I", scan, offset + res_idx * 4)[0]
        if word != 0 and ((word & 1) != 1 or word == 0xFFFFFFFF or ((word >> 24) & 0xFF) != reset_region):
            return None

    valid_vectors = 1
    min_handler = reset_code
    for idx in (2, 3, 11, 14, 15):
        word = struct.unpack_from("<I", scan, offset + idx * 4)[0]
        if word == 0:
            continue
        if (word & 1) != 1 or word == 0xFFFFFFFF:
            return None
        code_addr = word & ~1
        if ((code_addr >> 24) & 0xFF) != reset_region:
            return None
        valid_vectors += 1
        if code_addr < min_handler:
            min_handler = code_addr
    if valid_vectors < 2:
        return None

    base: int | None = None
    basis = ""
    for win in (0x08000000, 0x10000000, 0x00000000):
        if min_handler >= win + offset + 8 and reset_code >= win + offset + 8 and (reset_code - win) < total_bytes:
            base = win
            basis = "standard-flash-window"
            break
    if base is None:
        page_aligned = (min_handler - offset) & ~0xFFFF
        if page_aligned >= 0 and reset_code >= page_aligned + offset + 8 and (reset_code - page_aligned) < total_bytes:
            base = page_aligned & 0xFFFFFFFF
            basis = "page-aligned-minimum-handler"
    if base is None:
        return None

    return {
        "table_file_offset": offset,
        "base_address": f"0x{base:08x}",
        "vector_table_address": f"0x{(base + offset) & 0xFFFFFFFF:08x}",
        "initial_sp": f"0x{sp:08x}",
        "reset_vector": f"0x{reset:08x}",
        "reset_code_address": f"0x{reset_code:08x}",
        "valid_exception_vectors": valid_vectors,
        "basis": basis,
    }


def _scan_cortex_m_vectors(scan: bytes, total_bytes: int) -> dict[str, Any]:
    cap = min(len(scan), _MAX_VECTOR_SCAN_OFFSET)
    items: list[dict[str, Any]] = []
    total = 0
    for offset in range(0, cap - 63, 128):
        hit = _probe_cortex_m_table(scan, offset, total_bytes)
        if hit is not None:
            total += 1
            if len(items) < _MAX_RETAINED_VECTOR_TABLES:
                items.append(hit)
    return {"examined_bytes": cap, "total": total, "omitted": max(0, total - len(items)), "items": items}


def _run_instruction_census(scan: bytes) -> dict[str, Any]:
    limit = len(scan)
    hits: dict[str, list[int]] = {spec["profile_id"]: [0, 0, 0] for spec in _CENSUS_SPECS}

    if limit > 0:
        x64_h = hits["x86_64-le"]
        x86_h = hits["x86-le"]
        x64_h[0] = scan.count(b"\x55\x48\x89\xe5")
        x86_h[0] = scan.count(b"\x55\x89\xe5")
        x64_h[1] = scan.count(b"\xf3\x0f\x1e\xfa")
        x86_h[1] = scan.count(b"\xf3\x0f\x1e\xfb")
        epi = scan.count(b"\x5d\xc3") + scan.count(b"\xc9\xc3")
        x64_h[2] = epi
        x86_h[2] = epi

    w4_end = (limit // 4) * 4
    if w4_end > 0:
        view4 = memoryview(scan)[:w4_end]
        arm64_h = hits["arm64-le"]
        a32_h = hits["arm-a32-le"]
        mips_le_h = hits["mips-le"]
        for (le,) in struct.iter_unpack("<I", view4):
            if le == 0xD65F03C0:
                arm64_h[0] += 1
            elif (le & 0xFFC07FFF) == 0xA9807BFD:
                arm64_h[1] += 1
            elif le in (0xD503233F, 0xD50323BF):
                arm64_h[2] += 1

            if le == 0xE12FFF1E:
                a32_h[0] += 1
            elif (le & 0xFFFF4000) == 0xE92D4000 and (le & 0x3FFF) != 0:
                a32_h[1] += 1
            elif (le & 0xFFFF8000) == 0xE8BD8000 and (le & 0x7FFF) != 0:
                a32_h[2] += 1

            if le == 0x03E00008:
                mips_le_h[0] += 1
            elif (le & 0xFFFF8003) == 0x27BD8000 and (le & 0x7FFC) != 0:
                mips_le_h[1] += 1
            elif (le & 0xFFFF8003) == 0xAFBF0000:
                mips_le_h[2] += 1

        mips_be_h = hits["mips-be"]
        ppc_h = hits["powerpc-be"]
        for (be,) in struct.iter_unpack(">I", view4):
            if be == 0x03E00008:
                mips_be_h[0] += 1
            elif (be & 0xFFFF8003) == 0x27BD8000 and (be & 0x7FFC) != 0:
                mips_be_h[1] += 1
            elif (be & 0xFFFF8003) == 0xAFBF0000:
                mips_be_h[2] += 1

            if be == 0x4E800020:
                ppc_h[0] += 1
            elif be == 0x7C0802A6:
                ppc_h[1] += 1
            elif ((be & 0xFFFF8003) == 0x94218000 or (be & 0xFFFF8003) == 0xF8218001) and (be & 0x7FFC) != 0:
                ppc_h[2] += 1

    w2_end = (limit // 2) * 2
    if w2_end > 0:
        view2 = memoryview(scan)[:w2_end]
        thumb_h = hits["arm-thumb-le"]
        rv_h = hits["riscv-le"]
        last_4_ok = limit - 4
        for idx, (hw,) in enumerate(struct.iter_unpack("<H", view2)):
            if hw == 0x4770:
                thumb_h[0] += 1
            elif (hw & 0xFF07) == 0xB500 and (hw & 0x00F8) != 0:
                thumb_h[1] += 1
            elif (hw & 0xFF07) == 0xBD00 and (hw & 0x00F8) != 0:
                thumb_h[2] += 1
            elif hw == 0xE92D:
                off = idx * 2
                if off <= last_4_ok:
                    hw2 = struct.unpack_from("<H", scan, off + 2)[0]
                    if (hw2 & 0x4000) != 0 and (hw2 & 0x1FFF) != 0:
                        thumb_h[1] += 1

            if hw == 0x8082:
                rv_h[0] += 1
            elif (hw & 0xFF83) == 0x7101:
                rv_h[1] += 1
            elif (hw & 0xE07F) == 0xC006:
                rv_h[2] += 1
            elif (hw & 0x007F) in (0x67, 0x13, 0x23):
                off = idx * 2
                if off <= last_4_ok:
                    insn = struct.unpack_from("<I", scan, off)[0]
                    if insn == 0x00008067:
                        rv_h[0] += 1
                    elif (insn & 0xF00FFFFF) == 0xF0010113 and ((insn >> 20) & 0xF) == 0:
                        rv_h[1] += 1
                    elif (insn & 0x01FFF07F) in (0x00112023, 0x00113023):
                        rv_h[2] += 1

    kib = max(limit / 1024.0, 1.0 / 1024.0)
    profiles: list[dict[str, Any]] = []
    for spec in _CENSUS_SPECS:
        pid = spec["profile_id"]
        counts = hits[pid]
        total_hits = sum(counts)
        distinct = sum(1 for c in counts if c > 0)
        sites = limit // spec["alignment"]
        expected = sites * spec["prob"]
        min_hits = max(4, math.ceil(expected + 6.0 * math.sqrt(expected) + 3.0))
        meets = distinct >= 2 and total_hits >= min_hits
        sig_rows = [
            {"id": sid, "mnemonic": mnem, "alignment": al, "hits": cnt}
            for (sid, mnem, al), cnt in zip(spec["sigs"], counts, strict=True)
        ]
        profiles.append({
            "profile_id": pid,
            "cpu_family": spec["cpu_family"],
            "isa_mode": spec["isa_mode"],
            "word_size": spec["word_size"],
            "byte_order": spec["byte_order"],
            "alignment": spec["alignment"],
            "total_hits": total_hits,
            "distinct_signatures_matched": distinct,
            "density_per_kib": round(total_hits / kib, 3) if limit else 0.0,
            "meets_threshold": meets,
            "signatures": sig_rows,
        })

    profiles.sort(key=lambda p: (0 if p["meets_threshold"] else 1, -p["total_hits"], p["profile_id"]))
    qualified = [p for p in profiles if p["meets_threshold"]]
    leader = qualified[0] if qualified else None
    runner_up = qualified[1] if len(qualified) > 1 else None
    margin = (leader["total_hits"] - runner_up["total_hits"]) if (leader and runner_up) else (leader["total_hits"] if leader else None)
    return {
        "examined_bytes": limit,
        "leader": leader,
        "runner_up": runner_up,
        "margin_hits": margin,
        "profiles": profiles,
    }


def scan_firmware_arch_bytes(
    data: bytes,
    *,
    max_scan_bytes: int = DEFAULT_ARCH_SCAN_BYTES,
    max_records: int = 10_000,
) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Run passive header and instruction-signature detectors to suggest CPU, endianness, and load base."""
    del max_records  # Detector caps follow fixed REA candidate ceilings
    if not (MIN_ARCH_SCAN_BYTES <= max_scan_bytes <= MAX_ARCH_SCAN_BYTES):
        raise TargetFailure(
            "selection",
            f"max_scan_bytes {max_scan_bytes} must be between {MIN_ARCH_SCAN_BYTES} and {MAX_ARCH_SCAN_BYTES}",
            format="firmware-arch-candidates",
            field="max_scan_bytes",
        )

    total_len = len(data)
    scan = data[:max_scan_bytes]
    examined = len(scan)
    truncated = total_len > examined

    if total_len == 0:
        detectors = [
            {"detector": name, "examined_bytes": 0, "matches": 0, "omitted": 0}
            for name in ("uimage-header", "embedded-elf-census", "esp-image-header", "cortex-m-vector-table", "instruction-signature-census")
        ]
        facets = [
            make_facet("arch_candidates", [], coverage=CoverageDeclaration(status="unknown"), item_count=0),
            make_facet("instruction_census", {"examined_bytes": 0, "leader_profile_id": None, "runner_up_profile_id": None, "margin_hits": None, "profiles": []}, coverage=CoverageDeclaration(status="unknown")),
            make_facet("detectors", detectors, coverage=CoverageDeclaration(status="unknown"), item_count=len(detectors)),
        ]
        sigs = [make_signature("heuristic", "firmware_arch_candidates", {"top": None, "count": 0})]
        return "firmware-arch-candidates", "Firmware arch candidates (0; empty target)", facets, sigs

    uimage_res = _scan_uimage_headers(scan)
    elf_res = _scan_embedded_elves(scan, total_len)
    esp_res = _scan_esp_headers(scan)
    vt_res = _scan_cortex_m_vectors(scan, total_len)
    census_res = _run_instruction_census(scan)

    unranked: list[dict[str, Any]] = []

    # 1. uimage-header (first CRC-verified group)
    if uimage_res["groups"]:
        g = uimage_res["groups"][0]
        unranked.append({
            "cpu_family": g["cpu_family"],
            "isa_mode": "unknown" if g["cpu_family"] == "arm" else "standard",
            "word_size": g["word_size"],
            "byte_order": g["byte_order"],
            "detector": "uimage-header",
            "confidence": "observed",
            "rationale": (
                f"CRC-verified uImage header declares ih_arch={g['arch_name']} ({g['arch_id']}), "
                f"load={g['load_address']}, entry={g['entry_point']}, count={g['count']}."
            ),
            "locations": g["locations"],
            "omitted_locations": g["omitted_locations"],
        })

    # 2. embedded-elf-census (unanimous or majority)
    if elf_res["consensus"] in ("unanimous", "majority") and elf_res["tallies"]:
        top = elf_res["tallies"][0]
        unranked.append({
            "cpu_family": top["cpu_family"],
            "isa_mode": "unknown" if top["cpu_family"] in ("arm", "mips") else "standard",
            "word_size": top["word_size"],
            "byte_order": top["byte_order"],
            "detector": "embedded-elf-census",
            "confidence": "observed",
            "rationale": (
                f"{top['count']} of {elf_res['total_valid']} validated ELF header(s) declare "
                f"e_machine={top['machine']} ({top['cpu_family']}, ELFCLASS{top['elf_class']}, {top['byte_order']}-endian)."
            ),
            "locations": top["locations"],
            "omitted_locations": top["omitted_locations"],
        })

    # 3. esp-image-header
    if esp_res["matches"]:
        first_esp = esp_res["matches"][0]
        unranked.append({
            "cpu_family": first_esp["isa"],
            "isa_mode": "standard",
            "word_size": 32,
            "byte_order": "little",
            "detector": "esp-image-header",
            "confidence": "derived",
            "rationale": (
                f"ESP-IDF image header at offset 0x{first_esp['file_offset']:x} declares chip_id 0x{first_esp['chip_id']:04x} "
                f"({first_esp['target']}, {first_esp['isa']}) and entry {first_esp['entry_point']}."
            ),
            "locations": [{"start": m["file_offset"], "end": m["file_offset"] + 24} for m in esp_res["matches"]],
            "omitted_locations": 0,
        })

    # 4. cortex-m-vector-table
    if vt_res["items"]:
        first_vt = vt_res["items"][0]
        unranked.append({
            "cpu_family": "arm",
            "isa_mode": "thumb",
            "word_size": 32,
            "byte_order": "little",
            "detector": "cortex-m-vector-table",
            "confidence": "inferred",
            "rationale": (
                f"128-byte aligned M-profile vector table at offset 0x{first_vt['table_file_offset']:x} with SP {first_vt['initial_sp']}, "
                f"Reset {first_vt['reset_vector']}, and {first_vt['valid_exception_vectors']} exception vectors; candidate base {first_vt['base_address']}."
            ),
            "locations": [{"start": v["table_file_offset"], "end": v["table_file_offset"] + 64} for v in vt_res["items"]],
            "omitted_locations": vt_res["omitted"],
            "load_base_candidates": vt_res["items"],
            "suggested_vectors_invocation": {
                "arch": "armv7-m",
                "base_address": first_vt["base_address"],
                "table_offset": first_vt["table_file_offset"],
            },
        })

    # 5. instruction-signature-census
    leader = census_res["leader"]
    if leader is not None:
        runner = census_res["runner_up"]
        runner_note = (
            f"runner-up {runner['profile_id']} ({runner['total_hits']} hits)"
            if runner is not None
            else "no runner-up"
        )
        unranked.append({
            "cpu_family": leader["cpu_family"],
            "isa_mode": leader["isa_mode"],
            "word_size": leader["word_size"],
            "byte_order": leader["byte_order"],
            "detector": "instruction-signature-census",
            "confidence": "inferred",
            "rationale": (
                f"Instruction signature census matched {leader['total_hits']} hits across {leader['distinct_signatures_matched']} "
                f"families ({leader['density_per_kib']} hits/KiB; {runner_note})."
            ),
            "locations": [{"start": 0, "end": examined}],
            "omitted_locations": 0,
        })

    candidates = [{"rank": idx + 1, **item} for idx, item in enumerate(unranked)]
    detectors = [
        {"detector": "uimage-header", "examined_bytes": uimage_res["examined_bytes"], "matches": uimage_res["total"], "omitted": uimage_res["omitted"]},
        {"detector": "embedded-elf-census", "examined_bytes": elf_res["examined_bytes"], "matches": elf_res["total_valid"], "omitted": elf_res["omitted"]},
        {"detector": "esp-image-header", "examined_bytes": esp_res["examined_bytes"], "matches": len(esp_res["matches"]), "omitted": 0},
        {"detector": "cortex-m-vector-table", "examined_bytes": vt_res["examined_bytes"], "matches": vt_res["total"], "omitted": vt_res["omitted"]},
        {"detector": "instruction-signature-census", "examined_bytes": census_res["examined_bytes"], "matches": 1 if leader else 0, "omitted": 0},
    ]

    cand_cov = (
        CoverageDeclaration(status="unknown", truncated=truncated)
        if not candidates
        else (CoverageDeclaration.partial(truncated=True) if truncated else CoverageDeclaration.complete())
    )
    census_cov = CoverageDeclaration.partial(truncated=True) if truncated else CoverageDeclaration.complete()
    census_data = {
        "examined_bytes": census_res["examined_bytes"],
        "leader_profile_id": leader["profile_id"] if leader else None,
        "runner_up_profile_id": census_res["runner_up"]["profile_id"] if census_res["runner_up"] else None,
        "margin_hits": census_res["margin_hits"],
        "profiles": census_res["profiles"],
    }

    facets = [
        make_facet("arch_candidates", candidates, coverage=cand_cov, item_count=len(candidates)),
        make_facet("instruction_census", census_data, coverage=census_cov),
        make_facet("detectors", detectors, coverage=census_cov, item_count=len(detectors)),
    ]
    top_family = candidates[0]["cpu_family"] if candidates else None
    sigs = [make_signature("heuristic", "firmware_arch_candidates", {"top": top_family, "count": len(candidates)})]
    return "firmware-arch-candidates", f"Firmware arch candidates ({len(candidates)}; top={top_family or 'none'})", facets, sigs
