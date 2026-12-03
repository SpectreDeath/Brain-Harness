"""Tests for Wave 3 standalone parsers: WebAssembly, EVM bytecode, and HarmonyOS packages."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import struct
import sys
from types import ModuleType
import zipfile

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = HARNESS_ROOT / ".agents" / "skills"
sys.path.insert(0, str(HARNESS_ROOT / "_tools"))

from re_core import binary_forensics as bf  # noqa: E402
from re_core import package_audit as pa_mod  # noqa: E402
from re_core import triage as tr_mod  # noqa: E402
from re_core.io_guard import TargetFailure  # noqa: E402


def _load_cli(script_name: str, mod_name: str) -> ModuleType:
    script = SKILLS_DIR / "rea-reverse-engineering" / "scripts" / script_name
    spec = importlib.util.spec_from_file_location(mod_name, script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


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


def _wasm_section(sec_id: int, payload: bytes) -> bytes:
    return bytes([sec_id]) + _uvarint(len(payload)) + payload


def _wasm_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return _uvarint(len(b)) + b


def _build_synthetic_wasm() -> bytes:
    # Type section: 1 type () -> ()
    type_sec = _wasm_section(1, b"\x01\x60\x00\x00")
    # Import section: 1 func import ("env", "log") + 1 memory import ("env", "mem")
    imp1 = _wasm_str("env") + _wasm_str("log") + b"\x00\x00"
    imp2 = _wasm_str("env") + _wasm_str("mem") + b"\x02\x00\x01"
    imp_sec = _wasm_section(2, b"\x02" + imp1 + imp2)
    # Function section: 1 defined func (type 0)
    func_sec = _wasm_section(3, b"\x01\x00")
    # Memory section: 1 memory (initial=2, max=4)
    mem_sec = _wasm_section(5, b"\x01\x01\x02\x04")
    # Export section: export "run" func index 1
    exp_sec = _wasm_section(7, b"\x01" + _wasm_str("run") + b"\x00\x01")
    # Start section: start func index 1
    start_sec = _wasm_section(8, b"\x01")
    # Code section: 1 body (empty end)
    code_sec = _wasm_section(10, b"\x01\x02\x00\x0b")
    # Custom sections: name, producers, .debug_info
    cust_name = _wasm_section(0, _wasm_str("name") + b"\x00")
    cust_prod = _wasm_section(0, _wasm_str("producers") + b"\x00")
    cust_dwarf = _wasm_section(0, _wasm_str(".debug_info") + b"\x01\x02")
    return b"\x00asm\x01\x00\x00\x00" + type_sec + imp_sec + func_sec + mem_sec + exp_sec + start_sec + code_sec + cust_name + cust_prod + cust_dwarf


def _build_synthetic_evm_with_cbor() -> bytes:
    # Dispatcher:
    #   PUSH4 a9059cbb ; EQ ; PUSH2 002c ; JUMPI
    #   PUSH4 70a08231 ; EQ ; PUSH2 0030 ; JUMPI
    #   PUSH32 (filled with fake SELFDESTRUCT 0xff and DELEGATECALL 0xf4)
    #   SSTORE (0x55) ; DELEGATECALL (0xf4) ; SELFDESTRUCT (0xff)
    fake_imm = b"\xff\xf4\xf2\x55" * 8
    code = (
        bytes.fromhex("63a9059cbb1461002c57")
        + bytes.fromhex("6370a082311461003057")
        + b"\x7f"
        + fake_imm
        + bytes([0x55, 0xF4, 0xFF, 0x00])
    )
    # Solidity CBOR metadata map: {"ipfs": <4 bytes>, "solc": b"\x00\x08\x1a"}
    cbor = (
        b"\xa2"
        + b"\x64ipfs"
        + b"\x44\xaa\xbb\xcc\xdd"
        + b"\x64solc"
        + b"\x43\x00\x08\x1a"
    )
    return code + cbor + struct.pack(">H", len(cbor))


# ------------------------------------------------------------------ WASM tests


def test_wasm_fixture_and_cli() -> None:
    sample = HARNESS_ROOT / "fixtures" / "sample_minimal.wasm"
    env = bf.analyze_wasm_forensics(sample)
    assert env["artifact"]["detected_kind"] == "wasm"
    mod = env["facets"]["wasm_module"]["data"]
    assert mod["defined_function_count"] == 1
    assert mod["code_body_count"] == 1
    exports = env["facets"]["wasm_exports"]["data"]["exports"]
    assert exports == [{"name": "add", "kind": "func", "index": 0}]

    # inspect_binary keeps hardening unavailable AND includes WASM facets
    unified = bf.inspect_binary(sample)
    assert unified["facets"]["hardening"]["availability"]["available"] is False
    assert unified["facets"]["wasm_exports"]["data"]["export_count"] == 1
    assert unified["facets"]["sbom"]["state"] in ("available", "absent")

    cli_mod = _load_cli("binary_forensics.py", "bf_cli_w3")
    res = CliRunner().invoke(cli_mod.cli, ["wasm", str(sample)])
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload["facets"]["wasm_module"]["data"]["defined_function_count"] == 1


def test_wasm_synthetic_sections_and_truncation(tmp_path: Path) -> None:
    wasm_path = tmp_path / "rich.wasm"
    wasm_path.write_bytes(_build_synthetic_wasm())
    env = bf.analyze_wasm_forensics(wasm_path)
    mod = env["facets"]["wasm_module"]["data"]
    assert mod["imported_function_count"] == 1
    assert mod["defined_function_count"] == 1
    assert mod["total_function_count"] == 2
    assert mod["memory_count"] == 1
    assert mod["memories"][0]["maximum"] == 4
    assert mod["start_function_index"] == 1
    assert mod["has_dwarf"] is True
    assert mod["has_name_section"] is True
    assert mod["has_producers"] is True
    assert env["facets"]["wasm_imports"]["data"]["modules"] == ["env"]
    assert env["facets"]["wasm_exports"]["data"]["exports"][0]["name"] == "run"

    trunc_path = tmp_path / "trunc.wasm"
    trunc_path.write_bytes(b"\x00asm\x01\x00\x00\x00\x01\x20\x01")
    with pytest.raises(TargetFailure) as exc:
        bf.analyze_wasm_forensics(trunc_path)
    assert exc.value.failure_kind == "truncated"


# ------------------------------------------------------------------ EVM bytecode tests


def test_evm_hex_raw_selectors_cbor_and_cli(tmp_path: Path) -> None:
    raw_evm = _build_synthetic_evm_with_cbor()
    hex_file = tmp_path / "contract.hex"
    hex_file.write_text("0x" + raw_evm.hex() + "\n", encoding="utf-8")
    bin_file = tmp_path / "contract.bin"
    bin_file.write_bytes(raw_evm)

    for target, expected_enc in ((hex_file, "hex"), (bin_file, "raw")):
        env = bf.analyze_evm_bytecode(target)
        assert env["artifact"]["detected_kind"] == "evm_bytecode"
        bc = env["facets"]["evm_bytecode"]["data"]
        assert bc["input_encoding"] == expected_enc
        assert bc["cbor_metadata"] is not None
        assert bc["cbor_metadata"]["fields"]["solc"] == "0.8.26"
        assert bc["cbor_metadata"]["fields"]["ipfs"] == "aabbccdd"

        sels = env["facets"]["evm_selectors"]["data"]["candidate_selectors"]
        assert [s["selector"] for s in sels] == ["0xa9059cbb", "0x70a08231"]
        assert all(s["inferred"] is True for s in sels)

        # Fake 0xff/0xf4 bytes inside PUSH32 immediate MUST NOT count toward security opcodes
        sec = {s["opcode"]: s["count"] for s in env["facets"]["evm_security"]["data"]["security_opcodes"]}
        assert sec == {"SSTORE": 1, "DELEGATECALL": 1, "SELFDESTRUCT": 1}

    cli_mod = _load_cli("binary_forensics.py", "bf_cli_w3_evm")
    res = CliRunner().invoke(cli_mod.cli, ["evm", str(hex_file)])
    assert res.exit_code == 0, res.output
    out = json.loads(res.output)
    assert out["facets"]["evm_security"]["data"]["has_delegatecall"] is True


def test_evm_malformed_hex_rejected(tmp_path: Path) -> None:
    bad_hex = tmp_path / "bad.hex"
    bad_hex.write_text("0x6080zz", encoding="utf-8")
    with pytest.raises(TargetFailure) as exc1:
        bf.analyze_evm_bytecode(bad_hex)
    assert exc1.value.failure_kind == "malformed"

    odd_hex = tmp_path / "odd.hex"
    odd_hex.write_text("0x608", encoding="utf-8")
    with pytest.raises(TargetFailure) as exc2:
        bf.analyze_evm_bytecode(odd_hex)
    assert exc2.value.failure_kind == "malformed"


# ------------------------------------------------------------------ HarmonyOS package tests


def _set_zip_entry_encrypted_flag(zip_bytes: bytes, entry_name: bytes) -> bytes:
    """Set general purpose bit 0 (encrypted) in local and central headers for one dummy 0-byte stored entry."""
    data = bytearray(zip_bytes)
    l_idx = data.index(b"PK\x03\x04")
    while True:
        nlen = struct.unpack_from("<H", data, l_idx + 26)[0]
        elen = struct.unpack_from("<H", data, l_idx + 28)[0]
        name = bytes(data[l_idx + 30 : l_idx + 30 + nlen])
        if name == entry_name:
            flags = struct.unpack_from("<H", data, l_idx + 6)[0]
            struct.pack_into("<H", data, l_idx + 6, flags | 0x0001)
            break
        nxt = data.find(b"PK\x03\x04", l_idx + 30 + nlen + elen)
        if nxt == -1:
            break
        l_idx = nxt

    c_idx = data.index(b"PK\x01\x02")
    while c_idx != -1:
        nlen = struct.unpack_from("<H", data, c_idx + 28)[0]
        elen = struct.unpack_from("<H", data, c_idx + 30)[0]
        clen = struct.unpack_from("<H", data, c_idx + 32)[0]
        name = bytes(data[c_idx + 46 : c_idx + 46 + nlen])
        if name == entry_name:
            flags = struct.unpack_from("<H", data, c_idx + 8)[0]
            struct.pack_into("<H", data, c_idx + 8, flags | 0x0001)
            break
        c_idx = data.find(b"PK\x01\x02", c_idx + 46 + nlen + elen + clen)
    return bytes(data)


def test_harmony_stage_fa_app_and_encrypted_packages(tmp_path: Path) -> None:
    stage_hap = tmp_path / "entry-stage.hap"
    with zipfile.ZipFile(stage_hap, "w") as zf:
        zf.writestr("module.json", json.dumps({
            "app": {"bundleName": "com.example.stageapp", "versionName": "1.2.3", "versionCode": 1000203},
            "module": {
                "name": "entry",
                "type": "entry",
                "deviceTypes": ["phone", "tablet"],
                "abilities": [{"name": "EntryAbility"}],
                "requestPermissions": [{"name": "ohos.permission.INTERNET"}],
            },
        }))
        zf.writestr("ets/modules.abc", b"PANDA\x00\x00\x00dummy")
        zf.writestr("libs/arm64-v8a/libentry.so", b"\x7fELFdummy")

    # Test via package_audit AND triage_target
    env_stage = pa_mod.inspect_package(stage_hap)
    assert env_stage["artifact"]["detected_kind"] == "harmony_hap"
    hp = env_stage["facets"]["harmony_package"]["data"]
    assert hp["harmony_model"] == "stage"
    assert hp["bundle_name"] == "com.example.stageapp"
    assert hp["abilities"] == ["EntryAbility"]
    assert hp["permissions"] == ["ohos.permission.INTERNET"]
    assert len(hp["ark_bytecode"]) == 1
    hn = env_stage["facets"]["harmony_native"]["data"]
    assert hn["abis"] == ["arm64-v8a"]
    assert hn["napi_bridge_hypotheses"][0]["inferred"] is True

    routed = tr_mod.triage_target(stage_hap)
    assert routed["facets"]["routed_inspector"]["data"] == "package_audit"
    assert routed["facets"]["harmony_package"]["data"]["bundle_name"] == "com.example.stageapp"

    # FA model .hsp/.hap with config.json
    fa_hap = tmp_path / "legacy-fa.hap"
    with zipfile.ZipFile(fa_hap, "w") as zf:
        zf.writestr("config.json", json.dumps({
            "app": {"bundleName": "com.example.faapp", "version": {"name": "0.9.0", "code": 9}},
            "module": {"package": "com.example.faapp.entry", "abilities": [{"name": "MainAbility"}], "reqPermissions": [{"name": "ohos.permission.GET_NETWORK_INFO"}]},
        }))
        zf.writestr("ets/index.abc", b"PANDA\x00\x00\x00fa")
    env_fa = pa_mod.inspect_package(fa_hap)
    assert env_fa["facets"]["harmony_package"]["data"]["harmony_model"] == "fa"
    assert env_fa["facets"]["harmony_package"]["data"]["bundle_name"] == "com.example.faapp"

    # App Pack .app
    app_pack = tmp_path / "release.app"
    with zipfile.ZipFile(app_pack, "w") as zf:
        zf.writestr("pack.info", json.dumps({"summary": {"app": {"bundleName": "com.example.suite", "version": {"name": "2.0.0", "code": 200}}}}))
        zf.writestr("entry-default-signed.hap", stage_hap.read_bytes())
    env_app = pa_mod.inspect_package(app_pack)
    assert env_app["artifact"]["detected_kind"] == "harmony_app"
    assert env_app["facets"]["harmony_package"]["data"]["harmony_model"] == "app_pack"
    assert len(env_app["facets"]["harmony_package"]["data"]["nested_packages"]) == 1

    # Encrypted entry downgrades coverage to partial
    enc_hap = tmp_path / "encrypted.hap"
    with zipfile.ZipFile(enc_hap, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("module.json", json.dumps({"app": {"bundleName": "com.example.enc"}, "module": {"name": "entry", "type": "entry"}}))
        zf.writestr("ets/secret.abc", b"")
    enc_hap.write_bytes(_set_zip_entry_encrypted_flag(enc_hap.read_bytes(), b"ets/secret.abc"))
    env_enc = pa_mod.inspect_package(enc_hap)
    assert env_enc["facets"]["harmony_package"]["data"]["encrypted_entries"] == ["ets/secret.abc"]
    assert env_enc["facets"]["harmony_package"]["coverage"]["status"] == "partial"
