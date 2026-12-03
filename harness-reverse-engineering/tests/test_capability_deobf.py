"""Tests for Phase 12 _tools/re_core/capability_deobf.py + structural_diff.py + deobf_capa_audit.py CLI."""

from __future__ import annotations

import base64
import importlib.util
import json
import sys
import zlib
from pathlib import Path

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from re_core._deobf_transforms import _rc4_crypt
from re_core.capability_deobf import analyze_capabilities, diff_structures, run_passive_deobfuscation

SCRIPT_PATH = HARNESS_ROOT / ".agents" / "skills" / "rea-reverse-engineering" / "scripts" / "deobf_capa_audit.py"
_SPEC = importlib.util.spec_from_file_location("deobf_capa_audit_cli", SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
cli = _MOD.cli


def test_capa_rules_and_crypto_constants(tmp_path: Path) -> None:
    # Blob containing AES forward S-Box + ChaCha20 constant + Process Injection API names
    aes_16 = bytes.fromhex("637c777bf26b6fc53001672bfed7ab76")
    blob = b"\x00" * 32 + aes_16 + b"expand 32-byte k" + b"\x00VirtualAllocEx\x00WriteProcessMemory\x00CreateRemoteThread\x00"
    p = tmp_path / "implant.bin"
    p.write_bytes(blob)

    env = analyze_capabilities(p)
    caps = {c["id"] for c in env["facets"]["capabilities"]["data"]}
    algos = {c["algorithm"] for c in env["facets"]["crypto_constants"]["data"]}
    assert "CAP_PROCESS_INJECTION" in caps
    assert "AES_SBOX_FWD" in algos
    assert "CHACHA20_SALSA20_SIGMA" in algos


def test_xor_crib_rc4_zlib_base64_stackstrings_and_redaction(tmp_path: Path) -> None:
    # Single-byte XOR concealed https:// URL + secret token
    secret = "ghp_ZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZ"
    clear_msg = f"https://c2.hidden.example/api?t={secret}\x00".encode("ascii")
    xor_blob = bytes(b ^ 0x5A for b in clear_msg)
    # 4-byte repeating XOR concealed "This program cannot be run"
    key4 = b"\x13\x37\xCA\xFE"
    dos_msg = b"This program cannot be run in DOS mode"
    xor4_blob = bytes(b ^ key4[i % 4] for i, b in enumerate(dos_msg))
    # Stackstring x86 MOV byte ptr [rbp+disp], imm8 for "cmd\x00" / "http"
    stack_seq = b"\xc6\x45\xf0h\xc6\x45\xf1t\xc6\x45\xf2t\xc6\x45\xf3p"

    sample = tmp_path / "obf.bin"
    sample.write_bytes(b"\x00" * 16 + xor_blob + b"\x00" * 16 + xor4_blob + stack_seq)
    env = run_passive_deobfuscation(sample)
    raw_dump = json.dumps(env)
    assert secret not in raw_dump
    modes = {(h["mode"], h["crib"]) for h in env["facets"]["xor_crib_hits"]["data"]}
    assert ("single_byte_xor", "https_url") in modes
    assert ("repeating_4byte_xor", "pe_dos_stub") in modes
    assert any(h["value"] == "http" for h in env["facets"]["stackstrings_heuristic"]["data"])

    # Transform chain: base64(rc4(zlib(clear))) -> reverse back via chain ["base64", "rc4", "zlib"]
    rc4_key = b"\xDE\xAD\xBE\xEF"
    encoded = base64.b64encode(_rc4_crypt(zlib.compress(b"RECOVERED_CONFIG_OK"), rc4_key))
    enc_p = tmp_path / "payload.b64"
    enc_p.write_bytes(encoded)
    dec_env = run_passive_deobfuscation(enc_p, chain=["base64", "rc4", "zlib"], key_hex=rc4_key.hex())
    assert dec_env["facets"]["transform_output"]["data"]["text_preview"] == "RECOVERED_CONFIG_OK"


def test_structural_diff_html_and_cli(tmp_path: Path) -> None:
    elf = HARNESS_ROOT / "fixtures" / "sample_minimal.elf"
    wasm = HARNESS_ROOT / "fixtures" / "sample_minimal.wasm"
    html_p = tmp_path / "diff.html"

    same = diff_structures(elf, elf)
    assert not any(d["status"] == "changed" for d in same["facet_diffs"])
    assert any(d["facet"] == "entropy" and d["status"] == "unchanged" for d in same["facet_diffs"])

    diff = diff_structures(elf, wasm, render_html=html_p)
    assert diff["overall_status"] == "changed"
    assert html_p.is_file() and "Recursive Structural Diff" in html_p.read_text(encoding="utf-8")

    runner = CliRunner()
    res = runner.invoke(cli, ["struct-diff", str(elf), str(wasm)])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["overall_status"] == "changed"
