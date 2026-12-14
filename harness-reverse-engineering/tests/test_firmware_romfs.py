"""Tests for pure-stdlib Linux -rom1fs- parser, triage auto-routing & CLI command."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import struct
import sys

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_DIR = HARNESS_ROOT / ".agents" / "skills" / "rea-reverse-engineering" / "scripts"
for p in (TOOLS_DIR, CLI_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import firmware_forensics as fw_cli  # noqa: E402
from re_core._fw_romfs import ROMFS_MAGIC, inspect_romfs_bytes, romfs_word_sum  # noqa: E402
from re_core.firmware_carve import inspect_romfs_image  # noqa: E402
from re_core.io_guard import TargetFailure  # noqa: E402
from re_core.triage import triage_target  # noqa: E402


def _pad16_name(name: bytes) -> bytes:
    rem = ((len(name) // 16) + 1) * 16 - len(name)
    return name + (b"\x00" * rem)


def _fix_checksum_word(buf: bytearray, start: int, length: int, chk_offset: int) -> None:
    struct.pack_into(">I", buf, chk_offset, 0)
    s = romfs_word_sum(bytes(buf[start : start + length]))
    struct.pack_into(">I", buf, chk_offset, (-s) & 0xFFFFFFFF)


def _build_entry(
    *,
    raw_type: int,
    executable: bool,
    next_off: int,
    spec_info: int,
    size: int,
    name: bytes,
    payload: bytes = b"",
) -> bytearray:
    padded_name = _pad16_name(name)
    hdr = bytearray(16 + len(padded_name))
    next_word = (next_off & ~0xF) | (0x8 if executable else 0) | (raw_type & 0x7)
    struct.pack_into(">IIII", hdr, 0, next_word, spec_info, size, 0)
    hdr[16:] = padded_name
    _fix_checksum_word(hdr, 0, len(hdr), 12)
    if payload:
        pad_len = (-len(payload)) % 16
        hdr.extend(payload + b"\x00" * pad_len)
    return hdr


def _build_sample_romfs() -> tuple[bytes, bytes]:
    vol = _pad16_name(b"testrom")
    root_off = 16 + len(vol)  # 32

    file_bytes = b"#!/bin/sh\necho hi romfs\n"
    # Layout after super+vol (offset 32):
    # - 32: dir "bin" (hdr=32B) -> next sibling symlink at 128, child file at 64
    # - 64: regular_file "init" (hdr=32B, payload=24B padded to 32B => total 64B) -> next=0
    # - 128: symlink "sh" -> target "/bin/init" (hdr=32B, payload=9B padded to 16B => total 48B) -> next=176
    # - 176: fifo "ctrl" (hdr=32B) -> next=208
    # - 208: hardlink "init_hl" -> spec_info=64 (hdr=32B) -> next=0 => total end 240
    assert root_off == 32
    init_off = 64
    sh_off = 128
    fifo_off = 176
    hl_off = 208
    full_size = 240

    img = bytearray()
    sb = bytearray(16 + len(vol))
    sb[:8] = ROMFS_MAGIC
    struct.pack_into(">II", sb, 8, full_size, 0)
    sb[16:] = vol
    img.extend(sb)

    img.extend(_build_entry(raw_type=1, executable=False, next_off=sh_off, spec_info=init_off, size=0, name=b"bin"))
    assert len(img) == init_off
    img.extend(_build_entry(raw_type=2, executable=True, next_off=0, spec_info=0, size=len(file_bytes), name=b"init", payload=file_bytes))
    assert len(img) == sh_off
    img.extend(_build_entry(raw_type=3, executable=False, next_off=fifo_off, spec_info=0, size=len(b"/bin/init"), name=b"sh", payload=b"/bin/init"))
    assert len(img) == fifo_off
    img.extend(_build_entry(raw_type=7, executable=False, next_off=hl_off, spec_info=0, size=0, name=b"ctrl"))
    assert len(img) == hl_off
    img.extend(_build_entry(raw_type=0, executable=False, next_off=0, spec_info=init_off, size=0, name=b"init_hl"))
    assert len(img) == full_size

    _fix_checksum_word(img, 0, min(512, full_size), 12)
    return bytes(img), file_bytes


def test_romfs_valid_image_symlinks_hardlinks_and_omissions(tmp_path: Path) -> None:
    raw, file_bytes = _build_sample_romfs()
    kind, _summary, facets_list, _sigs = inspect_romfs_bytes(raw)
    assert kind == "romfs-image"
    facets = {f["name"]: f for f in facets_list}
    meta = facets["romfs_image"]["data"]
    assert meta["volume_name"] == "testrom"
    assert meta["full_size"] == 240
    assert meta["directory_count"] == 1
    assert meta["file_count"] == 1
    assert meta["symlink_count"] == 1
    assert meta["hardlink_count"] == 1
    assert meta["omission_count"] == 1
    assert facets["romfs_image"]["coverage"]["status"] == "complete"

    by_path = {e["path"]: e for e in facets["romfs_entries"]["data"]}
    assert by_path["/bin/init"]["executable"] is True
    assert by_path["/bin/init"]["sha256"] == hashlib.sha256(file_bytes).hexdigest()
    assert by_path["/sh"]["link_target"] == "/bin/init"
    assert by_path["/init_hl"]["link_target"] == "/bin/init"
    assert facets["romfs_omissions"]["data"][0]["kind"] == "fifo"

    # Trailing bytes flag partial coverage
    trailing = raw + b"\xff" * 16
    _, _, t_facets, _ = inspect_romfs_bytes(trailing)
    tf = {f["name"]: f for f in t_facets}
    assert tf["romfs_image"]["data"]["trailing_bytes"] == 16
    assert tf["romfs_image"]["coverage"]["status"] == "partial"

    # File wrapper + triage auto-routing + Click CLI
    rom_path = tmp_path / "root.romfs"
    rom_path.write_bytes(raw)
    env = inspect_romfs_image(rom_path)
    assert env["facets"]["romfs_image"]["data"]["volume_name"] == "testrom"

    triaged = triage_target(rom_path)
    assert triaged["facets"]["routed_inspector"]["data"] == "firmware_carve.romfs"

    runner = CliRunner()
    res = runner.invoke(fw_cli.cli, ["romfs", str(rom_path)])
    assert res.exit_code == 0, res.output
    cli_payload = json.loads(res.output)
    assert cli_payload["facets"]["romfs_image"]["data"]["file_count"] == 1


def test_romfs_malformed_checksum_truncation_and_cycle() -> None:
    raw, _ = _build_sample_romfs()

    bad_chk = bytearray(raw)
    bad_chk[12] ^= 0xFF
    with pytest.raises(TargetFailure) as exc_chk:
        inspect_romfs_bytes(bytes(bad_chk))
    assert exc_chk.value.failure_kind == "malformed"

    with pytest.raises(TargetFailure) as exc_trunc:
        inspect_romfs_bytes(raw[:-4])
    assert exc_trunc.value.failure_kind == "truncated"

    # Cycle test: craft entry pointing to itself and recompute entry & superblock checksums.
    vol = _pad16_name(b"cyc")
    cyc = bytearray(16 + len(vol) + 32)
    cyc[:8] = ROMFS_MAGIC
    struct.pack_into(">II", cyc, 8, len(cyc), 0)
    cyc[16 : 16 + len(vol)] = vol
    self_hdr = _build_entry(raw_type=1, executable=False, next_off=32, spec_info=0, size=0, name=b"loop")
    cyc[32:64] = self_hdr
    _fix_checksum_word(cyc, 0, len(cyc), 12)
    _, _, cf_list, _ = inspect_romfs_bytes(bytes(cyc))
    cf = {f["name"]: f for f in cf_list}
    assert cf["romfs_image"]["data"]["cycle_detected"] is True
    assert cf["romfs_image"]["coverage"]["status"] == "partial"
