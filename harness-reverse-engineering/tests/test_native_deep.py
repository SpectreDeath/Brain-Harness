"""Tests for Phase 7 _tools/re_core/native_deep.py + binary_forensics.py CLI subcommands."""

from __future__ import annotations

import importlib.util
import json
import struct
import sys
from pathlib import Path

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from re_core.native_deep import (
    compare_native_functions,
    inspect_elf_core_dump,
    inspect_kernel_driver_deep,
    inspect_native_initializers,
    inspect_pe_load_config,
    inspect_pe_rich_header,
    inspect_unwind_ranges,
)

SCRIPT_PATH = HARNESS_ROOT / ".agents" / "skills" / "rea-reverse-engineering" / "scripts" / "binary_forensics.py"
_SPEC = importlib.util.spec_from_file_location("binary_forensics_cli_p7", SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
cli = _MOD.cli


def _rotl32(val: int, bits: int) -> int:
    bits &= 31
    return ((val << bits) | (val >> (32 - bits))) & 0xFFFFFFFF


def _build_elf64_with_sections(sections: list[tuple[str, int, int, bytes]], *, e_type: int = 2, phdrs: list[tuple[int, int, int, int, int, int, int]] = ()) -> bytes:
    shstr = bytearray(b"\x00")
    sh_name_offs: dict[str, int] = {}
    for sname, _t, _a, _b in sections:
        sh_name_offs[sname] = len(shstr)
        shstr.extend(sname.encode("ascii") + b"\x00")
    sh_name_offs[".shstrtab"] = len(shstr)
    shstr.extend(b".shstrtab\x00")

    ph_off = 64 if phdrs else 0
    cursor = 64 + len(phdrs) * 56
    blobs = bytearray()
    sec_entries = [(0, 0, 0, 0, 0, 0, 0, 0, 0, 0)]
    all_secs = list(sections) + [(".shstrtab", 3, 0, bytes(shstr))]
    for sname, stype, saddr, blob in all_secs:
        off = cursor
        blobs.extend(blob)
        cursor += len(blob)
        sec_entries.append((sh_name_offs[sname], stype, 0, saddr, off, len(blob), 0, 0, 1, 0))

    shoff = cursor
    shdrs = b"".join(struct.pack("<IIQQQQIIQQ", *e) for e in sec_entries)
    phdr_bytes = b"".join(struct.pack("<IIQQQQQQ", *p) for p in phdrs)
    ehdr = bytearray(64)
    ehdr[0:16] = b"\x7fELF\x02\x01\x01" + b"\x00" * 9
    struct.pack_into("<HHIQQQIHHHHHH", ehdr, 16, e_type, 0x3E, 1, 0, ph_off, shoff, 0, 64, 56, len(phdrs), 64, len(sec_entries), len(sec_entries) - 1)
    return bytes(ehdr) + phdr_bytes + bytes(blobs) + shdrs


def _build_pe64_rich_pdata_loadcfg() -> bytes:
    # Build DOS header + Rich stub + PE64 optional header + .text + .rdata + .pdata
    dos = bytearray(0x80)
    dos[0:2] = b"MZ"
    # Rich entries at 0x80 (before PE at 0xC0)
    e_lfanew = 0xD0
    dos.extend(b"\x00" * (e_lfanew - len(dos)))
    struct.pack_into("<I", dos, 0x3C, e_lfanew)

    dans_off = 0x80
    comp_entries = [(0x01046D03, 5)]  # prod_id=0x0104, build=0x6d03, cnt=5
    dos_sum = dans_off
    for i in range(dans_off):
        b = 0 if 0x3C <= i < 0x40 else dos[i]
        dos_sum = (dos_sum + _rotl32(b, i)) & 0xFFFFFFFF
    comp_sum = sum(_rotl32(c, cnt) for c, cnt in comp_entries) & 0xFFFFFFFF
    xor_key = (dos_sum + comp_sum) & 0xFFFFFFFF

    struct.pack_into("<IIII", dos, dans_off, 0x536E6144 ^ xor_key, xor_key, xor_key, xor_key)
    for idx, (cid, cnt) in enumerate(comp_entries):
        struct.pack_into("<II", dos, dans_off + 16 + idx * 8, cid ^ xor_key, cnt ^ xor_key)
    rich_off = dans_off + 16 + len(comp_entries) * 8
    dos[rich_off : rich_off + 4] = b"Rich"
    struct.pack_into("<I", dos, rich_off + 4, xor_key)

    # PE64 headers at 0xD0: sig(4) + coff(20) + opt(240) + 3 sections(120) -> headers fit cleanly inside 0x400
    pe = bytearray(0x400 - len(dos))
    pe[0:4] = b"PE\x00\x00"
    struct.pack_into("<HHIIIHH", pe, 4, 0x8664, 3, 0, 0, 0, 240, 0x22)
    opt = 24
    struct.pack_into("<HBBIIIIII", pe, opt, 0x20B, 14, 0, 0x200, 0x200, 0, 0x1000, 0x1000, 0)
    struct.pack_into("<QIIHHHHHHIIIIHHQQQQII", pe, opt + 24, 0x140000000, 0x1000, 0x200, 6, 0, 0, 0, 6, 0, 0, 0x4000, 0x400, 0, 3, 0x4160, 0x1000, 0x1000, 0x1000, 0x1000, 0, 16)
    dd_off = opt + 112
    # DIR_EXCEPTION (3): RVA 0x3000, Size 12
    struct.pack_into("<II", pe, dd_off + 3 * 8, 0x3000, 12)
    # DIR_LOAD_CONFIG (10): RVA 0x2000, Size 160
    struct.pack_into("<II", pe, dd_off + 10 * 8, 0x2000, 160)

    sec_off = opt + 240
    # .text: VA=0x1000, raw=0x400, size=0x200
    pe[sec_off : sec_off + 8] = b".text\x00\x00\x00"
    struct.pack_into("<IIIIIIHHI", pe, sec_off + 8, 0x200, 0x1000, 0x200, 0x400, 0, 0, 0, 0, 0x60000020)
    # .rdata: VA=0x2000, raw=0x600, size=0x200
    pe[sec_off + 40 : sec_off + 48] = b".rdata\x00\x00"
    struct.pack_into("<IIIIIIHHI", pe, sec_off + 48, 0x200, 0x2000, 0x200, 0x600, 0, 0, 0, 0, 0x40000040)
    # .pdata: VA=0x3000, raw=0x800, size=0x200
    pe[sec_off + 80 : sec_off + 88] = b".pdata\x00\x00"
    struct.pack_into("<IIIIIIHHI", pe, sec_off + 88, 0x200, 0x3000, 0x200, 0x800, 0, 0, 0, 0, 0x40000040)

    text_sec = bytearray(0x200)
    text_sec[0:16] = b"\x55\x48\x89\xe5\x48\x83\xec\x20\x90\x90\x90\x90\x90\x90\xc9\xc3"
    # UNWIND_INFO at .rdata + 0xB0 (RVA 0x20B0)
    rdata_sec = bytearray(0x200)
    # LoadConfig64 at RVA 0x2000: Size=160, SecurityCookie=0x1400020A0, GuardFlags=0x00000500 (CF_INSTRUMENTED | CF_FUNCTION_TABLE_PRESENT)
    struct.pack_into("<I", rdata_sec, 0, 160)
    struct.pack_into("<Q", rdata_sec, 88, 0x1400020A0)
    struct.pack_into("<Q", rdata_sec, 128, 0x1400020C0)
    struct.pack_into("<Q", rdata_sec, 136, 1)
    struct.pack_into("<I", rdata_sec, 144, 0x00000500)
    rdata_sec[0xB0 : 0xB4] = bytes([1 | (0 << 3), 8, 2, 0])  # UNWIND_INFO v1

    pdata_sec = bytearray(0x200)
    struct.pack_into("<III", pdata_sec, 0, 0x1000, 0x1020, 0x20B0)

    return bytes(dos) + bytes(pe) + bytes(text_sec) + bytes(rdata_sec) + bytes(pdata_sec)


def test_elf_pe_macho_unwind_and_match(tmp_path: Path) -> None:
    # 1. ELF64 .eh_frame (udata4 pcrel=0x1b) + matching .eh_frame_hdr
    # CIE: len=16, id=0, ver=1, aug="zR\x00", uleb(1), sleb(-8), ra=16, aug_len=1, R=0x1b(pcrel|sdata4)
    cie_body = struct.pack("<I", 0) + bytes([1]) + b"zR\x00" + bytes([1, 0x78, 16, 1, 0x1B])
    cie = struct.pack("<I", len(cie_body)) + cie_body
    eh_vaddr = 0x400000
    # FDE at offset len(cie)=20 -> cur_pc_field_off = 20+8=28 -> pc_begin=0x401000 -> raw = 0x401000 - (0x400000 + 28)
    pc_begin_raw = 0x401000 - (eh_vaddr + len(cie) + 8)
    fde_body = struct.pack("<Iii", len(cie) + 4, pc_begin_raw, 0x40)
    fde = struct.pack("<I", len(fde_body)) + fde_body
    eh_blob = cie + fde + struct.pack("<I", 0)

    # .eh_frame_hdr at 0x402000: version=1, ptr_enc=0x1b, cnt_enc=0x03(udata4), tbl_enc=0x1b
    hdr_vaddr = 0x402000
    eh_ptr_raw = eh_vaddr - (hdr_vaddr + 4)
    row_loc_raw = 0x401000 - (hdr_vaddr + 12)
    row_fde_raw = (eh_vaddr + len(cie)) - (hdr_vaddr + 16)
    eh_hdr_blob = bytes([1, 0x1B, 0x03, 0x1B]) + struct.pack("<iIii", eh_ptr_raw, 1, row_loc_raw, row_fde_raw)

    elf_p = tmp_path / "app.elf"
    elf_p.write_bytes(_build_elf64_with_sections([
        (".eh_frame", 1, eh_vaddr, eh_blob),
        (".eh_frame_hdr", 1, hdr_vaddr, eh_hdr_blob),
    ]))
    u_env = inspect_unwind_ranges(elf_p)
    u_data = u_env["facets"]["unwind_ranges"]["data"]
    assert u_data["eh_frame_hdr_agreement"] == "agree"
    assert u_data["ranges"][0]["start_hex"] == "0x401000" and u_data["ranges"][0]["size"] == 0x40

    # 2. PE64 Rich + LoadConfig + .pdata unwind + function matching
    pe_bytes = _build_pe64_rich_pdata_loadcfg()
    pe_p = tmp_path / "app64.exe"
    pe_p.write_bytes(pe_bytes)
    pe_u = inspect_unwind_ranges(pe_p)
    assert pe_u["facets"]["unwind_ranges"]["data"]["ranges"][0]["begin_rva"] == "0x1000"
    assert pe_u["facets"]["unwind_ranges"]["data"]["ranges"][0]["unwind_info"]["prolog_size"] == 8

    rich_env = inspect_pe_rich_header(pe_p)
    rich = rich_env["facets"]["pe_rich_header"]["data"]
    assert rich["present"] is True and rich["checksum_valid"] is True and rich["entries"][0]["object_count"] == 5

    lc_env = inspect_pe_load_config(pe_p)
    lc = lc_env["facets"]["pe_load_config"]["data"]
    assert "CF_INSTRUMENTED" in lc["guard_flags"] and "CF_FUNCTION_TABLE_PRESENT" in lc["guard_flags"]

    m_env = compare_native_functions(pe_p, pe_p)
    assert m_env["facets"]["function_matching"]["data"]["matched_count"] == 1
    assert m_env["facets"]["function_matching"]["data"]["similarity_ratio"] == 1.0

    # 3. Mach-O thin with LC_FUNCTION_STARTS (+0x100, +0x40 from __TEXT 0x100000000)
    # Build minimal Mach-O 64 LE: header(32) + LC_SEGMENT_64(__TEXT, 72) + LC_FUNCTION_STARTS(16) + deltas
    deltas = bytes([0x80, 0x02, 0x40, 0x00])  # +256, +64, stop
    seg64 = struct.pack("<II16sQQQQIIII", 0x19, 72, b"__TEXT\x00", 0x100000000, 0x4000, 0, 0x4000, 5, 5, 0, 0)
    fn_cmd = struct.pack("<IIII", 0x26, 16, 32 + 72 + 16, len(deltas))
    mh = struct.pack("<IIIIIIII", 0xFEEDFACF, 0x01000007, 3, 2, 2, 72 + 16, 0x200000, 0)
    macho_p = tmp_path / "thin.macho"
    macho_p.write_bytes(mh + seg64 + fn_cmd + deltas)
    mo_env = inspect_unwind_ranges(macho_p)
    starts = mo_env["facets"]["unwind_ranges"]["data"]["slices"][0]["starts"]
    assert [s["address_hex"] for s in starts] == ["0x100000100", "0x100000140"]


def test_initializers_coredump_driver_and_cli(tmp_path: Path) -> None:
    # 1. ELF Initializers (.init_array)
    init_p = tmp_path / "init.elf"
    init_p.write_bytes(_build_elf64_with_sections([(".init_array", 14, 0x600000, struct.pack("<QQ", 0x401100, 0x401200))]))
    ienv = inspect_native_initializers(init_p)
    assert ienv["facets"]["native_initializers"]["data"]["arrays"][".init_array"] == ["0x401100", "0x401200"]

    # 2. ELF ET_CORE PT_NOTE (NT_PRSTATUS SIGSEGV=11 + NT_FILE)
    prstatus = struct.pack("<i", 11) + b"\x00" * 16
    nt_file = struct.pack("<QQ", 1, 4096) + struct.pack("<QQQ", 0x400000, 0x401000, 0) + b"/opt/bin/demo\x00"
    def _note(name: bytes, ntype: int, desc: bytes) -> bytes:
        n_pad = (-len(name)) % 4
        d_pad = (-len(desc)) % 4
        return struct.pack("<III", len(name), len(desc), ntype) + name + b"\x00" * n_pad + desc + b"\x00" * d_pad
    notes_blob = _note(b"CORE\x00", 1, prstatus) + _note(b"CORE\x00", 0x46494C45, nt_file)
    note_off = 64 + 56
    core_p = tmp_path / "demo.core"
    core_p.write_bytes(_build_elf64_with_sections([("note0", 7, 0, notes_blob)], e_type=4, phdrs=[(4, 0, note_off, 0, 0, len(notes_blob), len(notes_blob), 4)]))
    # Wait: phdr came BEFORE blobs in helper, so blobs started at 64 + 56 = 120 -> note_off matches!
    cenv = inspect_elf_core_dump(core_p)
    cdata = cenv["facets"]["elf_core_dump"]["data"]
    assert cdata["crash_classification"] == "SIGSEGV"
    assert cdata["mapped_files"][0]["path"] == "demo"

    # 3. Kernel .ko deep (__ksymtab_gpl + alias)
    ko_p = tmp_path / "drv.ko"
    ko_p.write_bytes(_build_elf64_with_sections([
        (".modinfo", 1, 0, b"license=GPL\x00alias=pci:v00008086d0000100E\x00"),
        ("__ksymtab_gpl", 1, 0, b"\x00" * 16),
        ("__ksymtab_strings", 1, 0, b"demo_export_fn\x00"),
    ], e_type=1))
    kenv = inspect_kernel_driver_deep(ko_p)
    kdata = kenv["facets"]["kernel_driver_deep"]["data"]
    assert kdata["has_ksymtab_gpl"] is True
    assert kdata["hardware_aliases"] == ["pci:v00008086d0000100E"]
    assert kdata["exported_ksym_strings"] == ["demo_export_fn"]

    # 4. CLI check
    runner = CliRunner()
    res = runner.invoke(cli, ["driver-info", str(ko_p)])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["facets"]["kernel_driver_deep"]["data"]["driver_kind"] == "linux_ko"
