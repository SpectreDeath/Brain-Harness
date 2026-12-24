"""Tests for Tiers 1 & 2 REA v7/Unreleased patterns adopted into re_core & osint_core."""

from __future__ import annotations

import gzip
import importlib.util
import io
import json
from pathlib import Path
import struct
import sys
import tarfile
import zipfile

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = HARNESS_ROOT.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
OSINT_TOOLS = REPO_ROOT / "harness-osint" / "_tools"
for p in (TOOLS_DIR, OSINT_TOOLS):
    if p.is_dir() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

from re_core._bin_sbom import detect_toolchain_markers  # noqa: E402
from re_core._nat_uniffi import decode_uniffi_constant_return, decode_uniffi_metadata_buffer  # noqa: E402
from re_core.artifact_clustering import cluster_artifacts  # noqa: E402
from re_core.data_debug_forensics import recover_protobuf_descriptors  # noqa: E402
from re_core.ecosystem_bridges import (  # noqa: E402
    MIN_AGENT_RESULT_BUDGET_BYTES,
    load_verified_retained_evidence,
    project_retained_view,
)
from re_core.envelope import build_envelope, make_artifact, make_facet  # noqa: E402
from re_core.io_guard import BudgetExceededError, TargetFailure  # noqa: E402
from re_core.native_deep import inspect_uniffi_library  # noqa: E402
from re_core.package_audit import inspect_package  # noqa: E402
from re_core.release_diff import audit_release_exposure  # noqa: E402
from re_core.triage import triage_target  # noqa: E402


