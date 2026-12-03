"""Tests for _tools/re_core/data_debug_forensics.py + data_debug_forensics.py CLI."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import struct
import sys
import uuid
import zlib
from pathlib import Path

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from re_core.data_debug_forensics import (
    diff_api_har,
    inspect_apple_ips,
    inspect_asset_header,
    inspect_dwarf_units,
    inspect_erlang_beam,
    inspect_sqlite,
)
from re_core.io_guard import TargetFailure

SCRIPT_PATH = HARNESS_ROOT / ".agents" / "skills" / "rea-reverse-engineering" / "scripts" / "data_debug_forensics.py"
_SPEC = importlib.util.spec_from_file_location("data_debug_forensics_cli", SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
cli = _MOD.cli


def _build_minimal_elf64(sections: list[tuple[str, int, bytes]]) -> bytes:
    """Construct a valid ELF64 LE object file with named sections."""
    shstr_bytes = bytearray(b"\x00")
    sh_name_offs: dict[str, int] = {}
    for sname, _flags, _blob in sections:
        sh_name_offs[sname] = len(shstr_bytes)
        shstr_bytes.extend(sname.encode("ascii") + b"\x00")
    sh_name_offs[".shstrtab"] = len(shstr_bytes)
    shstr_bytes.extend(b".shstrtab\x00")

    ehdr_size = 64
    cursor = ehdr_size
    blobs_padded = bytearray()
    sec_entries = [(0, 0, 0, 0, 0, 0, 0, 0, 0, 0)]  # SHT_NULL

    all_secs = list(sections) + [(".shstrtab", 0, bytes(shstr_bytes))]
    for sname, sflags, blob in all_secs:
        stype = 3 if sname == ".shstrtab" else 1
        off = cursor
        blobs_padded.extend(blob)
        cursor += len(blob)
        sec_entries.append((sh_name_offs[sname], stype, sflags, 0, off, len(blob), 0, 0, 1, 0))

    shoff = cursor
    shdrs = bytearray()
    for ent in sec_entries:
        shdrs.extend(struct.pack("<IIQQQQIIQQ", *ent))
    e_shstrndx = len(sec_entries) - 1
    ehdr = bytearray(64)
    ehdr[0:16] = b"\x7fELF\x02\x01\x01" + b"\x00" * 9
    struct.pack_into("<HHIQQQIHHHHHH", ehdr, 16, 1, 0x3E, 1, 0, 0, shoff, 0, 64, 56, 0, 64, len(sec_entries), e_shstrndx)
    return bytes(ehdr) + bytes(blobs_padded) + bytes(shdrs)


def test_dwarf_units_v5_zdebug_and_debuglink(tmp_path: Path) -> None:
    dbg_str = b"src/main.c\x00/work/app\x00clang 18\x00"
    # Abbrev 1: DW_TAG_compile_unit (0x11), children=0, attrs: name(0x03)/strp(0x0e), comp_dir(0x1b)/strp(0x0e), producer(0x25)/strp(0x0e), language(0x13)/data2(0x05)
    dbg_abbrev = bytes([1, 0x11, 0, 0x03, 0x0E, 0x1B, 0x0E, 0x25, 0x0E, 0x13, 0x05, 0, 0, 0])
    # DIE payload: abbrev=1, strp=0, strp=11, strp=21, lang=0x001d (C11)
    die = bytes([1]) + struct.pack("<IIIH", 0, 11, 21, 0x001D)
    # DWARF5 CU body: ver=5, unit_type=1(compile), addr_sz=8, abbrev_off=0 + DIE
    cu_body = struct.pack("<HBBI", 5, 1, 8, 0) + die
    dbg_info = struct.pack("<I", len(cu_body)) + cu_body
    # Compress into .zdebug_info
    zdebug_info = b"ZLIB" + struct.pack(">Q", len(dbg_info)) + zlib.compress(dbg_info)

    elf_path = tmp_path / "dwarf.o"
    elf_path.write_bytes(_build_minimal_elf64([
        (".zdebug_info", 0, zdebug_info),
        (".debug_abbrev", 0, dbg_abbrev),
        (".debug_str", 0, dbg_str),
    ]))
    env = inspect_dwarf_units(elf_path)
    units = env["facets"]["dwarf_units"]["data"]
    assert len(units) == 1
    assert units[0]["version"] == 5
    assert units[0]["name"] == "src/main.c"
    assert units[0]["comp_dir"] == "/work/app"
    assert units[0]["producer"] == "clang 18"
    assert units[0]["language"] == "C11"

    # Stripped ELF with .gnu_debuglink
    stripped = tmp_path / "stripped.o"
    stripped.write_bytes(_build_minimal_elf64([(".gnu_debuglink", 0, b"app.debug\x00\x00\x00\x11\x22\x33\x44")]))
    senv = inspect_dwarf_units(stripped)
    assert senv["facets"]["dwarf_units"]["availability"]["available"] is False
    assert "app.debug" in senv["facets"]["dwarf_units"]["availability"]["reason"]


def _make_beam_chunk(tag: str, payload: bytes) -> bytes:
    pad = (-len(payload)) % 4
    return tag.encode("ascii") + struct.pack(">I", len(payload)) + payload + b"\x00" * pad


def _make_beam_file(chunks: list[tuple[str, bytes]], trailing: bytes = b"") -> bytes:
    body = bytearray(b"BEAM")
    for tag, pl in chunks:
        body.extend(_make_beam_chunk(tag, pl))
    return b"FOR1" + struct.pack(">I", len(body)) + bytes(body) + trailing


def test_erlang_beam_pre_otp28_otp28_and_utf8_failure(tmp_path: Path) -> None:
    # Pre-OTP28 with duplicate AtU8 (last-chunk-wins) + trailing byte
    atom_bad_first = struct.pack(">i", 1) + bytes([3]) + b"old"
    atom_names = ["my_mod", "hello", "module_info", "erlang"]
    atu8_good = struct.pack(">i", len(atom_names)) + b"".join(bytes([len(a)]) + a.encode("utf-8") for a in atom_names)
    expt = struct.pack(">IIII", 1, 2, 1, 42)  # my_mod:hello/1 -> label 42
    impt = struct.pack(">IIII", 1, 4, 3, 0)   # erlang:module_info/0
    code = struct.pack(">IIIII", 16, 0, 180, 10, 1) + b"\x01\x02"

    beam1 = tmp_path / "demo.beam"
    beam1.write_bytes(_make_beam_file([
        ("AtU8", atom_bad_first),
        ("AtU8", atu8_good),
        ("ExpT", expt),
        ("ImpT", impt),
        ("Code", code),
    ], trailing=b"\x99"))
    env = inspect_erlang_beam(beam1)
    assert env["facets"]["beam_summary"]["data"]["module"] == "my_mod"
    assert env["facets"]["beam_summary"]["data"]["trailing_bytes"] == 1
    assert env["facets"]["exports"]["data"][0]["function"] == "hello"
    assert env["facets"]["imports"]["data"][0]["module"] == "erlang"
    assert env["facets"]["lambdas"]["availability"]["available"] is False

    # OTP28 compact atom format (negative count, nibble << 4 because bit 3 == 0)
    otp28_atoms = struct.pack(">i", -2) + bytes([(3 << 4)]) + b"mod" + bytes([(3 << 4)]) + b"fun"
    beam2 = tmp_path / "otp28.beam"
    beam2.write_bytes(_make_beam_file([("AtU8", otp28_atoms)]))
    env2 = inspect_erlang_beam(beam2)
    assert env2["facets"]["atoms"]["data"] == ["mod", "fun"]

    # Invalid UTF-8 fails without partial success
    bad_beam = tmp_path / "badutf8.beam"
    bad_beam.write_bytes(_make_beam_file([("AtU8", struct.pack(">i", 1) + bytes([2, 0xFF, 0xFE]))]))
    with pytest.raises(TargetFailure) as exc:
        inspect_erlang_beam(bad_beam)
    assert exc.value.failure_kind == "malformed"


def test_sqlite_readonly_immutable_and_wal_notice(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL)")
    conn.execute("CREATE INDEX idx_users_email ON users(email)")
    conn.commit()
    conn.close()

    env = inspect_sqlite(db_path)
    assert not Path(f"{db_path}-wal").exists()
    assert not Path(f"{db_path}-shm").exists()
    objs = env["facets"]["schema_objects"]["data"]
    assert [o["name"] for o in objs] == ["users", "idx_users_email"]
    assert objs[0]["columns"][1]["name"] == "email"

    # Companion -wal present triggers explicit limitation
    Path(f"{db_path}-wal").write_bytes(b"\x00" * 32)
    env_wal = inspect_sqlite(db_path)
    assert env_wal["facets"]["sqlite_header"]["data"]["companion_wal_present"] is True
    assert "limitations" in env_wal["facets"]


def test_apple_ips_and_duplicate_key_check(tmp_path: Path) -> None:
    raw_uuid = "aabbccddeeff00112233445566778899"
    ips_path = tmp_path / "crash.ips"
    meta = {"app_name": "SampleApp", "app_version": "1.2.3", "bug_type": "309", "os_version": "macOS 15.0"}
    body = {
        "bug_type": "309",
        "faultingThread": 0,
        "exception": {"type": "EXC_BAD_ACCESS", "subtype": "KERN_INVALID_ADDRESS at 0x0000000000000000", "codes": "0x0000000000000001, 0x0000000000000000"},
        "threads": [{"triggered": True, "translated": True, "frames": [{"imageIndex": 0, "imageOffset": 4096, "symbol": "main"}]}],
        "usedImages": [{"name": "SampleApp", "arch": "x86_64", "source": "P", "base": 4294967296, "uuid": raw_uuid}],
    }
    ips_path.write_text(json.dumps(meta) + "\n" + json.dumps(body), encoding="utf-8")
    env = inspect_apple_ips(ips_path)
    hdr = env["facets"]["ips_header"]["data"]
    assert hdr["crash_classification"] == "exc_bad_access_null"
    assert hdr["rosetta_translated"] is True
    assert env["facets"]["used_images"]["data"][0]["uuid"] == str(uuid.UUID(raw_uuid))

    dup_ips = tmp_path / "dup.ips"
    dup_ips.write_text('{"bug_type":"309","bug_type":"308"}\n{}', encoding="utf-8")
    with pytest.raises(TargetFailure) as exc:
        inspect_apple_ips(dup_ips)
    assert exc.value.failure_kind == "malformed"


def test_api_har_diff_redaction_and_graphql(tmp_path: Path) -> None:
    spec = tmp_path / "openapi.json"
    spec.write_text(json.dumps({
        "openapi": "3.0.0",
        "paths": {
            "/users/{id}": {"get": {}},
            "/admin/secret": {"post": {}},
        },
    }), encoding="utf-8")
    har = tmp_path / "traffic.har"
    har.write_text(json.dumps({
        "log": {
            "entries": [
                {
                    "request": {
                        "method": "GET",
                        "url": "https://api.example.com/users/42?debug=1",
                        "headers": [
                            {"name": "Authorization", "value": "Bearer supersecrettoken12345"},
                            {"name": "Accept", "value": "application/json"},
                        ],
                    },
                    "response": {"status": 200},
                },
                {
                    "request": {"method": "POST", "url": "https://api.example.com/internal/probe/999"},
                    "response": {"status": 404},
                },
            ]
        }
    }), encoding="utf-8")
    env = diff_api_har(spec, har)
    raw = json.dumps(env)
    assert "supersecrettoken12345" not in raw
    diff = env["facets"]["api_diff"]["data"]
    assert diff["covered_endpoints"] == ["GET /users/{id}"]
    assert diff["missing_from_har"] == ["POST /admin/secret"]
    assert diff["undocumented_in_spec"] == ["POST /internal/probe/{param}"]

    gql = tmp_path / "schema.graphql"
    gql.write_text("type Query { user(id: ID!): User\n auditLog: [String] }\n", encoding="utf-8")
    gql_har = tmp_path / "gql.har"
    gql_har.write_text(json.dumps({
        "log": {"entries": [{"request": {"method": "POST", "url": "https://api.example.com/graphql", "postData": {"text": json.dumps({"query": "query { user(id: 1) { id } }"})}}, "response": {"status": 200}}]}
    }), encoding="utf-8")
    genv = diff_api_har(gql, gql_har)
    assert genv["facets"]["api_diff"]["data"]["covered_operations"] == ["user"]
    assert genv["facets"]["api_diff"]["data"]["missing_from_har"] == ["auditLog"]


def test_asset_headers_and_cli(tmp_path: Path) -> None:
    # Vulkan Pipeline Cache header
    vk = tmp_path / "pipeline.cache"
    u = uuid.UUID("12345678-1234-5678-1234-567812345678")
    vk.write_bytes(struct.pack("<IIII", 32, 1, 0x10DE, 0x2684) + u.bytes)
    venv = inspect_asset_header(vk)
    assert venv["facets"]["asset_header"]["data"]["vendor_id"] == "0x10de"

    # GLB v2
    gltf_json = json.dumps({"scenes": [{}], "meshes": [{}, {}]}).encode("utf-8")
    glb = tmp_path / "model.glb"
    glb.write_bytes(b"glTF" + struct.pack("<III", 2, 20 + len(gltf_json), len(gltf_json)) + b"JSON" + gltf_json)
    genv = inspect_asset_header(glb)
    assert genv["facets"]["asset_header"]["data"]["counts"]["meshes"] == 2

    # OggOpus
    ogg = tmp_path / "voice.opus"
    ogg.write_bytes(b"OggS" + b"\x00" * 24 + b"OpusHead" + struct.pack("<BBHIhB", 1, 2, 312, 48000, 0, 0))
    oenv = inspect_asset_header(ogg)
    assert oenv["facets"]["asset_header"]["data"]["sample_rate"] == 48000

    # CLI test
    runner = CliRunner()
    res = runner.invoke(cli, ["asset", str(glb)])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["artifact"]["detected_kind"] == "asset-glb"
