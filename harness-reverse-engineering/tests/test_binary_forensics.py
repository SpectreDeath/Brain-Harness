"""Synthetic and adversarial tests for `_tools/re_core/binary_forensics.py` and CLI."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import sys
from types import ModuleType
import zlib

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = HARNESS_ROOT / ".agents" / "skills"
sys.path.insert(0, str(HARNESS_ROOT / "_tools"))

from re_core import binary_forensics as bf  # noqa: E402
from re_core.io_guard import BudgetExceededError, Budgets, TargetFailure, find_machine_paths  # noqa: E402


def _load_cli() -> ModuleType:
    script = SKILLS_DIR / "rea-reverse-engineering" / "scripts" / "binary_forensics.py"
    spec = importlib.util.spec_from_file_location("bf_cli", script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bf_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------ synthetic binary builders


def _build_elf64(
    *,
    e_type: int = 3,
    machine: int = 62,
    endian: str = "<",
    pie: bool = True,
    nx: bool = True,
    relro_full: bool = True,
    with_canary: bool = True,
    extra_sections: dict[str, bytes] | None = None,
    ko_sig_trailer: bool = False,
) -> bytes:
    """Build a valid synthetic ELF64 (or ELF32 BE) image with segments, notes, and optional sections."""
    ehsize, phentsize, shentsize = 64, 56, 64
    dynstr = b"\x00libc.so.6\x00libz.so.1\x00libdemo.so.1\x00/opt/lib\x00" + (b"__stack_chk_fail\x00" if with_canary else b"")
    # Offsets inside dynstr
    off_libc = 1
    off_libz = dynstr.index(b"libz.so.1")
    off_soname = dynstr.index(b"libdemo.so.1")
    off_runpath = dynstr.index(b"/opt/lib")

    # Build PT_NOTE payload: GNU Build-ID (type=3) + GNU Property CET IBT+SHSTK (type=5)
    def make_note(name: bytes, ntype: int, desc: bytes) -> bytes:
        n_pad = (len(name) + 3) & ~3
        d_pad = (len(desc) + 3) & ~3
        return struct.pack(endian + "III", len(name), len(desc), ntype) + name.ljust(n_pad, b"\x00") + desc.ljust(d_pad, b"\x00")

    prop_desc = struct.pack(endian + "III", 0xC0000002, 4, 0x3).ljust(16, b"\x00")
    note_blob = make_note(b"GNU\x00", 3, bytes.fromhex("deadbeefcafebabe")) + make_note(b"GNU\x00", 5, prop_desc)
    interp_blob = b"/lib64/ld-linux-x86-64.so.2\x00"

    phnum = 6 if e_type != 1 else 0
    sh_names = ["", ".shstrtab", ".dynstr"] + list((extra_sections or {}).keys())
    shstrtab = bytearray(b"\x00")
    sh_name_offs: dict[str, int] = {"": 0}
    for nm in sh_names[1:]:
        sh_name_offs[nm] = len(shstrtab)
        shstrtab += nm.encode("utf-8") + b"\x00"

    phoff = ehsize if phnum else 0
    cur = ehsize + phnum * phentsize
    # Align to 8
    cur = (cur + 7) & ~7

    interp_off = cur
    cur += len(interp_blob)
    note_off = cur
    cur += len(note_blob)
    dynstr_off = cur
    cur += len(dynstr)
    cur = (cur + 7) & ~7

    # Dynamic entries at dyn_off, vaddr = 0x100000 + off
    dyn_off = cur
    vbase = 0x100000
    dyn_entries = [
        (1, off_libc),      # DT_NEEDED
        (1, off_libz),      # DT_NEEDED
        (14, off_soname),   # DT_SONAME
        (29, off_runpath),  # DT_RUNPATH
        (5, vbase + dynstr_off),  # DT_STRTAB
        (10, len(dynstr)),  # DT_STRSZ
    ]
    if relro_full:
        dyn_entries.append((24, 0))  # DT_BIND_NOW
    if pie:
        dyn_entries.append((0x6FFFFFFB, 0x08000001 if relro_full else 0x08000000))  # DF_1_PIE | DF_1_NOW
    dyn_entries.append((0, 0))
    dyn_blob = b"".join(struct.pack(endian + "QQ", t, v) for t, v in dyn_entries)
    cur += len(dyn_blob)

    sec_blobs: list[tuple[str, int, bytes]] = [
        (".shstrtab", 3, bytes(shstrtab)),
        (".dynstr", 3, dynstr),
    ]
    for nm, blob in (extra_sections or {}).items():
        sec_blobs.append((nm, 1, blob))

    sec_offsets: list[tuple[str, int, int, int]] = []
    for nm, stype, blob in sec_blobs:
        off = cur
        sec_offsets.append((nm, stype, off, len(blob)))
        cur += len(blob)

    cur = (cur + 7) & ~7
    shoff = cur
    shnum = 1 + len(sec_offsets)
    total_data_end = shoff + shnum * shentsize

    buf = bytearray(total_data_end)
    buf[0:16] = bytes([0x7F, 0x45, 0x4C, 0x46, 2, 1 if endian == "<" else 2, 1, 0]) + b"\x00" * 8
    struct.pack_into(
        endian + "HHIQQQIHHHHHH", buf, 16,
        e_type, machine, 1, vbase + 0x100, phoff, shoff, 0, ehsize, phentsize, phnum, shentsize, shnum, 1,
    )

    # Copy blobs
    buf[interp_off : interp_off + len(interp_blob)] = interp_blob
    buf[note_off : note_off + len(note_blob)] = note_blob
    buf[dynstr_off : dynstr_off + len(dynstr)] = dynstr
    buf[dyn_off : dyn_off + len(dyn_blob)] = dyn_blob
    for _nm, _st, off, _sz in sec_offsets:
        pass
    for idx, (_nm, _st, off, sz) in enumerate(sec_offsets):
        blob = sec_blobs[idx][2]
        buf[off : off + sz] = blob

    if phnum:
        phdrs = [
            (1, 5, 0, vbase, vbase, total_data_end, total_data_end, 0x1000),              # PT_LOAD
            (3, 4, interp_off, vbase + interp_off, 0, len(interp_blob), len(interp_blob), 1),  # PT_INTERP
            (2, 6, dyn_off, vbase + dyn_off, 0, len(dyn_blob), len(dyn_blob), 8),         # PT_DYNAMIC
            (4, 4, note_off, vbase + note_off, 0, len(note_blob), len(note_blob), 4),     # PT_NOTE
            (0x6474E551, 6 if nx else 7, 0, 0, 0, 0, 0, 16),                              # PT_GNU_STACK
            (0x6474E552, 4, 0, vbase, 0, 0x100, 0x100, 1),                                # PT_GNU_RELRO
        ]
        for i, ph in enumerate(phdrs):
            struct.pack_into(endian + "IIQQQQQQ", buf, phoff + i * phentsize, *ph)

    # Section headers
    for i, (nm, stype, off, sz) in enumerate(sec_offsets, start=1):
        struct.pack_into(endian + "IIQQQQIIQQ", buf, shoff + i * shentsize, sh_name_offs[nm], stype, 0, 0, off, sz, 0, 0, 1, 0)

    if ko_sig_trailer:
        sig_payload = b"SIGNER\x00" + b"\xaa" * 16
        trailer = struct.pack(">BBBBBBBBI", 1, 4, 2, 7, 0, 0, 0, 0, 16) + b"~Module signature appended~\n"
        buf += sig_payload + trailer

    return bytes(buf)


def _build_elf32_be() -> bytes:
    ehsize, phentsize = 52, 32
    buf = bytearray(ehsize + phentsize)
    buf[0:16] = bytes([0x7F, 0x45, 0x4C, 0x46, 1, 2, 1, 0]) + b"\x00" * 8
    struct.pack_into(">HHIIIIIHHHHHH", buf, 16, 2, 20, 1, 0x1000, ehsize, 0, 0, ehsize, phentsize, 1, 40, 0, 0)
    struct.pack_into(">IIIIIIII", buf, ehsize, 0x6474E551, 0, 0, 0, 0, 0, 6, 4)  # PT_GNU_STACK RW (NX)
    return bytes(buf)


def _build_pe(
    *,
    bits: int = 64,
    dll_chars: int = 0x4160,  # HIGH_ENTROPY_VA | DYNAMIC_BASE | NX_COMPAT | GUARD_CF
    with_overlay: bool = False,
    with_cert: bool = False,
    dep_v0_blob: bytes | None = None,
) -> bytes:
    """Build a synthetic PE32 or PE32+ binary with .rdata (imports + delay imports) and optional overlay/cert."""
    e_lfanew = 0x80
    opt_size = 240 if bits == 64 else 224
    num_sections = 2 if dep_v0_blob is not None else 1
    headers_end = e_lfanew + 4 + 20 + opt_size + num_sections * 40
    sec_off = 0x400
    sec_rva = 0x1000

    # Build .rdata contents starting at RVA 0x1000
    rdata = bytearray()

    def add_bytes(b: bytes) -> int:
        rva = sec_rva + len(rdata)
        rdata.extend(b)
        return rva

    dll1_rva = add_bytes(b"KERNEL32.dll\x00")
    dll2_rva = add_bytes(b"ADVAPI32.dll\x00")
    fn1_rva = add_bytes(struct.pack("<H", 1) + b"CreateFileW\x00")
    fn2_rva = add_bytes(struct.pack("<H", 2) + b"RegOpenKeyExW\x00")
    # Pad to 8
    while len(rdata) % 8:
        rdata.append(0)

    fmt = "<Q" if bits == 64 else "<I"
    ord_flag = (1 << 63) if bits == 64 else (1 << 31)

    ilt1_rva = add_bytes(struct.pack(fmt, fn1_rva) + struct.pack(fmt, ord_flag | 42) + struct.pack(fmt, 0))
    iat1_rva = add_bytes(struct.pack(fmt, fn1_rva) + struct.pack(fmt, ord_flag | 42) + struct.pack(fmt, 0))
    ilt2_rva = add_bytes(struct.pack(fmt, fn2_rva) + struct.pack(fmt, 0))
    iat2_rva = add_bytes(struct.pack(fmt, fn2_rva) + struct.pack(fmt, 0))

    imp_dir_rva = add_bytes(
        struct.pack("<IIIII", ilt1_rva, 0, 0, dll1_rva, iat1_rva)
        + struct.pack("<IIIII", 0, 0, 0, 0, 0)
    )
    imp_dir_size = 40

    delay_dir_rva = add_bytes(
        struct.pack("<IIIIIIII", 1, dll2_rva, 0, iat2_rva, ilt2_rva, 0, 0, 0)
        + struct.pack("<IIIIIIII", 0, 0, 0, 0, 0, 0, 0, 0)
    )
    delay_dir_size = 64

    rdata_size = ((len(rdata) + 0x1FF) // 0x200) * 0x200
    rdata_padded = bytes(rdata).ljust(rdata_size, b"\x00")

    dep_off = sec_off + rdata_size
    dep_size = ((len(dep_v0_blob) + 0x1FF) // 0x200) * 0x200 if dep_v0_blob is not None else 0
    dep_padded = (dep_v0_blob or b"").ljust(dep_size, b"\x00")

    overlay_blob = b"OVERLAY_DATA_1234" if with_overlay else b""
    cert_blob = b""
    cert_off = 0
    cert_sz = 0
    file_end = sec_off + rdata_size + dep_size + len(overlay_blob)
    if with_cert:
        pkcs = b"\x30\x82\x00\x20CN=Example Code Signing Root\x00"
        dw_len = 8 + len(pkcs)
        cert_entry = struct.pack("<IHH", dw_len, 0x0200, 0x0002) + pkcs
        pad = (8 - (len(cert_entry) % 8)) % 8
        cert_blob = cert_entry + b"\x00" * pad
        cert_off = file_end
        cert_sz = len(cert_blob)
        file_end += cert_sz

    buf = bytearray(file_end)
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, e_lfanew)
    buf[e_lfanew : e_lfanew + 4] = b"PE\x00\x00"
    coff = e_lfanew + 4
    machine = 0x8664 if bits == 64 else 0x014C
    struct.pack_into("<HHIIIHH", buf, coff, machine, num_sections, 0, 0, 0, opt_size, 0x0022)

    opt = coff + 20
    if bits == 64:
        struct.pack_into("<H", buf, opt, 0x020B)
        struct.pack_into("<I", buf, opt + 16, 0x1000)
        struct.pack_into("<Q", buf, opt + 24, 0x140000000)
        struct.pack_into("<I", buf, opt + 60, headers_end)
        struct.pack_into("<H", buf, opt + 70, dll_chars)
        struct.pack_into("<I", buf, opt + 108, 16)
        dd_off = opt + 112
    else:
        struct.pack_into("<H", buf, opt, 0x010B)
        struct.pack_into("<I", buf, opt + 16, 0x1000)
        struct.pack_into("<I", buf, opt + 28, 0x400000)
        struct.pack_into("<I", buf, opt + 60, headers_end)
        struct.pack_into("<H", buf, opt + 70, dll_chars)
        struct.pack_into("<I", buf, opt + 92, 16)
        dd_off = opt + 96

    struct.pack_into("<II", buf, dd_off + 1 * 8, imp_dir_rva, imp_dir_size)
    struct.pack_into("<II", buf, dd_off + 4 * 8, cert_off, cert_sz)
    struct.pack_into("<II", buf, dd_off + 13 * 8, delay_dir_rva, delay_dir_size)

    sec_tbl = opt + opt_size
    buf[sec_tbl : sec_tbl + 8] = b".rdata\x00\x00"
    struct.pack_into("<IIIIIIHHI", buf, sec_tbl + 8, len(rdata), sec_rva, rdata_size, sec_off, 0, 0, 0, 0, 0x40000040)
    if dep_v0_blob is not None:
        s2 = sec_tbl + 40
        buf[s2 : s2 + 8] = b".dep-v0\x00"
        struct.pack_into("<IIIIIIHHI", buf, s2 + 8, len(dep_v0_blob), 0x3000, dep_size, dep_off, 0, 0, 0, 0, 0x40000040)

    buf[sec_off : sec_off + rdata_size] = rdata_padded
    if dep_v0_blob is not None:
        buf[dep_off : dep_off + dep_size] = dep_padded
    if overlay_blob:
        ov_off = sec_off + rdata_size + dep_size
        buf[ov_off : ov_off + len(overlay_blob)] = overlay_blob
    if cert_blob:
        buf[cert_off : cert_off + cert_sz] = cert_blob

    return bytes(buf)


def _build_macho_thin(*, cryptid: int = 1, pie: bool = True, nx: bool = True) -> bytes:
    flags = (0x00200000 if pie else 0) | (0 if nx else 0x00020000) | 0x01000000
    enc_cmd = struct.pack("<IIIII", 0x2C, 24, 0, 0, cryptid) + struct.pack("<I", 0)
    hdr = struct.pack("<IIIIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 1, len(enc_cmd), flags, 0)
    return hdr + enc_cmd


def _build_macho_fat(slices: list[bytes]) -> bytes:
    nfat = len(slices)
    hdr_sz = 8 + nfat * 20
    offset = hdr_sz
    arch_entries = bytearray()
    body = bytearray()
    for sl in slices:
        arch_entries += struct.pack(">IIIII", 0x0100000C, 0, offset, len(sl), 14)
        body += sl
        offset += len(sl)
    return struct.pack(">II", 0xCAFEBABE, nfat) + bytes(arch_entries) + bytes(body)


def _build_go_inline_blob() -> bytes:
    go_ver = b"go1.23.4"
    mod_txt = (
        "path\texample.com/demo/cmd\n"
        "mod\texample.com/demo\tv1.2.3\th1:abc=\n"
        "dep\tgithub.com/pkg/errors\tv0.9.1\th1:xyz=\n"
        "=>\tgithub.com/pkg/errors\tv0.9.1\tgithub.com/alt/errors\tv0.9.2\n"
        "build\t-compiler=gc\n"
    ).encode("utf-8")

    def uvarint(n: int) -> bytes:
        out = bytearray()
        while True:
            b = n & 0x7F
            n >>= 7
            if n:
                out.append(b | 0x80)
            else:
                out.append(b)
                return bytes(out)

    hdr = bytearray(32)
    hdr[0:14] = b"\xff Go buildinf:"
    hdr[14] = 8
    hdr[15] = 0x02  # little-endian + inline
    return bytes(hdr) + uvarint(len(go_ver)) + go_ver + uvarint(len(mod_txt)) + mod_txt


def _uvarint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _build_wasm_with_dep_v0(dep_blob: bytes) -> bytes:
    name = b".dep-v0"
    payload = _uvarint(len(name)) + name + dep_blob
    return b"\x00asm\x01\x00\x00\x00\x00" + _uvarint(len(payload)) + payload


# ------------------------------------------------------------------ tests


def test_elf64_and_elf32_be_hardening_dynamic_notes_and_ko(tmp_path: Path) -> None:
    elf64 = tmp_path / "sample.elf"
    elf64.write_bytes(_build_elf64(pie=True, nx=True, relro_full=True, with_canary=True))
    env = bf.analyze_elf_forensics(elf64)
    h = env["facets"]["hardening"]["data"]
    assert (h["class"], h["pie"], h["nx"], h["relro"], h["stack_canary"]) == (64, True, True, "full", True)
    assert h["cet_ibt"] is True and h["cet_shstk"] is True

    dyn = env["facets"]["elf_dynamic"]["data"]
    assert dyn["needed"] == ["libc.so.6", "libz.so.1"]
    assert dyn["soname"] == "libdemo.so.1"
    assert dyn["runpath"] == ["/opt/lib"]

    notes = env["facets"]["elf_notes"]["data"]
    assert notes["build_id"] == "deadbeefcafebabe"
    assert env["facets"]["kernel_module"]["state"] == "unknown"

    # ELF32 Big-Endian
    elf32 = tmp_path / "be32.elf"
    elf32.write_bytes(_build_elf32_be())
    h32 = bf.analyze_hardening(elf32)["facets"]["hardening"]["data"]
    assert h32["class"] == 32 and h32["endianness"] == "big" and h32["nx"] is True and h32["pie"] is False

    # Linux .ko with .modinfo + signature trailer
    modinfo = b"license=GPL\x00vermagic=6.8.0 SMP\x00depends=usbcore\x00"
    ko_path = tmp_path / "demo.ko"
    ko_path.write_bytes(_build_elf64(e_type=1, extra_sections={".modinfo": modinfo, "__versions": b"\x11\x22\x33\x44\x00" * 16}, ko_sig_trailer=True))
    ko_env = bf.analyze_elf_forensics(ko_path)
    ko = ko_env["facets"]["kernel_module"]["data"]
    assert ko["is_kernel_module"] is True
    assert ko["license"] == "GPL" and ko["vermagic"] == "6.8.0 SMP"
    assert ko["module_signature"]["present"] is True and ko["module_signature"]["verified"] is None


def test_pe32_and_pe64_hardening_imphash_overlay_and_certs(tmp_path: Path) -> None:
    expected_imphash = hashlib.md5(b"kernel32.createfilew,kernel32.ord42").hexdigest()
    for bits in (32, 64):
        pe = tmp_path / f"app{bits}.exe"
        pe.write_bytes(_build_pe(bits=bits, with_overlay=True, with_cert=True))
        env = bf.analyze_pe_forensics(pe)
        h = env["facets"]["hardening"]["data"]
        assert (h["class"], h["aslr"], h["dep_nx"], h["cfg"], h["authenticode_present"]) == (bits, True, True, True, True)
        imp = env["facets"]["pe_imports"]["data"]
        assert imp["imphash"] == expected_imphash
        assert imp["import_dll_count"] == 1 and imp["delay_dll_count"] == 1
        assert env["facets"]["pe_overlay"]["data"]["present"] is True
        certs = env["facets"]["pe_certificates"]["data"]
        assert certs["verified"] is None and len(certs["certificates"]) == 1
        assert any("Example Code Signing Root" in s for s in certs["certificates"][0]["extracted_strings"])


def test_macho_thin_and_universal_fat_slices(tmp_path: Path) -> None:
    thin = tmp_path / "thin.macho"
    thin.write_bytes(_build_macho_thin(cryptid=1, pie=True, nx=True))
    h = bf.analyze_hardening(thin)["facets"]["hardening"]["data"]
    assert h["universal"] is False and h["pie"] is True and h["nx"] is True and h["any_encrypted"] is True

    fat = tmp_path / "fat.macho"
    fat.write_bytes(_build_macho_fat([_build_macho_thin(cryptid=0), _build_macho_thin(cryptid=1)]))
    hf = bf.analyze_hardening(fat)["facets"]["hardening"]["data"]
    assert hf["universal"] is True and hf["slice_count"] == 2 and hf["any_encrypted"] is True


def test_go_and_rust_sbom_and_cyclonedx(tmp_path: Path) -> None:
    go_elf = tmp_path / "go_app.elf"
    go_elf.write_bytes(_build_elf64(extra_sections={".go.buildinfo": _build_go_inline_blob()}))
    go_env = bf.extract_binary_sbom(go_elf)
    go_data = go_env["facets"]["sbom"]["data"]["go"]
    assert go_data["go_version"] == "go1.23.4"
    assert go_data["main_module"]["name"] == "example.com/demo"
    assert go_data["dependencies"][0]["name"] == "github.com/pkg/errors"
    assert go_data["replacements"][0]["to"] == "github.com/alt/errors"

    cdx_go = bf.to_cyclonedx(go_env)
    assert cdx_go["bomFormat"] == "CycloneDX" and cdx_go["specVersion"] == "1.5"
    assert any(c["purl"].startswith("pkg:golang/example.com/demo@") for c in cdx_go["components"])

    cargo_json = json.dumps({
        "packages": [
            {"name": "my-crate", "version": "0.1.0", "source": "local", "kind": "bin", "dependencies": [1], "root": True},
            {"name": "serde", "version": "1.0.210", "source": "crates.io", "kind": "lib", "dependencies": [], "root": False},
        ]
    }).encode("utf-8")
    dep_blob = zlib.compress(cargo_json)

    for target_name, raw in (
        ("rust.elf", _build_elf64(extra_sections={".dep-v0": dep_blob})),
        ("rust.wasm", _build_wasm_with_dep_v0(dep_blob)),
        ("rust.exe", _build_pe(bits=64, dep_v0_blob=dep_blob)),
    ):
        p = tmp_path / target_name
        p.write_bytes(raw)
        env = bf.extract_binary_sbom(p)
        cdx1 = bf.to_cyclonedx(env)
        cdx2 = bf.to_cyclonedx(env)
        assert cdx1["serialNumber"] == cdx2["serialNumber"] and cdx1["serialNumber"].startswith("urn:uuid:")
        assert any(c["purl"] == "pkg:cargo/serde@1.0.210" for c in cdx1["components"])


def test_cli_subcommands_and_path_sanitization(tmp_path: Path) -> None:
    cli_mod = _load_cli()
    runner = CliRunner()
    pe = tmp_path / "cli_test.exe"
    pe.write_bytes(_build_pe(bits=64))
    out_file = tmp_path / "out.json"

    for args in (
        ["inspect", str(pe), "--output", str(out_file)],
        ["hardening", str(pe)],
        ["pe-imports", str(pe)],
        ["pe-certs", str(pe)],
    ):
        res = runner.invoke(cli_mod.cli, args)
        assert res.exit_code == 0, res.output
        assert find_machine_paths(res.output) == []

    elf = tmp_path / "cli_test.elf"
    elf.write_bytes(_build_elf64(extra_sections={".go.buildinfo": _build_go_inline_blob()}))
    assert runner.invoke(cli_mod.cli, ["elf-info", str(elf)]).exit_code == 0
    sbom_res = runner.invoke(cli_mod.cli, ["sbom", str(elf), "--format", "cyclonedx"])
    assert sbom_res.exit_code == 0 and json.loads(sbom_res.output)["bomFormat"] == "CycloneDX"


def test_adversarial_truncation_malformed_budget_and_zlib_bomb(tmp_path: Path) -> None:
    valid_elf = _build_elf64()
    for cut in (0, 8, 20, 64 + 10):
        bad = tmp_path / f"cut_{cut}.elf"
        bad.write_bytes(valid_elf[:cut])
        with pytest.raises(TargetFailure) as exc:
            bf.inspect_binary(bad)
        assert exc.value.failure_kind in {"truncated", "unrecognized"}

    rand = tmp_path / "random.bin"
    rand.write_bytes(b"NOT_A_BINARY_AT_ALL_1234567890")
    with pytest.raises(TargetFailure) as exc_unrec:
        bf.inspect_binary(rand)
    assert exc_unrec.value.failure_kind == "unrecognized"

    # Tiny --max-bytes triggers BudgetExceededError via CLI with parameter/effective_value/required_value
    cli_mod = _load_cli()
    runner = CliRunner()
    elf = tmp_path / "big.elf"
    elf.write_bytes(valid_elf)
    res = runner.invoke(cli_mod.cli, ["inspect", str(elf), "--max-bytes", "32"])
    assert res.exit_code == 1
    err_obj = json.loads(res.stderr or res.output)["error"]
    assert err_obj["code"] == "resource_constraint"
    assert err_obj["details"]["limit"]["parameter"] == "max_bytes"
    assert err_obj["details"]["limit"]["required_value"] == len(valid_elf)

    # Zlib bomb in .dep-v0 capped cleanly
    bomb = zlib.compress(b"A" * 2_000_000)
    bomb_wasm = tmp_path / "bomb.wasm"
    bomb_wasm.write_bytes(_build_wasm_with_dep_v0(bomb))
    with pytest.raises(BudgetExceededError):
        bf.extract_binary_sbom(bomb_wasm, budgets=Budgets(max_bytes=200_000))


def test_single_byte_mutation_fuzz_never_raises_unhandled_exceptions(tmp_path: Path) -> None:
    """Flipping any header byte in valid ELF/PE/Mach-O must only yield valid output or TargetFailure/BudgetExceededError."""
    samples = [
        ("fuzz.elf", _build_elf64()),
        ("fuzz.exe", _build_pe(bits=32)),
        ("fuzz.macho", _build_macho_thin()),
    ]
    for fname, raw in samples:
        target = tmp_path / fname
        for pos in range(0, min(len(raw), 160), 4):
            mutated = bytearray(raw)
            mutated[pos] ^= 0xFF
            target.write_bytes(bytes(mutated))
            try:
                env = bf.inspect_binary(target)
                assert env["evidence_id"].startswith("ev:")
            except (TargetFailure, BudgetExceededError):
                pass


def test_macho_depth_load_commands_symtab_and_negatives(tmp_path: Path) -> None:
    def pad4(b: bytes) -> bytes:
        return b + b"\x00" * ((4 - (len(b) % 4)) % 4)

    flags = 0x00200000 | 0x01000000
    # Build LC_UUID, LC_LOAD_DYLIB, LC_RPATH, LC_MAIN, LC_CODE_SIGNATURE, LC_SEGMENT_64 (1 packed sec), LC_SYMTAB
    lc_uuid = struct.pack("<II", 0x1B, 24) + bytes.fromhex("00112233445566778899aabbccddeeff")
    dylib_name = pad4(b"/usr/lib/libSystem.B.dylib\x00")
    lc_dylib = struct.pack("<IIIIII", 0xC, 24 + len(dylib_name), 24, 0, 0x05120304, 0x00010000) + dylib_name
    rpath_str = pad4(b"@executable_path/../Frameworks\x00")
    lc_rpath = struct.pack("<III", 0x8000001C, 12 + len(rpath_str), 12) + rpath_str
    lc_main = struct.pack("<IIQQ", 0x80000028, 24, 0x4000, 0)
    lc_codesig = struct.pack("<IIII", 0x1D, 16, 16, 32)
    packed_blob = bytes((i * 73 + 19) & 0xFF for i in range(256))
    # Segment + 1 section header (72 + 80 = 152 bytes)
    lc_symtab_len = 24
    seg_cmd_len = 72 + 80
    hdr_end = 32
    total_cmds = len(lc_uuid) + len(lc_dylib) + len(lc_rpath) + len(lc_main) + len(lc_codesig) + seg_cmd_len + lc_symtab_len
    sec_file_off = hdr_end + total_cmds
    sym_off = sec_file_off + len(packed_blob)
    strtab = b"\x00_main\x00_helper\x00"
    str_off = sym_off + 2 * 16
    syms_blob = struct.pack("<IBBHQ", 1, 0x0F, 1, 0, 0x1000) + struct.pack("<IBBHQ", 7, 0x0E, 1, 0, 0x1020)
    lc_symtab = struct.pack("<IIIIII", 0x2, 24, sym_off, 2, str_off, len(strtab))
    sec_hdr = (
        b"__text".ljust(16, b"\x00")
        + b"__TEXT".ljust(16, b"\x00")
        + struct.pack("<QQIIIIIIII", 0x1000, len(packed_blob), sec_file_off, 2, 0, 0, 0x80000400, 0, 0, 0)
    )
    seg_hdr = struct.pack("<II", 0x19, seg_cmd_len) + b"__TEXT".ljust(16, b"\x00") + struct.pack("<QQQQIIII", 0, 0x1000, 0, len(packed_blob), 5, 5, 1, 0)
    cmds = lc_uuid + lc_dylib + lc_rpath + lc_main + lc_codesig + seg_hdr + sec_hdr + lc_symtab
    hdr = struct.pack("<IIIIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 7, len(cmds), flags, 0)
    macho_path = tmp_path / "deep.macho"
    macho_path.write_bytes(hdr + cmds + packed_blob + syms_blob + strtab)

    env = bf.analyze_macho_forensics(macho_path)
    lc = env["facets"]["macho_load_commands"]["data"]
    sl = lc["slices"][0]
    assert sl["uuid"] == "00112233-4455-6677-8899-aabbccddeeff"
    assert sl["dylibs"][0]["name"] == "/usr/lib/libSystem.B.dylib"
    assert sl["dylibs"][0]["current_version"] == "1298.3.4"
    assert sl["rpaths"] == ["@executable_path/../Frameworks"]
    assert sl["entry_point"] == {"entryoff": 0x4000, "stacksize": 0}
    assert sl["code_signature"]["present"] is True and sl["code_signature"]["verified"] is None
    assert [s["name"] for s in sl["symbols"]] == ["_main", "_helper"]
    assert sl["symbols"][0]["external"] is True and sl["symbols"][1]["external"] is False

    ent = env["facets"]["section_entropy"]["data"]
    assert ent["section_count"] == 1
    assert ent["sections"][0]["entropy"] >= 7.2
    assert ent["packed_suspect"] is True

    # Negative 1: truncated LC_SYMTAB reports error & partial coverage instead of crashing
    bad_sym = struct.pack("<IIIIII", 0x2, 24, 99999, 5, 99999, 100)
    bad_hdr = struct.pack("<IIIIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 1, len(bad_sym), flags, 0)
    bad_p = tmp_path / "bad_sym.macho"
    bad_p.write_bytes(bad_hdr + bad_sym)
    bad_env = bf.analyze_macho_forensics(bad_p)
    assert bad_env["facets"]["macho_load_commands"]["coverage"]["status"] == "partial"
    assert bad_env["facets"]["macho_load_commands"]["data"]["slices"][0]["symbols_error"]

    # Negative 2: malformed LC_UUID cmdsize raises TargetFailure("malformed")
    bad_uuid = struct.pack("<II", 0x1B, 12) + b"\x00" * 4
    bad_uuid_p = tmp_path / "bad_uuid.macho"
    bad_uuid_p.write_bytes(struct.pack("<IIIIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 1, len(bad_uuid), flags, 0) + bad_uuid)
    with pytest.raises(TargetFailure) as exc_u:
        bf.analyze_macho_forensics(bad_uuid_p)
    assert exc_u.value.failure_kind == "malformed"

    # Negative 3: out-of-bounds dylib string offset raises TargetFailure("malformed")
    bad_dyl = struct.pack("<IIIIII", 0xC, 24, 999, 0, 0, 0)
    bad_dyl_p = tmp_path / "bad_dyl.macho"
    bad_dyl_p.write_bytes(struct.pack("<IIIIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 1, len(bad_dyl), flags, 0) + bad_dyl)
    with pytest.raises(TargetFailure) as exc_d:
        bf.analyze_macho_forensics(bad_dyl_p)
    assert exc_d.value.failure_kind == "malformed"

    # Negative 4: out-of-bounds Mach-O section reports entropy=None and partial coverage
    oob_sec = (
        b"__data".ljust(16, b"\x00")
        + b"__DATA".ljust(16, b"\x00")
        + struct.pack("<QQIIIIIIII", 0x2000, 128, 99999, 0, 0, 0, 0, 0, 0, 0)
    )
    oob_seg = struct.pack("<II", 0x19, 152) + b"__DATA".ljust(16, b"\x00") + struct.pack("<QQQQIIII", 0, 128, 0, 128, 3, 3, 1, 0)
    oob_p = tmp_path / "oob_sec.macho"
    oob_p.write_bytes(struct.pack("<IIIIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 1, 152, flags, 0) + oob_seg + oob_sec)
    oob_env = bf.analyze_macho_forensics(oob_p)
    assert oob_env["facets"]["section_entropy"]["data"]["sections"][0]["entropy"] is None
    assert oob_env["facets"]["section_entropy"]["coverage"]["status"] == "partial"


def test_pe_exports_named_ordinal_forwarded_and_negatives(tmp_path: Path) -> None:
    def build_pe_with_exports(*, exp_dir_rva: int | None = None, num_funcs: int = 3) -> bytes:
        sec_rva = 0x1000
        # Layout inside .rdata at RVA 0x1000:
        # 0x00: IMAGE_EXPORT_DIRECTORY (40B)
        # 0x28: funcs[num_funcs] (4B each)
        # names/ords/strings after
        funcs_off = 0x28
        names_off = funcs_off + max(num_funcs, 3) * 4
        ords_off = names_off + 2 * 4
        str_off = ords_off + 2 * 2
        dll_nm = b"demo.dll\x00"
        nm1 = b"AlphaFunc\x00"
        nm2 = b"ForwardedFunc\x00"
        fwd_str = b"NTDLL.RtlAllocateHeap\x00"
        s_dll = str_off
        s_nm1 = s_dll + len(dll_nm)
        s_nm2 = s_nm1 + len(nm1)
        s_fwd = s_nm2 + len(nm2)
        exp_sz = s_fwd + len(fwd_str)

        blob = bytearray(max(512, exp_sz + 32))
        struct.pack_into(
            "<IIHHIIIIIII", blob, 0,
            0, 0, 0, 0, sec_rva + s_dll, 10, num_funcs, 2,
            sec_rva + funcs_off, sec_rva + names_off, sec_rva + ords_off,
        )
        # func 0 -> named RVA 0x2000; func 1 -> ordinal-only RVA 0x2040; func 2 -> forwarded inside export dir
        struct.pack_into("<III", blob, funcs_off, 0x2000, 0x2040, sec_rva + s_fwd)
        struct.pack_into("<II", blob, names_off, sec_rva + s_nm1, sec_rva + s_nm2)
        struct.pack_into("<HH", blob, ords_off, 0, 2)
        blob[s_dll : s_dll + len(dll_nm)] = dll_nm
        blob[s_nm1 : s_nm1 + len(nm1)] = nm1
        blob[s_nm2 : s_nm2 + len(nm2)] = nm2
        blob[s_fwd : s_fwd + len(fwd_str)] = fwd_str

        # Minimal PE32+ with 1 section (.rdata)
        buf = bytearray(0x200 + len(blob))
        buf[0:2] = b"MZ"
        struct.pack_into("<I", buf, 0x3C, 0x80)
        buf[0x80:0x84] = b"PE\x00\x00"
        coff = 0x84
        opt_size = 240
        struct.pack_into("<HHIIIHH", buf, coff, 0x8664, 1, 0, 0, 0, opt_size, 0x2000)
        opt = coff + 20
        struct.pack_into("<H", buf, opt, 0x020B)
        struct.pack_into("<I", buf, opt + 16, 0x1000)
        struct.pack_into("<Q", buf, opt + 24, 0x140000000)
        struct.pack_into("<I", buf, opt + 60, 0x200)
        struct.pack_into("<H", buf, opt + 70, 0x0160)
        struct.pack_into("<I", buf, opt + 108, 16)
        dd_off = opt + 112
        struct.pack_into("<II", buf, dd_off + 0, sec_rva if exp_dir_rva is None else exp_dir_rva, exp_sz)
        sec_tbl = opt + opt_size
        buf[sec_tbl : sec_tbl + 8] = b".rdata\x00\x00"
        struct.pack_into("<IIIIIIHHI", buf, sec_tbl + 8, len(blob), sec_rva, len(blob), 0x200, 0, 0, 0, 0, 0x40000040)
        buf[0x200 : 0x200 + len(blob)] = blob
        return bytes(buf)

    pe_path = tmp_path / "exports.dll"
    pe_path.write_bytes(build_pe_with_exports())
    env = bf.analyze_pe_forensics(pe_path)
    ex = env["facets"]["pe_exports"]["data"]
    assert ex["dll_name"] == "demo.dll"
    assert ex["ordinal_base"] == 10
    assert ex["export_count"] == 3
    assert ex["forwarded_count"] == 1
    by_ord = {e["ordinal"]: e for e in ex["exports"]}
    assert by_ord[10]["name"] == "AlphaFunc" and by_ord[10]["forwarder"] is None
    assert by_ord[11]["name"] is None
    assert by_ord[12]["name"] == "ForwardedFunc" and by_ord[12]["forwarder"] == "NTDLL.RtlAllocateHeap"

    # Negative 1: unmapped export directory RVA returns unknown facet
    unmapped_p = tmp_path / "unmapped_exp.dll"
    unmapped_p.write_bytes(build_pe_with_exports(exp_dir_rva=0x90000))
    u_env = bf.analyze_pe_forensics(unmapped_p)
    assert u_env["facets"]["pe_exports"]["state"] == "unknown"

    # Negative 2: num_funcs > max_records raises BudgetExceededError
    huge_p = tmp_path / "huge_exp.dll"
    huge_p.write_bytes(build_pe_with_exports(num_funcs=50))
    with pytest.raises(BudgetExceededError):
        bf.analyze_pe_forensics(huge_p, budgets=Budgets(max_records=10))


def test_elf_symbols_relocations_section_entropy_and_negatives(tmp_path: Path) -> None:
    def build_elf64_sym_rel(*, bad_entsize: int = 0, sym_idx_in_rel: int = 1, high_ent_sec: bool = True) -> bytes:
        strtab = b"\x00hello_fn\x00ext_sym\x00"
        # STN_UNDEF + hello_fn (GLOBAL FUNC) + ext_sym (WEAK OBJECT)
        symtab = (
            struct.pack("<IBBHQQ", 0, 0, 0, 0, 0, 0)
            + struct.pack("<IBBHQQ", 1, (1 << 4) | 2, 0, 1, 0x1040, 32)
            + struct.pack("<IBBHQQ", 10, (2 << 4) | 1, 2, 2, 0x2000, 8)
        )
        rela = struct.pack("<QQq", 0x1050, (sym_idx_in_rel << 32) | 2, -4)
        blob_sec = bytes((i * 131 + 7) & 0xFF for i in range(256)) if high_ent_sec else (b"\x00" * 256)
        names = ["", ".shstrtab", ".strtab", ".symtab", ".rela.text", ".blob"]
        shstrtab = bytearray(b"\x00")
        name_offs: dict[str, int] = {"": 0}
        for nm in names[1:]:
            name_offs[nm] = len(shstrtab)
            shstrtab += nm.encode("ascii") + b"\x00"
        secs = [
            (".shstrtab", 3, bytes(shstrtab), 0, 0, 0),
            (".strtab", 3, strtab, 0, 0, 0),
            (".symtab", 2, symtab, 2, 1, bad_entsize or 24),
            (".rela.text", 4, rela, 3, 0, 24),
            (".blob", 1, blob_sec, 0, 0, 0),
        ]
        ehsize, shentsize = 64, 64
        cur = ehsize
        recs = []
        blobs = []
        for nm, stype, data, link, info, entsz in secs:
            recs.append((nm, stype, cur, len(data), link, info, entsz))
            blobs.append(data)
            cur += len(data)
        shoff = (cur + 7) & ~7
        shnum = 1 + len(recs)
        buf = bytearray(shoff + shnum * shentsize)
        buf[0:16] = bytes([0x7F, 0x45, 0x4C, 0x46, 2, 1, 1, 0]) + b"\x00" * 8
        struct.pack_into("<HHIQQQIHHHHHH", buf, 16, 1, 62, 1, 0, 0, shoff, 0, ehsize, 0, 0, shentsize, shnum, 1)
        for (_nm, _st, off, sz, _ln, _inf, _es), data in zip(recs, blobs):
            buf[off : off + sz] = data
        for i, (nm, stype, off, sz, link, info, entsz) in enumerate(recs, start=1):
            struct.pack_into("<IIQQQQIIQQ", buf, shoff + i * shentsize, name_offs[nm], stype, 0, 0, off, sz, link, info, 1, entsz)
        return bytes(buf)

    elf_p = tmp_path / "sym_rel.o"
    elf_p.write_bytes(build_elf64_sym_rel())
    env = bf.analyze_elf_forensics(elf_p)

    syms = env["facets"]["elf_symbols"]["data"]
    assert syms["symbol_count"] == 2
    assert syms["symbols"][0]["name"] == "hello_fn" and syms["symbols"][0]["bind"] == "GLOBAL" and syms["symbols"][0]["type"] == "FUNC"
    assert syms["symbols"][1]["name"] == "ext_sym" and syms["symbols"][1]["bind"] == "WEAK" and syms["symbols"][1]["visibility"] == "HIDDEN"

    rels = env["facets"]["elf_relocations"]["data"]
    assert rels["relocation_count"] == 1
    assert rels["relocations"][0]["symbol"] == "hello_fn"
    assert rels["relocations"][0]["type"] == 2
    assert rels["relocations"][0]["addend"] == -4

    ent = env["facets"]["section_entropy"]["data"]
    by_name = {s["name"]: s for s in ent["sections"]}
    assert by_name[".blob"]["entropy"] >= 7.2 and by_name[".blob"]["packed_suspect"] is True

    # Negative 1: low-entropy zeroed section is NOT flagged packed_suspect
    zero_p = tmp_path / "zero.o"
    zero_p.write_bytes(build_elf64_sym_rel(high_ent_sec=False))
    z_ent = bf.analyze_elf_forensics(zero_p)["facets"]["section_entropy"]["data"]
    assert {s["name"]: s for s in z_ent["sections"]}[".blob"]["entropy"] == 0.0
    assert z_ent["packed_suspect"] is False

    # Negative 2: unresolved relocation symbol index yields partial coverage (absence_claimable=False)
    unres_p = tmp_path / "unres.o"
    unres_p.write_bytes(build_elf64_sym_rel(sym_idx_in_rel=99))
    u_rel = bf.analyze_elf_forensics(unres_p)["facets"]["elf_relocations"]
    assert u_rel["coverage"]["status"] == "partial"
    assert u_rel["coverage"]["absence_claimable"] is False
    assert u_rel["data"]["unresolved_count"] == 1

    # Negative 3: malformed symbol table entsize raises TargetFailure("malformed")
    bad_ent_p = tmp_path / "bad_ent.o"
    bad_ent_p.write_bytes(build_elf64_sym_rel(bad_entsize=8))
    with pytest.raises(TargetFailure) as exc_e:
        bf.analyze_elf_forensics(bad_ent_p)
    assert exc_e.value.failure_kind == "malformed"