def _load_cli(name: str):
    script = HARNESS_ROOT / ".agents" / "skills" / "rea-reverse-engineering" / "scripts" / name
    spec = importlib.util.spec_from_file_location(f"cli_{script.stem}", script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.cli


def _minimal_elf64(extra_rodata: bytes = b"") -> bytes:
    """Build a valid minimal ELF64 container with 1 PROGBITS section."""
    shoff = 64 + len(extra_rodata)
    ehdr = (
        b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 8
        + struct.pack("<HHIQQQIHHHHHH", 2, 0x3E, 1, 0x400000, 0, shoff, 0, 64, 56, 0, 64, 2, 0)
    )
    sh_null = b"\x00" * 64
    sh_rodata = struct.pack("<IIQQQQIIQQ", 1, 1, 0x2, 0x400040, 64, len(extra_rodata), 0, 0, 8, 0)
    return ehdr + extra_rodata + sh_null + sh_rodata


def _pb_ld(field_num: int, payload: bytes) -> bytes:
    return bytes([(field_num << 3) | 2, len(payload)]) + payload


def _build_file_descriptor_proto() -> bytes:
    f_field = _pb_ld(1, b"id") + bytes([0x18, 1, 0x28, 9])
    msg = _pb_ld(1, b"PingReq") + _pb_ld(2, f_field)
    mtd = _pb_ld(1, b"SayHello")
    svc = _pb_ld(1, b"Greeter") + _pb_ld(2, mtd)
    return _pb_ld(1, b"acme/service.proto") + _pb_ld(2, b"acme.v1") + _pb_ld(4, msg) + _pb_ld(6, svc)


def test_tier1_oversized_paging_verified_reuse_and_typed_limit(tmp_path: Path) -> None:
    rows = [
        {"name": "alpha_huge", "blob": "A" * 5000},
        {"name": "beta_small", "blob": "ok"},
        {"name": "alpha_second", "blob": "hi"},
    ]
    env = build_envelope(
        artifact=make_artifact("sample.bin", "a" * 64, 1234, "test", "Test"),
        facets={"records": make_facet("records", rows)},
        signatures=[],
        tool="test_tool",
    )

    # 1. Oversized single row yields continuation instead of stalling pagination (#18632/#18633)
    page0 = project_retained_view(env, collection="records", offset=0, limit=2, max_response_bytes=MIN_AGENT_RESULT_BUDGET_BYTES)
    assert page0["oversized_continuation"] is True
    assert page0["items"][0]["oversized"] is True
    assert page0["items"][0]["source_index"] == 0
    assert page0["page"]["next_offset"] == 1

    # Can advance cleanly to offset=1
    page1 = project_retained_view(env, collection="records", offset=1, limit=2, max_response_bytes=MIN_AGENT_RESULT_BUDGET_BYTES)
    assert page1["items"][0]["name"] == "beta_small"

    # Strict opt-out preserves BudgetExceededError with typed details.limit.control_kind (#19293)
    with pytest.raises(BudgetExceededError) as exc:
        project_retained_view(env, collection="records", offset=0, limit=1, max_response_bytes=MIN_AGENT_RESULT_BUDGET_BYTES, allow_oversized_single=False)
    err_dict = exc.value.to_dict()
    assert err_dict["details"]["limit"]["control_kind"] == "parameter"

    # Filtered page preserves original source_index
    filt = project_retained_view(env, collection="records", filter_field="name", filter_prefix="alpha", fields=["name"])
    assert [it["source_index"] for it in filt["items"]] == [0, 2]

    # 2. Digest verification on retained Evidence reload (#19323)
    ev_file = tmp_path / "env.json"
    ev_file.write_text(json.dumps(env), encoding="utf-8")
    assert load_verified_retained_evidence(ev_file)["evidence_id"] == env["evidence_id"]

    tampered = json.loads(json.dumps(env))
    tampered["artifact"]["detected_kind"] = "tampered"
    ev_bad = tmp_path / "env_bad.json"
    ev_bad.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(TargetFailure) as texc:
        load_verified_retained_evidence(ev_bad)
    assert texc.value.failure_kind == "integrity"

    # OSInt case_bundle verified loader parity (skipped when harness-osint is absent from a trimmed branch)
    osint_case_bundle = pytest.importorskip("osint_core.case_bundle")
    osint_envelope = pytest.importorskip("osint_core.envelope")
    osint_env = osint_envelope.build_envelope(
        artifact=osint_envelope.make_artifact("note.txt", "b" * 64, 10, "txt", "Note"),
        facets={},
        signatures=[],
        tool="test",
        plugin="osint_test",
        source_provenance=osint_envelope.make_source_provenance(),
    )
    osint_p = tmp_path / "osint_env.json"
    osint_p.write_text(json.dumps(osint_env), encoding="utf-8")
    assert osint_case_bundle.load_verified_case_evidence(osint_p)["evidence_id"] == osint_env["evidence_id"]


def test_tier1_cluster_artifacts_archive_trailing_and_nullable_exposure(tmp_path: Path) -> None:
    # 1. cluster_artifacts with identical directories, unique dir, and incomplete member (#4589)
    d1 = tmp_path / "rel1"
    d2 = tmp_path / "rel2"
    d3 = tmp_path / "rel3"
    for d in (d1, d2, d3):
        d.mkdir()
        (d / "shared.txt").write_bytes(b"common-payload")
    (d3 / "extra.txt").write_bytes(b"unique-payload")

    incomplete_env = build_envelope(
        artifact=make_artifact("broken.zip", "partial", 10, "zip", "Broken"),
        facets={"pkg": make_facet("pkg", {"members": []}, item_count=0)},
        signatures=[],
        tool="test",
    )

    cl_complete = cluster_artifacts([d1, d2, d3])["facets"]["artifact_clustering"]["data"]
    assert cl_complete["status"] == "partitioned"
    assert cl_complete["summary"]["family_count"] == 1
    assert cl_complete["summary"]["members_without_family"] == 1
    assert cl_complete["summary"]["unique_members"] == 1
    assert cl_complete["summary"]["unresolved_member_groups"] == 0

    cl_partial = cluster_artifacts([d1, d2, {"label": "partial-zip", "evidence": incomplete_env}])["facets"]["artifact_clustering"]["data"]
    assert cl_partial["status"] == "partial"
    assert cl_partial["summary"]["unplaced_member_count"] == 1
    assert cl_partial["summary"]["unique_members"] is None  # never claim uniqueness when a member is incomplete!

    # 2. audit_release_exposure null when zero checks assessed (#15133)
    empty_dir = tmp_path / "empty_dir"
    empty_dir.mkdir()
    exp_empty = audit_release_exposure(empty_dir)["facets"]["release_exposure"]["data"]
    assert exp_empty["no_exposure_observed_in_assessed_checks"] is None

    exp_clean = audit_release_exposure(d1)["facets"]["release_exposure"]["data"]
    assert exp_clean["no_exposure_observed_in_assessed_checks"] is True

    # 3. Trailing bytes after gzip tar & ZIP downgrade coverage without losing members (#19024)
    tgz_buf = io.BytesIO()
    with tarfile.open(fileobj=tgz_buf, mode="w:gz") as tf:
        payload = b"hello-tar"
        ti = tarfile.TarInfo("bin/app.txt")
        ti.size = len(payload)
        tf.addfile(ti, io.BytesIO(payload))
    tgz_path = tmp_path / "with_trailer.tar.gz"
    tgz_path.write_bytes(tgz_buf.getvalue() + b"TRAILING_SECRET_OVERLAY_BYTES")
    tar_env = inspect_package(tgz_path)
    tar_facet = tar_env["facets"]["tar_archive"]
    assert tar_facet["data"]["member_count"] == 1
    assert tar_facet["data"]["trailing_bytes_after_eof"] > 0
    assert tar_facet["coverage"]["status"] == "partial"

    zip_p = tmp_path / "zip_trail.vsix"
    with zipfile.ZipFile(zip_p, "w") as zf:
        zf.writestr("extension/package.json", '{"name":"x","version":"1.0.0"}')
    zip_p.write_bytes(zip_p.read_bytes() + b"ZIP_TRAILING_OVERLAY")
    zip_env = inspect_package(zip_p)
    assert zip_env["facets"]["vsix_package"]["coverage"]["status"] == "partial"


def test_tier2_uniffi_bytecode_protobuf_toolchains_and_clis(tmp_path: Path) -> None:
    # 1. UniFFI constant-return decoders + metadata + ELF detection (#17215)
    assert decode_uniffi_constant_return(b"\xf3\x0f\x1e\xfa\xb8\x1d\x00\x00\x00\xc3", "x86_64") == 29
    assert decode_uniffi_constant_return(struct.pack("<II", 0x528003A0, 0xD65F03C0), "aarch64") == 29
    meta = decode_uniffi_metadata_buffer(b"\x06\x08my_crate\x05my_ns")
    assert meta["kind"] == "namespace" and meta["fields"]["crate_name"] == "my_crate"

    elf_uniffi = _minimal_elf64(
        b"ffi_acme_uniffi_contract_version\x00uniffi_acme_checksum_func_ping\x00UNIFFI_META_NS\x06\x04acme\x04acme\x00"
    )
    uni_p = tmp_path / "libacme.so"
    uni_p.write_bytes(elf_uniffi)
    uni_env = inspect_uniffi_library(uni_p)
    u_data = uni_env["facets"]["uniffi_library"]["data"]
    assert u_data["present"] is True
    assert "acme" in u_data["namespaces"]

    # 2. Hermes & Lua bytecode detection (#15135, #18416)
    hbc = b"\xc6\x1f\xbc\x03\xc1\x03\x19\x1f" + struct.pack("<I", 96) + b"\xab" * 20 + struct.pack("<IIII", 256, 0, 12, 34) + b"\x00" * 16
    hbc_p = tmp_path / "index.android.bundle"
    hbc_p.write_bytes(hbc)
    t_hbc = triage_target(hbc_p)
    assert t_hbc["artifact"]["detected_kind"] == "hermes-bytecode"
    assert t_hbc["facets"]["hermes_bytecode"]["coverage"]["status"] == "partial"

    luac_p = tmp_path / "script.luac"
    luac_p.write_bytes(b"\x1bLua\x54\x00\x19\x93\r\n\x1a\n\x04\x08")
    t_lua = triage_target(luac_p)
    assert t_lua["artifact"]["detected_kind"] == "lua-bytecode"
    assert t_lua["facets"]["lua_bytecode"]["data"]["lua_version"] == "5.4"

    # 3. Static Protobuf FileDescriptorProto recovery (raw + gzipped #17287)
    fd_raw = _build_file_descriptor_proto()
    bin_pb = tmp_path / "grpc_srv.bin"
    bin_pb.write_bytes(b"\x00\x00" + gzip.compress(fd_raw) + b"\x00\x00")
    pb_env = recover_protobuf_descriptors(bin_pb)
    pb_data = pb_env["facets"]["protobuf_descriptors"]["data"]
    assert pb_data["descriptor_count"] == 1
    assert pb_data["descriptors"][0]["name"] == "acme/service.proto"
    assert pb_data["descriptors"][0]["services"][0]["methods"] == ["SayHello"]

    # 4. Extended compiler toolchain fingerprints (#16252)
    tcs = detect_toolchain_markers(b"NimMain __zig_probe_stack stg_ap_ caml_startup _Dmain")
    assert {t["toolchain"] for t in tcs} == {"nim", "zig", "ghc", "ocaml", "dlang"}

    # 5. CLI subcommands smoke check
    runner = CliRunner()
    assert runner.invoke(_load_cli("binary_forensics.py"), ["uniffi-inspect", str(uni_p)]).exit_code == 0
    assert runner.invoke(_load_cli("data_debug_forensics.py"), ["protobuf-scan", str(bin_pb)]).exit_code == 0
    d1 = tmp_path / "rel1"
    d2 = tmp_path / "rel2"
    d1.mkdir()
    d2.mkdir()
    (d1 / "a.txt").write_bytes(b"hello")
    (d2 / "a.txt").write_bytes(b"hello")
    assert runner.invoke(_load_cli("package_release_audit.py"), ["cluster-artifacts", str(d1), str(d2)]).exit_code == 0
