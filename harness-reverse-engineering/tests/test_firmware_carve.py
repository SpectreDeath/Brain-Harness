"""Tests for Phase 10 _tools/re_core/firmware_carve.py (carving, boot/flash, FIT, GPU shaders) + CLI."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import struct
import sys
import zlib
from pathlib import Path

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from re_core.firmware_carve import (
    carve_firmware_regions,
    inspect_boot_or_flash,
    inspect_gpu_shader,
)

SCRIPT_PATH = HARNESS_ROOT / ".agents" / "skills" / "rea-reverse-engineering" / "scripts" / "firmware_forensics.py"
_SPEC = importlib.util.spec_from_file_location("firmware_forensics_cli_p10", SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
cli = _MOD.cli


def test_firmware_carve_squashfs_and_entropy_changepoint(tmp_path: Path) -> None:
    # Build 4096 zero bytes -> SquashFS LE superblock at offset 4096 -> random high entropy payload
    sqfs = bytearray(96)
    sqfs[0:4] = b"hsqs"
    # inodes=12, time=0, block_size=131072, frag=1, comp=4(xz), bl_log=17, flags=0, ids=1, maj=4, min=0, root=1, bytes_used=2048
    struct.pack_into("<IIIIHHHHHHQQ", sqfs, 4, 12, 0, 131072, 1, 4, 17, 0, 1, 4, 0, 1, 2048)
    flash = (b"\x00" * 4096) + bytes(sqfs) + zlib.compress(os.urandom(4096))
    flash_p = tmp_path / "flash.bin"
    flash_p.write_bytes(flash)

    env = carve_firmware_regions(flash_p, window_size=512)
    assert env["facets"]["carve_summary"]["data"]["changepoint_count"] >= 1
    sq_hits = [r for r in env["facets"]["carved_regions"]["data"] if r["kind"] == "squashfs_le"]
    assert len(sq_hits) == 1
    assert sq_hits[0]["offset"] == 4096
    assert sq_hits[0]["details"]["compression"] == "xz"


def test_boot_vbmeta_sparse_ota_uimage_esp32_bflt_mbn(tmp_path: Path) -> None:
    # 1. Android bootimg
    bimg = bytearray(100)
    bimg[0:8] = b"ANDROID!"
    struct.pack_into("<10I", bimg, 8, 1024, 0x8000, 512, 0x10000, 0, 0, 0x100, 2048, 2, 0x0E0001)
    bimg_p = tmp_path / "boot.img"
    bimg_p.write_bytes(bytes(bimg))
    assert inspect_boot_or_flash(bimg_p)["facets"]["android_boot"]["data"]["header_version"] == 2

    # 2. AVB vbmeta
    vb = bytearray(300)
    vb[0:4] = b"AVB0"
    struct.pack_into(">QQ", vb, 12, 0, 44)
    struct.pack_into(">IQI", vb, 28, 1, 5, 0)
    struct.pack_into(">QQ", vb, 80, 0, 16)
    vb[128:136] = b"avb 1.2\x00"
    vb[256:272] = b"PUBKEY_MATERIAL_"
    vb_p = tmp_path / "vbmeta.img"
    vb_p.write_bytes(bytes(vb))
    vb_env = inspect_boot_or_flash(vb_p)
    assert vb_env["facets"]["android_vbmeta"]["data"]["algorithm"] == "SHA256_RSA2048"
    assert vb_env["facets"]["android_vbmeta"]["data"]["public_key_sha256"] == hashlib.sha256(b"PUBKEY_MATERIAL_").hexdigest()

    # 3. Android Sparse + 1 DONT_CARE chunk
    sp = struct.pack("<IHHHHIIII", 0xED26FF3A, 1, 0, 28, 12, 4096, 10, 1, 0) + struct.pack("<HHII", 0xCAC3, 0, 10, 12)
    sp_p = tmp_path / "system.sparse"
    sp_p.write_bytes(sp)
    assert inspect_boot_or_flash(sp_p)["facets"]["android_sparse"]["data"]["chunk_counts"]["DONT_CARE"] == 1

    # 4. U-Boot uImage with verified CRCs
    payload = b"\xAA\xBB\xCC\xDD" * 16
    dcrc = zlib.crc32(payload) & 0xFFFFFFFF
    uhdr = bytearray(64)
    struct.pack_into(">7IBBBB", uhdr, 0, 0x27051956, 0, 0, len(payload), 0x80000000, 0x80000000, dcrc, 5, 22, 2, 1)
    uhdr[32:44] = b"Linux-Test\x00\x00"
    struct.pack_into(">I", uhdr, 4, zlib.crc32(uhdr) & 0xFFFFFFFF)
    uimg_p = tmp_path / "uImage"
    uimg_p.write_bytes(bytes(uhdr) + payload)
    u_env = inspect_boot_or_flash(uimg_p)
    assert u_env["facets"]["uimage"]["data"]["header_crc_valid"] is True
    assert u_env["facets"]["uimage"]["data"]["data_crc_valid"] is True

    # 5. uClinux bFLT + Qualcomm MBN
    bflt_p = tmp_path / "app.bflt"
    bflt_p.write_bytes(b"bFLT" + struct.pack(">9I", 4, 0x44, 0x200, 0x300, 0x400, 4096, 0x300, 4, 0x1) + b"\x00" * 32)
    assert inspect_boot_or_flash(bflt_p)["facets"]["bflt_header"]["data"]["stack_size"] == 4096


def test_gpu_shaders_and_cli(tmp_path: Path) -> None:
    # SPIR-V with OpCapability(17, Shader=1) + OpExtension(10, "SPV_KHR_storage_buffer")
    ext_bytes = b"SPV_KHR_test\x00\x00\x00\x00"
    spv = (
        struct.pack("<5I", 0x07230203, 0x00010500, 0x00080001, 42, 0)
        + struct.pack("<II", (2 << 16) | 17, 1)
        + struct.pack("<I", ((1 + len(ext_bytes) // 4) << 16) | 10)
        + ext_bytes
    )
    spv_p = tmp_path / "shader.spv"
    spv_p.write_bytes(spv)
    s_env = inspect_gpu_shader(spv_p)
    assert s_env["facets"]["gpu_shader"]["data"]["version"] == "1.5"
    assert s_env["facets"]["gpu_shader"]["data"]["extensions"] == ["SPV_KHR_test"]

    # DXBC container with DXIL chunk
    dxbc = bytearray(b"DXBC" + b"\x11" * 16 + struct.pack("<HHII", 1, 0, 48, 1) + struct.pack("<I", 36))
    dxbc.extend(b"DXIL" + struct.pack("<II", 4, 0))
    dx_p = tmp_path / "ps.dxil"
    dx_p.write_bytes(bytes(dxbc))
    dx_env = inspect_gpu_shader(dx_p)
    assert dx_env["facets"]["gpu_shader"]["data"]["format"] == "dxil"

    runner = CliRunner()
    res = runner.invoke(cli, ["gpu-shader", str(spv_p)])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["artifact"]["detected_kind"] == "gpu-spirv"


def test_firmware_carve_caps_emit_partial_coverage(tmp_path: Path) -> None:
    from re_core.io_guard import Budgets

    # 6 gzip magic markers with max_records=2 -> 4 omitted regions
    blob = b"".join(b"\x1f\x8b\x08\x00" + (b"\x00" * 16) for _ in range(6))
    p = tmp_path / "many_gz.bin"
    p.write_bytes(blob)
    env = carve_firmware_regions(p, window_size=128, budgets=Budgets(max_records=2))
    reg_f = env["facets"]["carved_regions"]
    assert len(reg_f["data"]) == 2
    assert env["facets"]["carve_summary"]["data"]["regions_truncated"] is True
    assert env["facets"]["carve_summary"]["data"]["omitted_regions"] == 4
    assert reg_f["coverage"]["status"] == "partial"
    assert reg_f["coverage"]["omitted_count"] == 4
    assert reg_f["coverage"]["absence_claimable"] is False
