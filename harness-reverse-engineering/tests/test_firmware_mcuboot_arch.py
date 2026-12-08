"""Synthetic tests for MCUboot image reader and firmware arch/load-base candidate detector."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import random
import struct
import sys
import time

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
if str(HARNESS_ROOT / "_tools") not in sys.path:
    sys.path.insert(0, str(HARNESS_ROOT / "_tools"))

from re_core._fw_arch import scan_firmware_arch_bytes  # noqa: E402
from re_core._fw_boot import inspect_boot_flash_bytes  # noqa: E402
from re_core._fw_mcuboot import (  # noqa: E402
    MCUBOOT_LEGACY_V1_MAGIC,
    MCUBOOT_MAGIC,
    MCUBOOT_PROTECTED_TLV_MAGIC,
    MCUBOOT_TLV_MAGIC,
    inspect_mcuboot_bytes,
)
from re_core.firmware_forensics import inspect_firmware_arch_candidates  # noqa: E402
from re_core.io_guard import TargetFailure  # noqa: E402
from re_core.triage import triage_target  # noqa: E402

_FW_CLI_SPEC = importlib.util.spec_from_file_location(
    "firmware_forensics_cli_mcuboot_arch",
    HARNESS_ROOT / ".agents" / "skills" / "rea-reverse-engineering" / "scripts" / "firmware_forensics.py",
)
assert _FW_CLI_SPEC is not None and _FW_CLI_SPEC.loader is not None
_FW_CLI_MOD = importlib.util.module_from_spec(_FW_CLI_SPEC)
_FW_CLI_SPEC.loader.exec_module(_FW_CLI_MOD)
fw_cli = _FW_CLI_MOD.cli


def _tlv_entry(t_type: int, value: bytes) -> bytes:
    return struct.pack("<HH", t_type, len(value)) + value


def _tlv_block(magic: int, entries: bytes) -> bytes:
    total = 4 + len(entries)
    return struct.pack("<HH", magic, total) + entries


def _mcuboot(
    payload: bytes,
    *,
    flags: int = 0,
    hdr_size: int = 32,
    load_addr: int = 0x08020000,
    prot_entries: bytes | None = None,
    unprot_entries: bytes | None = None,
    trailing: bytes = b"",
    magic: int = MCUBOOT_MAGIC,
    sec_cnt: int = 7,
) -> bytes:
    if prot_entries is None:
        prot_entries = _tlv_entry(0x50, struct.pack("<I", sec_cnt))
    prot_block = _tlv_block(MCUBOOT_PROTECTED_TLV_MAGIC, prot_entries) if prot_entries else b""

    hdr = bytearray(hdr_size)
    struct.pack_into("<IIHHIIBBHI", hdr, 0, magic, load_addr, hdr_size, len(prot_block), len(payload), flags, 2, 1, 0, 42)
    signed_prefix = bytes(hdr) + payload + prot_block

    if unprot_entries is None:
        digest = hashlib.sha256(signed_prefix).digest()
        keyhash = hashlib.sha256(b"test-signing-key").digest()
        sig = b"\xAB" * 64
        unprot_entries = (
            _tlv_entry(0x10, digest)
            + _tlv_entry(0x01, keyhash)
            + _tlv_entry(0x24, sig)
            + _tlv_entry(0x25, b"\x01")
        )
    unprot_block = _tlv_block(MCUBOOT_TLV_MAGIC, unprot_entries) if unprot_entries else b""
    return signed_prefix + unprot_block + trailing


def test_mcuboot_valid_tampered_encrypted_and_trailing(tmp_path: Path) -> None:
    payload = b"FIRMWARE_PAYLOAD_V2" * 8
    raw = _mcuboot(payload, trailing=b"\xFF" * 16)
    kind, summary, facets, _sigs = inspect_mcuboot_bytes(raw)
    assert kind == "mcuboot-image"
    assert "2.1.0+42" in summary
    fmap = {f["name"]: f for f in facets}
    assert fmap["mcuboot_header"]["state"] == "available"
    assert fmap["mcuboot_header"]["coverage"]["status"] == "complete"
    assert fmap["mcuboot_header"]["data"]["security_counter"] == 7
    assert fmap["mcuboot_header"]["data"]["trailing_bytes"] == 16
    assert fmap["mcuboot_header"]["data"]["trailing_erased_only"] is True
    assert fmap["mcuboot_digests"]["data"][0]["status"] == "valid"
    sigs_list = fmap["mcuboot_signatures"]["data"]
    assert len(sigs_list) == 1  # sig-pure (0x25) is not listed as a signature
    assert sigs_list[0]["algorithm"] == "ed25519"
    assert sigs_list[0]["keyhash"] == hashlib.sha256(b"test-signing-key").hexdigest()
    assert sigs_list[0]["status"] == "unverified"

    # Tampered payload flips digest to invalid and drops header coverage to unknown
    tampered = bytearray(raw)
    tampered[40] ^= 0xFF
    _, _, t_facets, _ = inspect_boot_flash_bytes(bytes(tampered))
    tmap = {f["name"]: f for f in t_facets}
    assert tmap["mcuboot_digests"]["data"][0]["status"] == "invalid"
    assert tmap["mcuboot_header"]["coverage"]["status"] == "unknown"

    # Encrypted image marks digests encrypted-unverified with computed=None
    enc_raw = _mcuboot(payload, flags=0x00000004)
    _, _, e_facets, _ = inspect_mcuboot_bytes(enc_raw)
    emap = {f["name"]: f for f in e_facets}
    assert emap["mcuboot_header"]["data"]["encrypted"] is True
    assert emap["mcuboot_header"]["coverage"]["status"] == "unknown"
    assert emap["mcuboot_digests"]["data"][0]["status"] == "encrypted-unverified"
    assert emap["mcuboot_digests"]["data"][0]["computed"] is None

    # Non-erased trailing bytes force coverage status unknown
    swap_raw = _mcuboot(payload, trailing=b"\x00" * 16)
    _, _, s_facets, _ = inspect_mcuboot_bytes(swap_raw)
    smap = {f["name"]: f for f in s_facets}
    assert smap["mcuboot_header"]["data"]["trailing_erased_only"] is False
    assert smap["mcuboot_header"]["coverage"]["status"] == "unknown"

    # Triage routing + CLI boot command
    fw_path = tmp_path / "app.mcuboot.bin"
    fw_path.write_bytes(raw)
    triage_env = triage_target(fw_path)
    assert triage_env["facets"]["routed_inspector"]["data"] == "firmware_carve.boot"
    assert triage_env["artifact"]["detected_kind"] == "mcuboot-image"

    res = CliRunner().invoke(fw_cli, ["boot", str(fw_path)])
    assert res.exit_code == 0, res.output
    cli_env = json.loads(res.output)
    assert cli_env["artifact"]["detected_kind"] == "mcuboot-image"


def test_mcuboot_errors_legacy_truncated_and_malformed() -> None:
    legacy = _mcuboot(b"ABCD" * 8, magic=MCUBOOT_LEGACY_V1_MAGIC)
    with pytest.raises(TargetFailure) as exc_legacy:
        inspect_mcuboot_bytes(legacy)
    assert exc_legacy.value.failure_kind == "unsupported"

    with pytest.raises(TargetFailure) as exc_trunc:
        inspect_mcuboot_bytes(b"\x3d\xb8\xf3\x96" + b"\x00" * 16)
    assert exc_trunc.value.failure_kind == "truncated"

    # TLV entry declaring length past TLV area -> malformed
    raw = bytearray(_mcuboot(b"ABCD" * 8, prot_entries=b""))
    unprot_off = 32 + 32
    struct.pack_into("<HH", raw, unprot_off + 6, 0x10, 999)
    with pytest.raises(TargetFailure) as exc_mal:
        inspect_mcuboot_bytes(bytes(raw))
    assert exc_mal.value.failure_kind == "malformed"


def _minimal_arm_elf32_le() -> bytes:
    ehdr = bytearray(52)
    ehdr[0:4] = b"\x7fELF"
    ehdr[4] = 1  # ELFCLASS32
    ehdr[5] = 1  # ELFDATA2LSB
    ehdr[6] = 1  # EV_CURRENT
    struct.pack_into("<HH", ehdr, 16, 2, 40)  # ET_EXEC, EM_ARM (40)
    struct.pack_into("<I", ehdr, 20, 1)
    return bytes(ehdr)


def test_arch_candidates_detectors_and_cli(tmp_path: Path) -> None:
    # 1. Cortex-M vector table at offset 0 -> base 0x08000000
    cm_blob = bytearray(2048)
    struct.pack_into("<II", cm_blob, 0, 0x20001000, 0x08000101)
    struct.pack_into("<I", cm_blob, 2 * 4, 0x08000121)  # NMI
    struct.pack_into("<I", cm_blob, 3 * 4, 0x08000141)  # HardFault
    struct.pack_into("<I", cm_blob, 11 * 4, 0x08000161)  # SVCall
    _, _, cm_facets, _ = scan_firmware_arch_bytes(bytes(cm_blob))
    cm_cands = {f["name"]: f for f in cm_facets}["arch_candidates"]["data"]
    vt_hit = next(c for c in cm_cands if c["detector"] == "cortex-m-vector-table")
    assert vt_hit["cpu_family"] == "arm"
    assert vt_hit["isa_mode"] == "thumb"
    assert vt_hit["load_base_candidates"][0]["base_address"] == "0x08000000"
    assert vt_hit["suggested_vectors_invocation"]["base_address"] == "0x08000000"

    # 2. Embedded ARM ELF header inside blob -> observed arm
    elf_blob = (b"\x00" * 128) + _minimal_arm_elf32_le() + (b"\x00" * 128)
    _, _, elf_facets, _ = scan_firmware_arch_bytes(elf_blob)
    elf_cands = {f["name"]: f for f in elf_facets}["arch_candidates"]["data"]
    assert elf_cands[0]["detector"] == "embedded-elf-census"
    assert elf_cands[0]["cpu_family"] == "arm"
    assert elf_cands[0]["confidence"] == "observed"

    # 3. ESP32-C3 header at offset 0 (chip_id = 5) -> riscv derived
    esp_blob = bytearray(64)
    esp_blob[0] = 0xE9
    esp_blob[1] = 1
    esp_blob[2] = 2
    esp_blob[3] = 0x20
    struct.pack_into("<I", esp_blob, 4, 0x40380000)
    struct.pack_into("<H", esp_blob, 12, 5)
    esp_blob[23] = 0
    struct.pack_into("<II", esp_blob, 24, 0x3FC80000, 16)
    _, _, esp_facets, _ = scan_firmware_arch_bytes(bytes(esp_blob))
    esp_cands = {f["name"]: f for f in esp_facets}["arch_candidates"]["data"]
    assert esp_cands[0]["detector"] == "esp-image-header"
    assert esp_cands[0]["cpu_family"] == "riscv"
    assert esp_cands[0]["confidence"] == "derived"

    # 4. Arm64 instruction census seeded in noise -> arm64-le wins cleanly and stays fast
    rng = random.Random(0)
    noisy = bytearray(rng.randbytes(65536))
    for off in range(0, len(noisy) - 12, 256):
        struct.pack_into("<III", noisy, off, 0xA9BF7BFD, 0xD503233F, 0xD65F03C0)
    t0 = time.perf_counter()
    _, _, a64_facets, _ = scan_firmware_arch_bytes(bytes(noisy))
    elapsed = time.perf_counter() - t0
    assert elapsed < 2.0
    a64_map = {f["name"]: f for f in a64_facets}
    assert a64_map["instruction_census"]["data"]["leader_profile_id"] == "arm64-le"
    assert any(c["detector"] == "instruction-signature-census" and c["cpu_family"] == "arm64" for c in a64_map["arch_candidates"]["data"])

    # 5. Pure random noise -> no census leader and unknown coverage (never absent)
    pure_noise = random.Random(1234).randbytes(65536)
    _, _, noise_facets, _ = scan_firmware_arch_bytes(pure_noise)
    nmap = {f["name"]: f for f in noise_facets}
    assert nmap["instruction_census"]["data"]["leader_profile_id"] is None
    assert nmap["arch_candidates"]["data"] == []
    assert nmap["arch_candidates"]["state"] == "unknown"
    assert nmap["arch_candidates"]["coverage"]["status"] == "unknown"

    # 6. Invalid scan budget raises selection TargetFailure
    with pytest.raises(TargetFailure) as exc_sel:
        scan_firmware_arch_bytes(cm_blob, max_scan_bytes=10)
    assert exc_sel.value.failure_kind == "selection"

    # 7. CLI arch-candidates invocation
    blob_p = tmp_path / "cortex_m.bin"
    blob_p.write_bytes(bytes(cm_blob))
    env = inspect_firmware_arch_candidates(blob_p)
    assert env["artifact"]["detected_kind"] == "firmware-arch-candidates"
    res = CliRunner().invoke(fw_cli, ["arch-candidates", str(blob_p)])
    assert res.exit_code == 0, res.output
    cli_env = json.loads(res.output)
    assert cli_env["facets"]["arch_candidates"]["data"][0]["load_base_candidates"][0]["base_address"] == "0x08000000"
