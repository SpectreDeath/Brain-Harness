"""Static epistemic/architecture guards (adapted from rea-main scripts/verify/) & v7.0+ capability tests."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import struct
import sys
import zlib

import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
RE_CORE_DIR = HARNESS_ROOT / "_tools" / "re_core"
if str(HARNESS_ROOT / "_tools") not in sys.path:
    sys.path.insert(0, str(HARNESS_ROOT / "_tools"))

from re_core._bin_macho import hardening_facet, parse_macho  # noqa: E402
from re_core._dd_sqlite_ips_assets import inspect_asset_header_bytes  # noqa: E402
from re_core._fw_boot import inspect_boot_flash_bytes  # noqa: E402
from re_core._log_evtx import inspect_evtx_bytes  # noqa: E402
from re_core._pkg_archives import parse_ar  # noqa: E402
from re_core.ecosystem_bridges import (  # noqa: E402
    MIN_AGENT_RESULT_BUDGET_BYTES,
    deliver_budgeted_envelope,
    project_retained_view,
)
from re_core.io_guard import BudgetExceededError, Budgets, TargetFailure  # noqa: E402
from re_core.package_audit import inspect_package  # noqa: E402
from re_core.triage import triage_target  # noqa: E402


# ------------------------------------------------------------------ Static Epistemic & Architecture Guards


_FOUNDATION = {"io_guard", "envelope", "directory_identity", "html_brief"}
_ORCHESTRATION = {"triage", "structural_diff", "capability_deobf", "ecosystem_bridges", "rol_v2"}
_FORBIDDEN_CALLS = {"eval", "exec"}
_FORBIDDEN_IMPORTS = {"subprocess", "pickle", "yaml", "ctypes"}


def test_re_core_acyclic_layering_and_safety_ast_guards() -> None:
    """Enforce acyclic re_core dependencies, zero execution/unpickling, and no NUL-joined dedup keys."""
    for py_file in sorted(RE_CORE_DIR.glob("*.py")):
        mod_name = py_file.stem
        src = py_file.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(py_file))

        # No NUL-joined composite dedup keys (rea-main architecture-guards.mjs)
        assert '.join("\\0")' not in src and ".join('\\0')" not in src, f"{mod_name} uses NUL-joined dedup key"

        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                pytest.fail(f"{mod_name} contains bare except:")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FORBIDDEN_CALLS:
                pytest.fail(f"{mod_name} calls forbidden builtin {node.func.id}")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top not in _FORBIDDEN_IMPORTS and top != "harness", f"{mod_name} imports {alias.name}"
            if isinstance(node, ast.ImportFrom):
                if node.module and node.module.split(".")[0] in _FORBIDDEN_IMPORTS | {"harness"}:
                    pytest.fail(f"{mod_name} imports from {node.module}")
                if node.level >= 1 and node.module:
                    target = node.module.split(".")[0]
                    if mod_name in _FOUNDATION and target not in _FOUNDATION:
                        pytest.fail(f"Foundation module {mod_name} imports non-foundation {target}")
                    if mod_name not in _ORCHESTRATION and mod_name != "__init__" and target in _ORCHESTRATION:
                        pytest.fail(f"Lower-layer module {mod_name} imports orchestration {target}")


# ------------------------------------------------------------------ Delivery Budgets & EVTX Paging


def test_retained_view_byte_budget_and_deliver_budgeted_envelope() -> None:
    rows = [{"id": f"item_{i}", "blob": "x" * 400} for i in range(40)]
    env = {
        "schema": "re_core.envelope/1",
        "evidence_id": "ev:" + "a" * 64,
        "artifact": {"path": "sample.bin", "detected_kind": "test", "sha256": "b" * 64, "size_bytes": 100},
        "provider": {"plugin": "re_core", "tool": "test"},
        "facets": {
            "big_list": {
                "name": "big_list",
                "state": "available",
                "availability": {"available": True, "reason": None},
                "coverage": {"scope": "root", "status": "complete", "truncated": False, "omitted_count": 0, "absence_claimable": True},
                "data": rows,
            }
        },
        "signatures": [],
    }

    # Auto-shrinks page to fit 4096-byte budget while reporting exact page.next_offset
    view = project_retained_view(env, collection="big_list", offset=0, limit=40, max_response_bytes=MIN_AGENT_RESULT_BUDGET_BYTES)
    assert view["budget_trimmed"] is True
    assert 0 < view["page"]["returned"] < 40
    assert view["page"]["total"] == 40
    assert view["page"]["next_offset"] == view["page"]["returned"]

    # Budgeted delivery returns {summary, delivery} when over budget
    delivered = deliver_budgeted_envelope(env, detail="auto", max_result_bytes=MIN_AGENT_RESULT_BUDGET_BYTES, saved_evidence_path="cap.json")
    assert "summary" in delivered and "delivery" in delivered
    assert delivered["delivery"]["parent_evidence_id"] == env["evidence_id"]
    assert "big_list" in delivered["delivery"]["next"]["command"]

    # Summary-overflow refusal when even {summary, delivery} cannot fit
    env["facets"].update({
        f"extra_{i}": {
            "name": f"extra_{i}",
            "state": "available",
            "availability": {"available": True, "reason": "x" * 200},
            "coverage": {"scope": "root", "status": "complete", "truncated": False, "omitted_count": 0, "absence_claimable": True},
            "data": [1],
        }
        for i in range(40)
    })
    with pytest.raises(BudgetExceededError) as exc:
        deliver_budgeted_envelope(env, detail="summary", max_result_bytes=MIN_AGENT_RESULT_BUDGET_BYTES)
    assert exc.value.parameter == "max_result_bytes" and exc.value.required_value > MIN_AGENT_RESULT_BUDGET_BYTES


def test_evtx_paging_keeps_complete_coverage_without_parse_loss() -> None:
    buf = bytearray(4096 + 65536)
    buf[0:8] = b"ElfFile\x00"
    struct.pack_into("<QQQHHHHH", buf, 8, 0, 0, 4, 128, 1, 3, 4096, 1)
    struct.pack_into("<II", buf, 120, 0, zlib.crc32(buf[:120]) & 0xFFFFFFFF)

    c = 4096
    buf[c : c + 8] = b"ElfChnk\x00"
    epos = c + 512
    for rec_id in (10, 11, 12):
        bxml = f"Event_{rec_id}".encode("utf-16-le")
        ev_len = 24 + len(bxml) + 4
        struct.pack_into("<IIQQ", buf, epos, 0x00002A2A, ev_len, rec_id, 133000000000000000)
        buf[epos + 24 : epos + 24 + len(bxml)] = bxml
        struct.pack_into("<I", buf, epos + ev_len - 4, ev_len)
        epos += ev_len
    struct.pack_into("<QQQQIIII", buf, c + 8, 10, 12, 1, 3, 128, epos - 32, epos - c, 0)
    chk_crc = zlib.crc32(buf[c : c + 120] + buf[c + 128 : c + 512]) & 0xFFFFFFFF
    struct.pack_into("<I", buf, c + 124, chk_crc)

    _kind, _sum, facets, _sigs = inspect_evtx_bytes(bytes(buf), offset=1, limit=1)
    by_name = {f["name"]: f for f in facets}
    assert by_name["evtx_header"]["data"]["page"] == {"offset": 1, "limit": 1, "returned": 1, "total": 3, "next_offset": 2}
    assert by_name["evtx_events"]["data"][0]["record_id"] == 11
    # Coverage reflects parse loss only, NOT caller paging selection (#15636)
    assert by_name["evtx_events"]["coverage"]["status"] == "complete"


# ------------------------------------------------------------------ Mach-O, ar, DDS/GLB, Electron


def test_macho_fat_unaccounted_bytes_and_slice_isolation() -> None:
    enc_cmd = struct.pack("<IIIIII", 0x2C, 24, 0, 0, 0, 0)
    thin = struct.pack("<IIIIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 1, len(enc_cmd), 0x00200000, 0) + enc_cmd
    hdr_sz = 8 + 2 * 20
    # 1. Trailing unaccounted bytes -> unknown coverage
    fat_extra = (
        struct.pack(">II", 0xCAFEBABE, 2)
        + struct.pack(">IIIII", 0x0100000C, 0, hdr_sz, len(thin), 0)
        + struct.pack(">IIIII", 0x0100000C, 0, hdr_sz + len(thin), len(thin), 0)
        + thin
        + thin
        + b"\xde\xad\xbe\xef"
    )
    hf = hardening_facet(parse_macho(fat_extra, 100))
    assert hf["coverage"]["status"] == "unknown"
    assert hf["data"]["fat_unaccounted_bytes"] == 4

    # 2. One truncated slice preserves sibling slice + FAT table (#15802)
    fat_partial = (
        struct.pack(">II", 0xCAFEBABE, 2)
        + struct.pack(">IIIII", 0x0100000C, 0, hdr_sz, len(thin), 0)
        + struct.pack(">IIIII", 0x0100000C, 0, hdr_sz + len(thin), len(thin) + 100, 0)
        + thin
        + b"\x00" * 16
    )
    hf2 = hardening_facet(parse_macho(fat_partial, 100))
    assert hf2["coverage"]["status"] == "partial"
    assert hf2["data"]["slice_count"] == 1 and len(hf2["data"]["slice_errors"]) == 1


def test_microsoft_ar_nul_long_names_and_dds_glb_and_electron_unpacked(tmp_path: Path) -> None:
    # Microsoft COFF ar uses NUL-terminated long names (#15453)
    long_tbl = b"microsoft_long_member.obj\x00"
    hdr_tbl = b"//".ljust(16) + b"0           0     0     100644  " + f"{len(long_tbl):<10}".encode("ascii") + b"`\n"
    body = b"OBJ!"
    hdr_m = b"/0".ljust(16) + b"0           0     0     100644  " + f"{len(body):<10}".encode("ascii") + b"`\n"
    ar_bytes = b"!<arch>\n" + hdr_tbl + long_tbl + (b"\n" if len(long_tbl) & 1 else b"") + hdr_m + body
    members, _cov = parse_ar(ar_bytes, Budgets())
    assert members[0]["name"] == "microsoft_long_member.obj"

    # DDS with zero payload bytes fails as truncated (#15731)
    dds_hdr = bytearray(128)
    dds_hdr[0:4] = b"DDS "
    struct.pack_into("<I", dds_hdr, 4, 124)
    struct.pack_into("<6I", dds_hdr, 8, 0x1007, 64, 64, 256, 1, 1)
    with pytest.raises(TargetFailure) as dds_exc:
        inspect_asset_header_bytes(bytes(dds_hdr))
    assert dds_exc.value.failure_kind == "truncated"

    # GLB counts embedded data: URI images (#15654)
    gjson = json.dumps({"images": [{"uri": "data:image/png;base64,AAAA"}]}).encode("utf-8")
    glb = b"glTF" + struct.pack("<III", 2, 20 + len(gjson), len(gjson)) + b"JSON" + gjson
    _k, _s, facets, _sigs = inspect_asset_header_bytes(glb)
    assert facets[0]["data"]["embedded_data_uri_images"] == 1

    # Unpacked Electron resources/app/package.json recognized (#15632)
    app_dir = tmp_path / "resources" / "app"
    app_dir.mkdir(parents=True)
    (app_dir / "package.json").write_text('{"name": "unpacked-electron"}', encoding="utf-8")
    tri = triage_target(tmp_path)
    assert "electron_unpacked_app" in tri["facets"]["desktop_frameworks"]["data"]


# ------------------------------------------------------------------ New Formats: SWF & ESP-IDF NVS


def _build_swf_cws(payload_bytes: bytes, symbol_name: str = "EmbeddedSecret") -> bytes:
    # Tag 69 FileAttributes (AS3=1), Tag 87 DefineBinaryData (cid=7), Tag 76 SymbolClass (7 -> symbol_name), Tag 0 End
    def tag(code: int, body: bytes) -> bytes:
        if len(body) < 0x3F:
            return struct.pack("<H", (code << 6) | len(body)) + body
        return struct.pack("<HI", (code << 6) | 0x3F, len(body)) + body

    rect = bytes([0x00])  # Nbits=0 -> 5 zero bits padded to 1 byte
    fr = struct.pack("<HH", 24 << 8, 1)
    t_attr = tag(69, struct.pack("<I", 0x08))
    t_bin = tag(87, struct.pack("<HI", 7, 0) + payload_bytes)
    t_sym = tag(76, struct.pack("<HH", 1, 7) + symbol_name.encode("utf-8") + b"\x00")
    t_end = tag(0, b"")
    body = rect + fr + t_attr + t_bin + t_sym + t_end
    file_len = 8 + len(body)
    return b"CWS" + bytes([19]) + struct.pack("<I", file_len) + zlib.compress(body)


def test_swf_cws_zws_and_triage_routing(tmp_path: Path) -> None:
    swf_p = tmp_path / "movie.swf"
    swf_p.write_bytes(_build_swf_cws(b"FWS" + b"\x0a" + struct.pack("<I", 8), "NestedSwf"))
    env = inspect_package(swf_p)
    d = env["facets"]["swf_container"]["data"]
    assert env["artifact"]["detected_kind"] == "swf"
    assert d["signature"] == "CWS" and d["as3"] is True
    assert d["binary_data_count"] == 1
    occ = d["binary_data_occurrences"][0]
    assert occ["character_id"] == 7 and occ["logical_path"] == "binary_data/7.swf" and occ["symbol_names"] == ["NestedSwf"]

    # Triage auto-routes SWF
    tri = triage_target(swf_p)
    assert tri["facets"]["routed_inspector"]["data"] == "package_audit"

    # ZWS refused cleanly as unsupported
    zws_p = tmp_path / "lzma.swf"
    zws_p.write_bytes(b"ZWS" + bytes([20]) + struct.pack("<I", 16) + b"\x00" * 8)
    with pytest.raises(TargetFailure) as zexc:
        inspect_package(zws_p)
    assert zexc.value.failure_kind == "unsupported" and zexc.value.retry_class == "never"


def _nvs_crc(buf: bytes) -> int:
    return zlib.crc32(buf, 0xFFFFFFFF) & 0xFFFFFFFF


def _nvs_slot(ns_idx: int, tcode: int, span: int, chunk_idx: int, key: str, data8: bytes) -> bytes:
    raw = bytearray(32)
    struct.pack_into("<BBBB", raw, 0, ns_idx, tcode, span, chunk_idx)
    kbytes = key.encode("utf-8")[:15]
    raw[8 : 8 + len(kbytes)] = kbytes
    raw[24:32] = data8
    crc = _nvs_crc(bytes(raw[0:4] + raw[8:32]))
    struct.pack_into("<I", raw, 4, crc)
    return bytes(raw)


def test_esp_idf_nvs_partition_decode_and_triage(tmp_path: Path) -> None:
    page = bytearray(b"\xff" * 4096)
    struct.pack_into("<II", page, 0, 0xFFFFFFFE, 1)  # ACTIVE, seq=1
    page[8] = 0xFE  # v2
    struct.pack_into("<I", page, 28, _nvs_crc(bytes(page[4:28])))

    bitmap = bytearray(b"\xff" * 32)
    slots: list[bytes] = []
    # Slot 0: namespace "wifi" -> id 1
    slots.append(_nvs_slot(0, 0x01, 1, 0xFF, "wifi", struct.pack("<B7x", 1)))
    # Slot 1: u32 "port" = 8443
    slots.append(_nvs_slot(1, 0x04, 1, 0xFF, "port", struct.pack("<I4x", 8443)))
    # Slot 2+3: sz "ssid" = "lab-ap\x00"
    sz_payload = b"lab-ap\x00"
    slots.append(_nvs_slot(1, 0x21, 2, 0xFF, "ssid", struct.pack("<HHI", len(sz_payload), 0, _nvs_crc(sz_payload))))
    slots.append(sz_payload.ljust(32, b"\xff"))

    for idx, sl in enumerate(slots):
        bitmap[idx >> 2] &= ~(0x1 << ((idx & 3) * 2))  # 0b11 -> 0b10 (written)
        page[64 + idx * 32 : 64 + (idx + 1) * 32] = sl
    page[32:64] = bitmap

    nvs_p = tmp_path / "nvs.bin"
    nvs_p.write_bytes(bytes(page))
    kind, _sum, facets, _sigs = inspect_boot_flash_bytes(bytes(page))
    assert kind == "esp-nvs"
    by_name = {f["name"]: f for f in facets}
    assert by_name["esp_nvs_namespaces"]["data"] == [{"id": 1, "name": "wifi"}]
    entries = by_name["esp_nvs_entries"]["data"]
    assert entries[0]["namespace"] == "wifi" and entries[0]["key"] == "port" and entries[0]["value"] == 8443
    assert entries[1]["key"] == "ssid" and entries[1]["value_text"] == "lab-ap"

    tri = triage_target(nvs_p)
    assert tri["artifact"]["detected_kind"] == "esp-nvs"
