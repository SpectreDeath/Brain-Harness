"""Tests for Phase 9 _tools/re_core/bundle_audit.py (Electron fuses, standalone bundlers, V8/XAR/games) + CLI."""

from __future__ import annotations

import importlib.util
import json
import struct
import sys
import zlib
from pathlib import Path

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from re_core.bundle_audit import (
    inspect_electron_fuses,
    inspect_godot_pck,
    inspect_il2cpp_metadata,
    inspect_macos_pkg,
    inspect_standalone_runtime,
    inspect_unityfs,
    inspect_v8_cache,
    inspect_wxapkg,
)

SCRIPT_PATH = HARNESS_ROOT / ".agents" / "skills" / "rea-reverse-engineering" / "scripts" / "bundle_model_audit.py"
_SPEC = importlib.util.spec_from_file_location("bundle_model_audit_cli_p9", SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
cli = _MOD.cli


def test_electron_fuses_pe_and_elf_unknown_asar_enforcement(tmp_path: Path) -> None:
    sentinel = b"dL7pKGdnNz796PbbjQWNKmHXBZaB9tsX"
    # Wire: ver=1, len=9, [RunAsNode=0x30(disabled), Cookie=0x31, NodeOpts=0x30, Inspect=0x72(removed), ASAR_Integrity=0x31, ...]
    fuses = bytes([1, 9, 0x30, 0x31, 0x30, 0x72, 0x31, 0x31, 0x30, 0x30, 0x31])
    pe_app = tmp_path / "electron.exe"
    pe_app.write_bytes(b"MZ" + b"\x00" * 62 + sentinel + fuses)
    env = inspect_electron_fuses(pe_app)
    sl = env["facets"]["electron_fuses"]["data"]["slices"][0]
    assert sl["sentinel_count"] == 1
    wire = sl["wires"][0]
    assert wire["fuses"][0]["name"] == "RunAsNode" and wire["fuses"][0]["state"] == "disabled"
    assert wire["fuses"][3]["state"] == "removed"
    imp_by_subj = {i["subject"]: i["effect"] for i in wire["runtime_implications"]}
    assert imp_by_subj["node_cli_inspect_arguments"] == "not_honored"
    assert imp_by_subj["embedded_asar_integrity_validation"] == "enforced"

    # Linux ELF preserves unknown ASAR enforcement outcome per REA electron-fuses.md
    elf_app = tmp_path / "electron.elf"
    elf_app.write_bytes(b"\x7fELF" + b"\x00" * 60 + sentinel + fuses)
    elf_env = inspect_electron_fuses(elf_app)
    elf_imp = {i["subject"]: i["effect"] for i in elf_env["facets"]["electron_fuses"]["data"]["slices"][0]["wires"][0]["runtime_implications"]}
    assert elf_imp["embedded_asar_integrity_validation"] == "unknown"


def test_standalone_runtimes_v8_cache_and_macos_pkg(tmp_path: Path) -> None:
    # Deno standalone
    deno_p = tmp_path / "app.deno"
    deno_p.write_bytes(b"\x7fELF" + b"\x00" * 64 + b"d3n0l4nd" + struct.pack("<QQ", 0x1000, 0x200))
    assert inspect_standalone_runtime(deno_p)["artifact"]["detected_kind"] == "deno-standalone"

    # Bun standalone
    bun_p = tmp_path / "app.bun"
    bun_p.write_bytes(b"MZ" + b"\x00" * 64 + b"---- Bun! ----")
    assert inspect_standalone_runtime(bun_p)["artifact"]["detected_kind"] == "bun-standalone"

    # Node SEA
    sea_p = tmp_path / "app.sea"
    sea_p.write_bytes(b"\x7fELF" + struct.pack("<II", 0x143DA20, 0x3) + b"NODE_SEA_BLOB")
    assert inspect_standalone_runtime(sea_p)["facets"]["standalone_bundle"]["data"]["flags"] == "0x00000003"

    # .NET Single File Bundle v6
    sig = bytes.fromhex("8b1202b96a612038727b930214d7a03213f5b9e6efaedf3138cc3372b4b945b8")
    hdr_off = 16
    hdr = struct.pack("<III", 6, 0, 1) + b"\x04App1" + (b"\x00" * 40) + struct.pack("<QQQB", 0x200, 0x40, 0, 1) + b"\x07App.dll"
    dn_p = tmp_path / "App.exe"
    dn_p.write_bytes(b"MZ" + b"\x00" * (hdr_off - 2) + hdr + struct.pack("<Q", hdr_off) + sig)
    dn_env = inspect_standalone_runtime(dn_p)
    assert dn_env["artifact"]["detected_kind"] == "dotnet-bundle"
    assert dn_env["facets"]["standalone_bundle"]["data"]["entries"][0]["path"] == "App.dll"

    # V8 cache
    v8_p = tmp_path / "mod.jsc"
    v8_p.write_bytes(struct.pack("<IIII", 0xC0DE0010, 0x12345678, 0xAABBCCDD, 0x11) + b"\x00" * 16)
    assert inspect_v8_cache(v8_p)["facets"]["v8_code_cache"]["data"]["version_hash"] == "0x12345678"

    # macOS .pkg XAR
    toc = b"<xar><toc><file><name>Payload</name><type>file</type><data><size>42</size></data></file></toc></xar>"
    z_toc = zlib.compress(toc)
    xar_hdr = b"xar!" + struct.pack(">HHQQI", 28, 1, len(z_toc), len(toc), 3)
    pkg_p = tmp_path / "inst.pkg"
    pkg_p.write_bytes(xar_hdr + z_toc)
    pkg_env = inspect_macos_pkg(pkg_p)
    assert pkg_env["facets"]["macos_pkg"]["data"]["files"][0]["name"] == "Payload"


def test_game_containers_and_cli(tmp_path: Path) -> None:
    # IL2CPP global-metadata.dat
    il_p = tmp_path / "global-metadata.dat"
    il_p.write_bytes(struct.pack("<Ii", 0xFAB11BAF, 29) + struct.pack("<II", 256, 128) + b"\x00" * 250)
    assert inspect_il2cpp_metadata(il_p)["facets"]["il2cpp_metadata"]["data"]["version"] == 29

    # UnityFS
    ufs_p = tmp_path / "bundle.unity3d"
    ufs_p.write_bytes(b"UnityFS\x00" + struct.pack(">I", 7) + b"5.x.x\x002022.3.10f1\x00" + struct.pack(">QIII", 1024, 64, 128, 0x42))
    assert inspect_unityfs(ufs_p)["facets"]["unityfs_header"]["data"]["compression"] == "lz4"

    # Godot PCK v2
    rel = b"res://main.gd\x00\x00\x00"
    pck = bytearray()
    pck.extend(b"GDPC")
    pck.extend(struct.pack("<IIIII", 2, 4, 2, 1, 0))
    pck.extend(struct.pack("<Q", 0) + b"\x00" * 64)
    pck.extend(struct.pack("<I", 1))
    pck.extend(struct.pack("<I", len(rel)) + rel + struct.pack("<QQ", 256, 100) + b"\x11" * 16 + struct.pack("<I", 0))
    pck_p = tmp_path / "game.pck"
    pck_p.write_bytes(bytes(pck))
    genv = inspect_godot_pck(pck_p)
    assert genv["facets"]["godot_pck"]["data"]["godot_version"] == "4.2.1"
    assert genv["facets"]["godot_pck"]["data"]["entries"][0]["path"] == "res://main.gd"

    # WeChat wxapkg
    name_b = b"/app-service.js"
    wx = bytes([0xBE]) + struct.pack(">III", 0, 128, 256) + bytes([0xED]) + struct.pack(">II", 1, len(name_b)) + name_b + struct.pack(">II", 128, 64)
    wx_p = tmp_path / "mini.wxapkg"
    wx_p.write_bytes(wx)
    assert inspect_wxapkg(wx_p)["facets"]["wxapkg"]["data"]["entries"][0]["name"] == "/app-service.js"

    runner = CliRunner()
    res = runner.invoke(cli, ["godot-pck", str(pck_p)])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["artifact"]["detected_kind"] == "godot-pck"
