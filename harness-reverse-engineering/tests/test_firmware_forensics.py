"""Tests for _tools/re_core firmware & embedded forensics + firmware_forensics.py CLI."""

from __future__ import annotations

import importlib.util
import json
import struct
import sys
import uuid
from pathlib import Path

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from re_core.firmware_forensics import (
    inspect_devicetree,
    inspect_firmware_image,
    inspect_image4,
    inspect_vector_table,
)
from re_core.io_guard import TargetFailure

SCRIPT_PATH = HARNESS_ROOT / ".agents" / "skills" / "rea-reverse-engineering" / "scripts" / "firmware_forensics.py"
_SPEC = importlib.util.spec_from_file_location("firmware_forensics_cli", SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
cli = _MOD.cli


def _facet(env: dict, name: str) -> dict:
    return env["facets"][name]


def _build_fdt(*, nonzero_pad: bool = False, version: int = 17, last_comp: int = 16) -> bytes:
    strings = b"compatible\x00model\x00bootargs\x00serial0\x00phandle\x00interrupt-parent\x00"
    str_off = {
        "compatible": 0,
        "model": 11,
        "bootargs": 17,
        "serial0": 26,
        "phandle": 34,
        "interrupt-parent": 42,
    }
    buf = bytearray()

    def _pad4(val: bytes, non_zero: bool = False) -> bytes:
        rem = (-len(val)) % 4
        if rem == 0:
            return val
        return val + (b"\xAA" * rem if non_zero else b"\x00" * rem)

    def _begin(name: str) -> None:
        buf.extend(struct.pack(">I", 1))
        buf.extend(_pad4(name.encode("ascii") + b"\x00"))

    def _end() -> None:
        buf.extend(struct.pack(">I", 2))

    def _prop(name: str, val: bytes, nz: bool = False) -> None:
        buf.extend(struct.pack(">III", 3, len(val), str_off[name]))
        buf.extend(_pad4(val, non_zero=nz))

    _begin("")
    _prop("compatible", b"rea,board\x00arm,vexpress\x00")
    _prop("model", b"REA DTB Test\x00", nz=nonzero_pad)
    _begin("chosen")
    _prop("bootargs", b"console=ttyS0\x00")
    _end()
    _begin("aliases")
    _prop("serial0", b"/serial@1000\x00")
    _end()
    _begin("serial@1000")
    _prop("phandle", struct.pack(">I", 7))
    _end()
    _begin("consumer")
    _prop("interrupt-parent", struct.pack(">I", 7))
    _end()
    _end()
    buf.extend(struct.pack(">I", 9))

    rsv = struct.pack(">QQQQ", 0x80000000, 0x1000, 0, 0)
    hdr_size = 40
    off_rsv = hdr_size
    off_struct = off_rsv + len(rsv)
    off_strings = off_struct + len(buf)
    totalsize = off_strings + len(strings)
    hdr = struct.pack(
        ">10I",
        0xD00DFEED,
        totalsize,
        off_struct,
        off_strings,
        off_rsv,
        version,
        last_comp,
        0,
        len(strings),
        len(buf),
    )
    return hdr + rsv + bytes(buf) + strings


def _der_len(n: int) -> bytes:
    if n < 128:
        return bytes([n])
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def _der_tlv(tag: bytes, payload: bytes) -> bytes:
    return tag + _der_len(len(payload)) + payload


def _der_ia5(s: str) -> bytes:
    return _der_tlv(b"\x16", s.encode("ascii"))


def _der_oct(b: bytes) -> bytes:
    return _der_tlv(b"\x04", b)


def _der_seq(*items: bytes) -> bytes:
    return _der_tlv(b"\x30", b"".join(items))


def _der_private_4cc(code: str, inner: bytes) -> bytes:
    tag_num = int.from_bytes(code.encode("ascii"), "big")
    # high-tag base-128 big endian
    parts = []
    v = tag_num
    while v:
        parts.append(v & 0x7F)
        v >>= 7
    parts.reverse()
    out = bytearray([0xFF])  # class=3 (0xC0), constructed=1 (0x20), high-tag=0x1F
    for idx, p in enumerate(parts):
        out.append(p | (0x80 if idx < len(parts) - 1 else 0))
    return bytes(out) + _der_len(len(inner)) + inner


def test_devicetree_fdt_and_dtbo(tmp_path: Path) -> None:
    dtb_path = tmp_path / "board.dtb"
    dtb_path.write_bytes(_build_fdt(nonzero_pad=True) + b"\x99\x88")
    env = inspect_devicetree(dtb_path)
    assert env["artifact"]["detected_kind"] == "devicetree-fdt"
    derived = _facet(env, "derived")["data"]
    assert derived["root_model"] == "REA DTB Test"
    assert derived["root_compatible"] == ["rea,board", "arm,vexpress"]
    assert derived["aliases"] == {"serial0": "/serial@1000"}
    assert derived["phandle_references"][0]["target_path"] == "/serial@1000"
    lims = _facet(env, "limitations")["data"]
    assert any("trailing bytes" in ln for ln in lims)
    assert any("nonzero padding" in ln for ln in lims)

    # DTBO container with 1 embedded FDT
    fdt_blob = _build_fdt()
    dtbo_hdr = struct.pack(">8I", 0xD7B7AB1E, 64 + len(fdt_blob), 32, 32, 1, 32, 4096, 0)
    dtbo_entry = struct.pack(">8I", len(fdt_blob), 64, 1, 2, 0, 0, 0, 0)
    dtbo_path = tmp_path / "overlay.dtbo"
    dtbo_path.write_bytes(dtbo_hdr + dtbo_entry + fdt_blob)
    dtbo_env = inspect_devicetree(dtbo_path)
    assert dtbo_env["artifact"]["detected_kind"] == "devicetree-dtbo"
    assert _facet(dtbo_env, "dtbo_entries")["data"][0]["root_model"] == "REA DTB Test"

    # Unsupported FDT version fails cleanly
    bad_dtb = tmp_path / "old.dtb"
    bad_dtb.write_bytes(_build_fdt(version=2, last_comp=1))
    with pytest.raises(TargetFailure) as exc:
        inspect_devicetree(bad_dtb)
    assert exc.value.failure_kind == "unsupported"


def test_vector_tables_cortexm_riscv_and_svd(tmp_path: Path) -> None:
    # Cortex-M7 table: valid MSP, Reset(Thumb), Non-Thumb HardFault, nonzero Reserved_7, shared handlers, IRQ0/IRQ16
    words = [0] * 33
    words[0] = 0x20020000
    words[1] = 0x08000101
    words[2] = 0x08000201
    words[3] = 0x08000300  # missing thumb bit!
    words[7] = 0xDEADBEEF  # nonzero reserved on armv7e-m!
    words[11] = 0x08000201  # shares NMI handler
    words[16 + 0] = 0x08000401
    words[16 + 16] = 0x08000501
    bin_path = tmp_path / "fw.bin"
    bin_path.write_bytes(struct.pack(f"<{len(words)}I", *words))

    svd_path = tmp_path / "chip.svd"
    svd_path.write_text(
        "<device><peripherals><peripheral><interrupt><name>WWDG</name><value>0</value></interrupt>"
        "<interrupt><name>DMA1_CH0</name><value>0x10</value></interrupt></peripheral></peripherals></device>",
        encoding="utf-8",
    )
    env = inspect_vector_table(bin_path, arch="armv7e-m", base_address=0x08000000, svd_xml_path=svd_path)
    assert env["artifact"]["detected_kind"] == "cortex-m-vector-table"
    anom = _facet(env, "anomalies")["data"]
    issues = {a["issue"] for a in anom}
    assert "missing_thumb_bit" in issues
    assert "nonzero_reserved" in issues
    shared = _facet(env, "shared_handlers")["data"]
    assert "0x08000200" in shared and len(shared["0x08000200"]) == 2
    vecs = _facet(env, "vectors")["data"]
    assert vecs[16]["name"] == "IRQ0 (WWDG)"
    assert vecs[32]["name"] == "IRQ16 (DMA1_CH0)"

    # XXE rejection in SVD
    xxe_svd = tmp_path / "evil.svd"
    xxe_svd.write_text('<!DOCTYPE foo [<!ENTITY xxe "bar">]><device/>', encoding="utf-8")
    with pytest.raises(TargetFailure) as exc:
        inspect_vector_table(bin_path, arch="armv7-m", svd_xml_path=xxe_svd)
    assert exc.value.failure_kind == "malformed"

    # RISC-V mtvec JAL (+0x20 from 0x1000) + C.J (+0x10 from 0x1004)
    # JAL x0, +0x20 -> imm[20]=0, imm[10:1]=0x10 (16), rd=0, opcode=0x6f
    jal_word = (0x10 << 21) | 0x6F
    # C.J +0x10 -> imm[11]=0, b4(bit11)=1, b3_1=0 -> target bit4=1 => low16 = (5<<13)|(1<<11)|1 = 0xA801
    cj_word = 0xA801
    rv_path = tmp_path / "mtvec.bin"
    rv_path.write_bytes(struct.pack("<II", jal_word, cj_word))
    rv_env = inspect_vector_table(rv_path, arch="rv32-mtvec", base_address=0x1000)
    rv_vecs = _facet(rv_env, "vectors")["data"]
    assert rv_vecs[0]["kind"] == "jal" and rv_vecs[0]["target"] == "0x1020"
    assert rv_vecs[1]["kind"] == "c.j" and rv_vecs[1]["target"] == "0x1014"


def test_image4_container_and_redaction(tmp_path: Path) -> None:
    secret_kb = b"SUPER_SECRET_KEYBAG_IV_AND_KEY_BYTES_999"
    im4p = _der_seq(_der_ia5("IM4P"), _der_ia5("krnl"), _der_ia5("KernelCache"), _der_oct(b"bvx2DATA"), _der_oct(secret_kb))
    bncn_prop = _der_private_4cc("BNCN", _der_seq(_der_ia5("BNCN"), _der_oct(b"\x11\x22\x33\x44")))
    im4m = _der_seq(_der_ia5("IM4M"), _der_tlv(b"\x02", b"\x00"), _der_tlv(b"\x31", bncn_prop), _der_oct(b"\xAA\xBB"))
    im4r = _der_seq(_der_ia5("IM4R"), _der_private_4cc("BNCN", _der_seq(_der_ia5("BNCN"), _der_oct(b"SECRET_NONCE"))))
    img4 = _der_seq(
        _der_ia5("IMG4"),
        im4p,
        _der_tlv(b"\xA0", im4m),
        _der_tlv(b"\xA1", im4r),
    )
    img_path = tmp_path / "kernel.img4"
    img_path.write_bytes(img4)
    env = inspect_image4(img_path)
    raw_dump = json.dumps(env)
    assert "SUPER_SECRET" not in raw_dump
    assert "SECRET_NONCE" not in raw_dump
    assert _facet(env, "payload")["data"]["has_keybag"] is True
    assert _facet(env, "payload")["data"]["decoded"] is False
    assert _facet(env, "restore_info")["data"]["values"] == "redacted"
    assert _facet(env, "restore_info")["data"]["properties_present"] == ["BNCN"]
    assert _facet(env, "manifest")["data"]["properties"][0]["key"] == "BNCN"

    # Malformed high-tag leading zero
    bad_img = tmp_path / "bad.im4p"
    bad_img.write_bytes(b"\x30\x04\xDF\x80\x20\x00")
    with pytest.raises(TargetFailure) as exc:
        inspect_image4(bad_img)
    assert exc.value.failure_kind == "malformed"


def test_firmware_image_autodetect_uefi_uf2_ihex_srec_and_cli(tmp_path: Path) -> None:
    # 1. UEFI _FVH + 1 FFS DXE driver
    fv = bytearray(128)
    fv[16:32] = uuid.UUID("8c8ce578-8a3d-4f1c-9935-896185c32dd3").bytes_le
    struct.pack_into("<Q4sIHHHBB", fv, 32, 128, b"_FVH", 0x00040000, 56, 0, 0, 0, 2)
    words = struct.unpack_from("<28H", fv, 0)
    chk = (-sum(words)) & 0xFFFF
    struct.pack_into("<H", fv, 50, chk)
    ffs_off = 56
    fv[ffs_off : ffs_off + 16] = uuid.uuid4().bytes_le
    fv[ffs_off + 18] = 0x07  # DRIVER
    fv[ffs_off + 20 : ffs_off + 23] = (32).to_bytes(3, "little")
    fv[ffs_off + 23] = 0xF8
    fv_path = tmp_path / "vol.fv"
    fv_path.write_bytes(bytes(fv))
    fv_env = inspect_firmware_image(fv_path)
    assert fv_env["artifact"]["detected_kind"] == "uefi-fv"
    assert _facet(fv_env, "uefi_fv_header")["data"]["checksum_valid"] is True
    assert _facet(fv_env, "ffs_files")["data"][0]["type"] == "DRIVER"

    # 2. UF2 block
    uf2 = bytearray(512)
    struct.pack_into("<8I", uf2, 0, 0x0A324655, 0x9E5D5157, 0x00002000, 0x10000000, 256, 0, 1, 0xE48BFF56)
    struct.pack_into("<I", uf2, 508, 0x0AB16F30)
    uf2_path = tmp_path / "blink.uf2"
    uf2_path.write_bytes(bytes(uf2))
    uf2_env = inspect_firmware_image(uf2_path)
    assert uf2_env["artifact"]["detected_kind"] == "microsoft-uf2"
    assert _facet(uf2_env, "uf2_summary")["data"]["family_ids"] == ["0xe48bff56"]

    # 3. Intel HEX
    ihex_path = tmp_path / "prog.hex"
    ihex_path.write_text(":020000040800F2\n:0400000001020304F2\n:00000001FF\n", encoding="utf-8")
    ihex_env = inspect_firmware_image(ihex_path)
    assert ihex_env["artifact"]["detected_kind"] == "intel-hex"
    ihex_sum = _facet(ihex_env, "ihex_summary")["data"]
    assert ihex_sum["checksum_errors"] == 0 and ihex_sum["min_address"] == "0x08000000"

    # 4. Motorola S-Record
    # S0 header + S1 data + S9 start
    def _srec(rtype: int, addr_len: int, addr: int, data: bytes) -> str:
        addr_b = addr.to_bytes(addr_len, "big")
        cnt = len(addr_b) + len(data) + 1
        body = bytes([cnt]) + addr_b + data
        ck = (~sum(body)) & 0xFF
        return f"S{rtype}" + (body + bytes([ck])).hex().upper()

    srec_path = tmp_path / "prog.srec"
    srec_path.write_text(
        "\n".join([_srec(0, 2, 0, b"HDR"), _srec(1, 2, 0x1000, b"\xAA\xBB\xCC\xDD"), _srec(9, 2, 0x1000, b"")]),
        encoding="utf-8",
    )
    srec_env = inspect_firmware_image(srec_path)
    assert srec_env["artifact"]["detected_kind"] == "motorola-srec"
    assert _facet(srec_env, "srec_summary")["data"]["checksum_errors"] == 0

    # CLI check
    runner = CliRunner()
    res = runner.invoke(cli, ["image", str(uf2_path)])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["artifact"]["detected_kind"] == "microsoft-uf2"
