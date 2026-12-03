"""Tests for Phase 8 _tools/re_core/model_audit.py (GGUF, Safetensors, pickletools AST) + CLI."""

from __future__ import annotations

import importlib.util
import io
import json
import struct
import sys
import zipfile
from pathlib import Path

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from re_core.io_guard import TargetFailure
from re_core.model_audit import audit_pickle_artifact, inspect_model_artifact

SCRIPT_PATH = HARNESS_ROOT / ".agents" / "skills" / "rea-reverse-engineering" / "scripts" / "bundle_model_audit.py"
_SPEC = importlib.util.spec_from_file_location("bundle_model_audit_cli_p8", SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
cli = _MOD.cli


def _gguf_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("<Q", len(b)) + b


def test_gguf_header_full_and_be_v2_refusal(tmp_path: Path) -> None:
    # Build minimal LE GGUF v3 with 1 KV (gpt-oss.context_length: u32=8192) & 1 F16 tensor [4, 8]
    body = bytearray()
    body.extend(b"GGUF")
    body.extend(struct.pack("<IQQ", 3, 1, 2))
    # KV 1: general.architecture = "llama" (type 8)
    body.extend(_gguf_str("general.architecture"))
    body.extend(struct.pack("<I", 8))
    body.extend(_gguf_str("llama"))
    # KV 2: gpt-oss.context_length = 8192 (type 4)
    body.extend(_gguf_str("gpt-oss.context_length"))
    body.extend(struct.pack("<II", 4, 8192))
    # Tensor: blk.0.weight, ndims=2, dims=[4,8], type=1(F16), offset=0
    body.extend(_gguf_str("blk.0.weight"))
    body.extend(struct.pack("<IQQIQ", 2, 4, 8, 1, 0))
    pad = (-len(body)) % 32
    payload = b"\x00" * (pad + 64)

    gguf_p = tmp_path / "tiny.gguf"
    gguf_p.write_bytes(bytes(body) + payload)

    h_env = inspect_model_artifact(gguf_p, hash_mode="header")
    assert h_env["artifact"]["sha256"] is None
    assert h_env["facets"]["model_header"]["data"]["version"] == 3
    assert h_env["facets"]["model_metadata"]["data"]["gpt-oss.context_length"] == 8192
    assert h_env["facets"]["model_tensors"]["data"][0]["byte_length"] == "64"

    f_env = inspect_model_artifact(gguf_p, hash_mode="full")
    assert f_env["artifact"]["sha256"] is not None

    # BE v2 explicit refusal
    be_v2 = tmp_path / "bev2.gguf"
    be_v2.write_bytes(b"GGUF" + struct.pack(">I", 2) + b"\x00" * 16)
    with pytest.raises(TargetFailure) as exc:
        inspect_model_artifact(be_v2)
    assert exc.value.failure_kind == "unsupported"
    assert "version 3" in exc.value.reason


def test_safetensors_valid_and_overlapping_failure(tmp_path: Path) -> None:
    hdr = json.dumps({
        "__metadata__": {"format": "pt", "leaked": "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"},
        "w": {"dtype": "F16", "shape": [2, 4], "data_offsets": [0, 16]},
    }).encode("utf-8")
    st_p = tmp_path / "model.safetensors"
    st_p.write_bytes(struct.pack("<Q", len(hdr)) + hdr + b"\x00" * 16)
    env = inspect_model_artifact(st_p)
    assert "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456" not in json.dumps(env)
    assert env["facets"]["model_tensors"]["data"][0]["byte_length"] == "16"

    bad_hdr = json.dumps({
        "a": {"dtype": "F16", "shape": [4], "data_offsets": [0, 8]},
        "b": {"dtype": "F16", "shape": [4], "data_offsets": [4, 12]},
    }).encode("utf-8")
    bad_p = tmp_path / "overlap.safetensors"
    bad_p.write_bytes(struct.pack("<Q", len(bad_hdr)) + bad_hdr + b"\x00" * 16)
    with pytest.raises(TargetFailure) as exc:
        inspect_model_artifact(bad_p)
    assert exc.value.failure_kind == "malformed"


def test_pickle_ast_audit_raw_and_pytorch_zip_without_unpickling(tmp_path: Path) -> None:
    # Protocol 4 pickle using STACK_GLOBAL("posix", "system") + REDUCE("echo pwned") -> NEVER executed!
    # PROTO 4 (\x80\x04), SHORT_BINUNICODE "posix", SHORT_BINUNICODE "system", STACK_GLOBAL (\x93),
    # SHORT_BINUNICODE "echo safe", TUPLE1 (\x85), REDUCE (R), STOP (.)
    evil_pkl = (
        b"\x80\x04"
        b"\x8c\x05posix"
        b"\x8c\x06system"
        b"\x93"
        b"\x8c\x09echo safe"
        b"\x85"
        b"R."
    )
    pkl_p = tmp_path / "payload.pkl"
    pkl_p.write_bytes(evil_pkl)
    env = audit_pickle_artifact(pkl_p)
    assert env["facets"]["pickle_audit_summary"]["data"]["verdict"] == "dangerous"
    assert env["facets"]["pickle_audit_summary"]["data"]["critical_count"] == 1
    assert env["facets"]["pickle_findings"]["data"][0]["module"] == "posix"

    # PyTorch .pt ZIP with archive/data.pkl + Zip-Slip entry + version
    pt_p = tmp_path / "model.pt"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("archive/data.pkl", evil_pkl)
        zf.writestr("archive/version", "3")
        zf.writestr("../../evil.txt", "zipslip")
    pt_p.write_bytes(buf.getvalue())
    pt_env = audit_pickle_artifact(pt_p)
    pt_sum = pt_env["facets"]["pickle_audit_summary"]["data"]
    assert pt_sum["verdict"] == "dangerous"
    assert pt_sum["pytorch_format_version"] == "3"
    assert "../../evil.txt" in pt_sum["unsafe_zip_paths"]

    # CLI check
    runner = CliRunner()
    res = runner.invoke(cli, ["pickle-audit", str(pkl_p)])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["facets"]["pickle_audit_summary"]["data"]["critical_count"] == 1
