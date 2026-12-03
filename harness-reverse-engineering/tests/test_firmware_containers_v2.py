"""Wave 1 tests: ISO 9660 / Joliet, Linux UBI, UEFI NVRAM (EDK2/AMI NVAR), and Android super."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import sys
import uuid
import zlib

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
if str(HARNESS_ROOT / "_tools") not in sys.path:
    sys.path.insert(0, str(HARNESS_ROOT / "_tools"))

from re_core._fw_boot import inspect_boot_flash_bytes  # noqa: E402
from re_core._fw_containers import inspect_uefi_nvram_bytes  # noqa: E402
from re_core._fw_ubi import inspect_ubi_bytes  # noqa: E402
from re_core.io_guard import BudgetExceededError, Budgets, TargetFailure  # noqa: E402
from re_core.package_audit import inspect_package  # noqa: E402
from re_core.triage import triage_target  # noqa: E402

_FW_CLI_SPEC = importlib.util.spec_from_file_location(
    "firmware_forensics_cli_w1",
    HARNESS_ROOT / ".agents" / "skills" / "rea-reverse-engineering" / "scripts" / "firmware_forensics.py",
)
assert _FW_CLI_SPEC is not None and _FW_CLI_SPEC.loader is not None
_FW_CLI_MOD = importlib.util.module_from_spec(_FW_CLI_SPEC)
_FW_CLI_SPEC.loader.exec_module(_FW_CLI_MOD)
fw_cli = _FW_CLI_MOD.cli


def _both32(v: int) -> bytes:
    return struct.pack("<II", v, 0)[:-4] + struct.pack(">I", v)


def _both16(v: int) -> bytes:
    return struct.pack("<H", v) + struct.pack(">H", v)


def _iso_dir_rec(ident: bytes, lba: int, length: int, flags: int, *, unit_sz: int = 0, gap: int = 0) -> bytes:
    rec_len = 33 + len(ident)
    if rec_len & 1:
        rec_len += 1
    buf = bytearray(rec_len)
    buf[0] = rec_len
    buf[2:10] = struct.pack("<I", lba) + struct.pack(">I", lba)
    buf[10:18] = struct.pack("<I", length) + struct.pack(">I", length)
    buf[25] = flags
    buf[26] = unit_sz
    buf[27] = gap
    buf[28:32] = _both16(1)
    buf[32] = len(ident)
    buf[33 : 33 + len(ident)] = ident
    return bytes(buf)


def _build_iso9660(*, with_joliet: bool = False, cycle: bool = False) -> bytes:
    total_sectors = 24
    img = bytearray(total_sectors * 2048)

    # Sector 19: primary root dir; Sector 20: file payload; Sector 21: Joliet root dir
    file_bytes = b"HELLO ISO WORLD!"
    img[20 * 2048 : 20 * 2048 + len(file_bytes)] = file_bytes

    p_root = bytearray()
    p_root += _iso_dir_rec(b"\x00", 19, 2048, 0x02)
    p_root += _iso_dir_rec(b"\x01", 19, 2048, 0x02)
    p_root += _iso_dir_rec(b"README.TXT;1", 20, len(file_bytes), 0x00)
    if cycle:
        p_root += _iso_dir_rec(b"LOOPDIR", 19, 2048, 0x02)
    img[19 * 2048 : 19 * 2048 + len(p_root)] = p_root

    # Sector 16: PVD
    pvd = bytearray(2048)
    pvd[0] = 1
    pvd[1:6] = b"CD001"
    pvd[6] = 1
    pvd[40:72] = b"DEMO_DISC".ljust(32, b" ")
    pvd[80:88] = struct.pack("<I", total_sectors) + struct.pack(">I", total_sectors)
    pvd[120:124] = _both16(1)
    pvd[124:128] = _both16(1)
    pvd[128:132] = _both16(2048)
    pvd[156:190] = _iso_dir_rec(b"\x00", 19, 2048, 0x02)
    img[16 * 2048 : 17 * 2048] = pvd

    next_desc = 17
    if with_joliet:
        j_root = bytearray()
        j_root += _iso_dir_rec(b"\x00", 21, 2048, 0x02)
        j_root += _iso_dir_rec(b"\x01", 21, 2048, 0x02)
        j_root += _iso_dir_rec("ReadmeLong.txt;1".encode("utf-16-be"), 20, len(file_bytes), 0x00)
        img[21 * 2048 : 21 * 2048 + len(j_root)] = j_root

        svd = bytearray(2048)
        svd[0] = 2
        svd[1:6] = b"CD001"
        svd[6] = 1
        svd[40:72] = "DEMO_JOLIET".encode("utf-16-be").ljust(32, b"\x00")
        svd[80:88] = struct.pack("<I", total_sectors) + struct.pack(">I", total_sectors)
        svd[88:91] = b"%/E"
        svd[120:124] = _both16(1)
        svd[124:128] = _both16(1)
        svd[128:132] = _both16(2048)
        svd[156:190] = _iso_dir_rec(b"\x00", 21, 2048, 0x02)
        img[next_desc * 2048 : (next_desc + 1) * 2048] = svd
        next_desc += 1

    term = bytearray(2048)
    term[0] = 255
    term[1:6] = b"CD001"
    term[6] = 1
    img[next_desc * 2048 : (next_desc + 1) * 2048] = term
    return bytes(img)


def test_iso9660_primary_joliet_cycle_and_budgets(tmp_path: Path) -> None:
    iso1 = tmp_path / "primary.iso"
    iso1.write_bytes(_build_iso9660(with_joliet=False))
    env = inspect_package(iso1)
    assert env["artifact"]["detected_kind"] == "iso9660"
    d = env["facets"]["iso9660"]["data"]
    assert d["volume_id"] == "DEMO_DISC" and d["name_source"] == "primary"
    assert d["members"][0]["path"] == "README.TXT" and d["members"][0]["sha256"] == hashlib.sha256(b"HELLO ISO WORLD!").hexdigest()
    assert env["facets"]["iso9660"]["coverage"]["status"] == "complete"

    # Joliet marks coverage unknown because primary tree was not independently walked
    iso2 = tmp_path / "joliet.iso"
    iso2.write_bytes(_build_iso9660(with_joliet=True))
    env_j = inspect_package(iso2)
    assert env_j["facets"]["iso9660"]["data"]["name_source"] == "joliet"
    assert env_j["facets"]["iso9660"]["data"]["members"][0]["path"] == "ReadmeLong.txt"
    assert env_j["facets"]["iso9660"]["coverage"]["status"] == "unknown"

    # Strict budget refusal omits required_value (streaming directory walk)
    with pytest.raises(BudgetExceededError) as bexc:
        inspect_package(iso1, budgets=Budgets(max_members=0), strict_budgets=True)
    assert bexc.value.required_value is None

    # Cycle detection
    iso_cyc = tmp_path / "cycle.iso"
    iso_cyc.write_bytes(_build_iso9660(cycle=True))
    with pytest.raises(TargetFailure) as cexc:
        inspect_package(iso_cyc)
    assert cexc.value.failure_kind == "malformed"

    # Triage auto-routing
    tri = triage_target(iso1)
    assert tri["facets"]["routed_inspector"]["data"] == "package_audit"


def _ubi_crc(buf: bytes) -> int:
    return (~zlib.crc32(buf)) & 0xFFFFFFFF


def _ubi_ec(ec: int, vid_off: int = 512, data_off: int = 1024, img_seq: int = 42) -> bytes:
    hdr = bytearray(64)
    hdr[0:4] = b"UBI#"
    hdr[4] = 1
    struct.pack_into(">QIII", hdr, 8, ec, vid_off, data_off, img_seq)
    struct.pack_into(">I", hdr, 60, _ubi_crc(bytes(hdr[:60])))
    return bytes(hdr)


def _ubi_vid(vol_id: int, lnum: int, sqnum: int, payload: bytes, *, vol_type: int = 2) -> bytes:
    hdr = bytearray(64)
    hdr[0:4] = b"UBI!"
    hdr[4] = 1
    hdr[5] = vol_type
    struct.pack_into(">II", hdr, 8, vol_id, lnum)
    struct.pack_into(">IIII", hdr, 20, len(payload), 1 if vol_type == 2 else 0, 0, _ubi_crc(payload))
    struct.pack_into(">Q", hdr, 40, sqnum)
    struct.pack_into(">I", hdr, 60, _ubi_crc(bytes(hdr[:60])))
    return bytes(hdr)


def _ubi_vtbl_rec(name: str, reserved_pebs: int, vol_type: int = 2) -> bytes:
    rec = bytearray(172)
    nb = name.encode("utf-8")
    struct.pack_into(">III", rec, 0, reserved_pebs, 1, 0)
    rec[12] = vol_type
    struct.pack_into(">H", rec, 14, len(nb))
    rec[16 : 16 + len(nb)] = nb
    struct.pack_into(">I", rec, 168, _ubi_crc(bytes(rec[:168])))
    return bytes(rec)


def test_ubi_image_reassembly_stale_and_cli(tmp_path: Path) -> None:
    peb_sz = 2048
    vid_off = 512
    data_off = 1024
    leb_sz = peb_sz - data_off

    def make_peb(ec: int, vid: bytes, payload: bytes) -> bytes:
        p = bytearray(b"\xff" * peb_sz)
        p[0:64] = _ubi_ec(ec, vid_off, data_off)
        p[vid_off : vid_off + 64] = vid
        p[data_off : data_off + len(payload)] = payload
        return bytes(p)

    vtbl_leb = bytearray(leb_sz)
    vtbl_leb[0:172] = _ubi_vtbl_rec("rootfs", 2, vol_type=2)
    for i in range(1, leb_sz // 172):
        off = i * 172
        vtbl_leb[off : off + 168] = b"\x00" * 168
        struct.pack_into(">I", vtbl_leb, off + 168, _ubi_crc(bytes(vtbl_leb[off : off + 168])))

    peb0 = make_peb(1, _ubi_vid(0x7FFFEFFF, 0, 1, bytes(vtbl_leb), vol_type=1), bytes(vtbl_leb))
    peb1_stale = make_peb(2, _ubi_vid(0, 0, 2, b"OLD_PAYLOAD", vol_type=2), b"OLD_PAYLOAD")
    peb2_new = make_peb(3, _ubi_vid(0, 0, 5, b"NEW_PAYLOAD", vol_type=2), b"NEW_PAYLOAD")
    ubi_blob = peb0 + peb1_stale + peb2_new

    kind, _sum, facets, _sigs = inspect_ubi_bytes(ubi_blob)
    assert kind == "ubi-image"
    by_name = {f["name"]: f for f in facets}
    assert by_name["ubi_image"]["data"]["peb_size"] == peb_sz
    assert by_name["ubi_image"]["data"]["stale_lebs"] == 1
    vols = by_name["ubi_volumes"]["data"]
    assert vols[0]["name"] == "rootfs" and vols[0]["sha256"] == hashlib.sha256(b"NEW_PAYLOAD").hexdigest()

    ubi_p = tmp_path / "nand.ubi"
    ubi_p.write_bytes(ubi_blob)
    assert triage_target(ubi_p)["artifact"]["detected_kind"] == "ubi-image"
    res = CliRunner().invoke(fw_cli, ["ubi", str(ubi_p)])
    assert res.exit_code == 0 and json.loads(res.output)["artifact"]["detected_kind"] == "ubi-image"


def test_uefi_nvram_edk2_and_ami_nvar_and_cli(tmp_path: Path) -> None:
    store_guid = uuid.UUID("ddcf3616-3275-4164-98b6-fe85707ffe7d").bytes_le
    vendor_guid = uuid.UUID("11111111-2222-3333-4444-555555555555").bytes_le
    vname = "BootOrder\x00".encode("utf-16-le")
    vdata = b"\x01\x00\x02\x00"
    var_hdr = struct.pack("<HBBI", 0x55AA, 0x3F, 0, 0x7) + struct.pack("<II", len(vname), len(vdata)) + vendor_guid
    var_rec = var_hdr + vname + vdata
    pad = (-len(var_rec)) % 4
    store_sz = 28 + len(var_rec) + pad + 4
    edk2_hdr = store_guid + struct.pack("<IBBHI", store_sz, 0x5A, 0xFE, 0, 0)
    edk2_img = edk2_hdr + var_rec + b"\x00" * pad + b"\xff" * 4

    # Append AMI NVAR entry ("Setup\x00" + data)
    nvar_body = b"\x00" + b"Setup\x00" + b"\xde\xad\xbe\xef"
    nvar_hdr = b"NVAR" + struct.pack("<H", 10 + len(nvar_body)) + b"\xff\xff\xff" + bytes([0x80 | 0x02])
    blob = edk2_img + nvar_hdr + nvar_body

    kind, _sum, facets, _sigs = inspect_uefi_nvram_bytes(blob)
    assert kind == "uefi-nvram"
    by_name = {f["name"]: f for f in facets}
    assert by_name["edk2_nvram_stores"]["data"][0]["variables"][0]["name"] == "BootOrder"
    assert by_name["edk2_nvram_stores"]["data"][0]["variables"][0]["state"] == "added"
    assert by_name["ami_nvar_entries"]["data"][0]["name"] == "Setup"

    nv_p = tmp_path / "nvram.bin"
    nv_p.write_bytes(blob)
    assert triage_target(nv_p)["artifact"]["detected_kind"] == "uefi-nvram"
    res = CliRunner().invoke(fw_cli, ["nvram", str(nv_p)])
    assert res.exit_code == 0 and json.loads(res.output)["artifact"]["detected_kind"] == "uefi-nvram"


def test_android_super_dynamic_partition_metadata(tmp_path: Path) -> None:
    # Build geometry at offset 4096 and metadata at offset 12288
    img = bytearray(16384)
    geom = bytearray(52)
    struct.pack_into("<II", geom, 0, 0x616C4467, 52)
    struct.pack_into("<III", geom, 40, 4096, 1, 4096)
    geom[8:40] = hashlib.sha256(geom).digest()
    img[4096 : 4096 + 52] = geom

    # Tables: 1 partition (52B), 1 linear extent (24B), 1 group (48B), 1 block_device (64B)
    part = bytearray(52)
    part[0:6] = b"system"
    struct.pack_into("<IIII", part, 36, 1, 0, 1, 0)
    ext = struct.pack("<QIQI", 16, 0, 2048, 0)
    grp = bytearray(48)
    grp[0:7] = b"default"
    struct.pack_into("<IQ", grp, 36, 0, 65536)
    dev = bytearray(64)
    struct.pack_into("<QQQ", dev, 0, 2048, 0, 16 * 1024 * 1024)
    dev[24:29] = b"super"

    tables = bytes(part) + ext + bytes(grp) + bytes(dev)
    hdr = bytearray(128)
    struct.pack_into("<IHHI", hdr, 0, 0x414C5030, 10, 0, 128)
    struct.pack_into("<I", hdr, 44, len(tables))
    hdr[48:80] = hashlib.sha256(tables).digest()
    struct.pack_into("<III", hdr, 80, 0, 1, 52)
    struct.pack_into("<III", hdr, 92, 52, 1, 24)
    struct.pack_into("<III", hdr, 104, 76, 1, 48)
    struct.pack_into("<III", hdr, 116, 124, 1, 64)
    hdr[12:44] = hashlib.sha256(hdr).digest()

    img[12288 : 12288 + 128] = hdr
    img[12288 + 128 : 12288 + 128 + len(tables)] = tables

    kind, _sum, facets, _sigs = inspect_boot_flash_bytes(bytes(img))
    assert kind == "android-super-image"
    by_name = {f["name"]: f for f in facets}
    assert by_name["android_super_partitions"]["data"][0]["name"] == "system"
    assert by_name["android_super_partitions"]["data"][0]["total_bytes"] == 8192

    sup_p = tmp_path / "super.img"
    sup_p.write_bytes(bytes(img))
    assert triage_target(sup_p)["artifact"]["detected_kind"] == "android-super-image"
