"""Tests for Phase 11 _tools/re_core/forensic_logs.py (EVTX, PCAP/PCAPNG, NTFS $MFT/$UsnJrnl) + CLI."""

from __future__ import annotations

import importlib.util
import json
import struct
import sys
import zlib
from pathlib import Path

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from re_core.forensic_logs import inspect_audit_log, inspect_evtx, inspect_ntfs_metadata, inspect_pcap
from re_core.io_guard import TargetFailure
from re_core.triage import triage_target

SCRIPT_PATH = HARNESS_ROOT / ".agents" / "skills" / "rea-reverse-engineering" / "scripts" / "data_debug_forensics.py"
_SPEC = importlib.util.spec_from_file_location("data_debug_forensics_cli_p11", SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
cli = _MOD.cli


def test_evtx_chunk_crc_and_bxml_redaction(tmp_path: Path) -> None:
    buf = bytearray(4096 + 65536)
    buf[0:8] = b"ElfFile\x00"
    struct.pack_into("<QQQHHHHH", buf, 8, 0, 0, 2, 128, 1, 3, 4096, 1)
    struct.pack_into("<II", buf, 120, 0, zlib.crc32(buf[:120]) & 0xFFFFFFFF)

    c = 4096
    buf[c : c + 8] = b"ElfChnk\x00"
    bxml_payload = "SecurityProvider ghp_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA".encode("utf-16-le")
    ev_len = 24 + len(bxml_payload) + 4
    ev_off = c + 512
    struct.pack_into("<IIQQ", buf, ev_off, 0x00002A2A, ev_len, 1, 133000000000000000)
    buf[ev_off + 24 : ev_off + 24 + len(bxml_payload)] = bxml_payload
    struct.pack_into("<I", buf, ev_off + ev_len - 4, ev_len)
    struct.pack_into("<QQQQIIII", buf, c + 8, 1, 1, 1, 1, 128, ev_off, 512 + ev_len, 0)
    chk_crc = zlib.crc32(buf[c : c + 120] + buf[c + 128 : c + 512]) & 0xFFFFFFFF
    struct.pack_into("<I", buf, c + 124, chk_crc)

    evtx_p = tmp_path / "sec.evtx"
    evtx_p.write_bytes(bytes(buf))
    env = inspect_evtx(evtx_p)
    assert "ghp_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA" not in json.dumps(env)
    assert env["facets"]["evtx_header"]["data"]["header_crc_valid"] is True
    assert env["facets"]["evtx_chunks"]["data"][0]["chunk_crc_valid"] is True
    assert len(env["facets"]["evtx_events"]["data"]) == 1


def test_pcap_dns_tls_sni_ja3_and_http(tmp_path: Path) -> None:
    def _wrap_eth_ipv4(proto: int, src: bytes, dst: bytes, l4: bytes) -> bytes:
        ip = struct.pack(">BBHHHBBH4s4s", 0x45, 0, 20 + len(l4), 1, 0, 64, proto, 0, src, dst)
        return b"\xaa" * 6 + b"\xbb" * 6 + b"\x08\x00" + ip + l4

    # 1. DNS query for c2.example.org
    qname = b"\x02c2\x07example\x03org\x00\x00\x01\x00\x01"
    dns_msg = struct.pack(">HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0) + qname
    udp_pkt = _wrap_eth_ipv4(17, b"\x0a\x00\x00\x01", b"\x08\x08\x08\x08", struct.pack(">HHHH", 55555, 53, 8 + len(dns_msg), 0) + dns_msg)

    # 2. TLS ClientHello with SNI "api.secret.test"
    sni_host = b"api.secret.test"
    sni_ext = struct.pack(">HH", 0x0000, 5 + len(sni_host)) + struct.pack(">HBH", 3 + len(sni_host), 0, len(sni_host)) + sni_host
    ch_body = struct.pack(">H", 0x0303) + b"\x00" * 32 + b"\x00" + struct.pack(">HH", 2, 0x1301) + b"\x01\x00" + struct.pack(">H", len(sni_ext)) + sni_ext
    hs = struct.pack(">B", 1) + len(ch_body).to_bytes(3, "big") + ch_body
    tls_rec = b"\x16\x03\x01" + struct.pack(">H", len(hs)) + hs
    tcp_hdr = struct.pack(">HHIIHHHH", 44444, 443, 1, 0, 5 << 12, 65535, 0, 0)
    tls_pkt = _wrap_eth_ipv4(6, b"\x0a\x00\x00\x01", b"\x01\x01\x01\x01", tcp_hdr + tls_rec)

    ghdr = struct.pack("<IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
    pcap_data = bytearray(ghdr)
    for p in (udp_pkt, tls_pkt):
        pcap_data.extend(struct.pack("<IIII", 1700000000, 0, len(p), len(p)) + p)
    pcap_p = tmp_path / "trace.pcap"
    pcap_p.write_bytes(bytes(pcap_data))

    env = inspect_pcap(pcap_p)
    assert env["facets"]["dns_queries"]["data"] == ["c2.example.org"]
    hellos = env["facets"]["tls_client_hellos"]["data"]
    assert len(hellos) == 1 and hellos[0]["sni"] == "api.secret.test" and len(hellos[0]["ja3_md5"]) == 32


def test_ntfs_mft_usa_timestomp_ads_and_cli(tmp_path: Path) -> None:
    rec = bytearray(1024)
    rec[0:4] = b"FILE"
    usa_off = 48
    struct.pack_into("<HH", rec, 4, usa_off, 3)
    struct.pack_into("<HH", rec, 20, 64, 0x01)
    # Place USA signature 0xBEEF at sector 1 end (510..512) and sector 2 end (1022..1024)
    rec[usa_off : usa_off + 6] = struct.pack("<HHH", 0xBEEF, 0x0000, 0x0000)
    rec[510:512] = struct.pack("<H", 0xBEEF)
    rec[1022:1024] = struct.pack("<H", 0xBEEF)

    pos = 64
    # $STANDARD_INFORMATION (0x10): created at year ~2015
    si_body = struct.pack("<Q", 130645440000000000) + b"\x00" * 24
    struct.pack_into("<IIBBH", rec, pos, 0x10, 56, 0, 0, 0)
    struct.pack_into("<H", rec, pos + 20, 24)
    rec[pos + 24 : pos + 24 + len(si_body)] = si_body
    pos += 56

    # $FILE_NAME (0x30): created at year ~2024 (>1 day delta => timestomp_suspect!)
    fn_name = "dropper.exe".encode("utf-16-le")
    fn_body = b"\x00" * 8 + struct.pack("<Q", 133500000000000000) + b"\x00" * 48 + bytes([len("dropper.exe"), 0]) + fn_name
    fn_alen = (24 + len(fn_body) + 7) & ~7
    struct.pack_into("<IIBBH", rec, pos, 0x30, fn_alen, 0, 0, 0)
    struct.pack_into("<H", rec, pos + 20, 24)
    rec[pos + 24 : pos + 24 + len(fn_body)] = fn_body
    pos += fn_alen

    # $DATA ADS "Zone.Identifier"
    ads_n = "Zone.Identifier".encode("utf-16-le")
    ads_alen = (24 + len(ads_n) + 16 + 7) & ~7
    struct.pack_into("<IIBBH", rec, pos, 0x80, ads_alen, 0, len("Zone.Identifier"), 24)
    struct.pack_into("<IH", rec, pos + 16, 39, 24 + len(ads_n))
    rec[pos + 24 : pos + 24 + len(ads_n)] = ads_n
    pos += ads_alen
    struct.pack_into("<I", rec, pos, 0xFFFFFFFF)

    mft_p = tmp_path / "mft.bin"
    mft_p.write_bytes(bytes(rec))
    env = inspect_ntfs_metadata(mft_p)
    r0 = env["facets"]["ntfs_mft_records"]["data"][0]
    assert r0["filenames"] == ["dropper.exe"]
    assert r0["timestomp_suspect"] is True
    assert r0["alternate_data_streams"] == [{"name": "Zone.Identifier", "size": 39}]

    # Malformed fixup check
    bad = bytearray(rec)
    bad[510:512] = b"\x00\x00"
    bad_p = tmp_path / "bad_mft.bin"
    bad_p.write_bytes(bytes(bad))
    with pytest.raises(TargetFailure) as exc:
        inspect_ntfs_metadata(bad_p)
    assert exc.value.failure_kind == "malformed"

    runner = CliRunner()
    res = runner.invoke(cli, ["ntfs", str(mft_p)])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["artifact"]["detected_kind"] == "ntfs-mft"


def test_k8s_audit_auditd_systemd_journal_and_utmp(tmp_path: Path) -> None:
    # 1. Kubernetes audit log (grouped by auditID + secret redaction)
    k8s_p = tmp_path / "k8s-audit.jsonl"
    k8s_p.write_text(
        "\n".join([
            json.dumps({"auditID": "a-1", "stage": "RequestReceived", "verb": "get", "requestURI": "/api/v1/secrets?token=ghp_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", "user": {"username": "alice"}, "objectRef": {"resource": "secrets", "namespace": "prod"}}),
            json.dumps({"auditID": "a-1", "stage": "ResponseComplete", "verb": "get", "responseStatus": {"code": 200}}),
        ]),
        encoding="utf-8",
    )
    kenv = inspect_audit_log(k8s_p)
    assert "ghp_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA" not in json.dumps(kenv)
    assert kenv["facets"]["k8s_audit_summary"]["data"]["unique_audit_ids"] == 1
    assert len(kenv["facets"]["k8s_audit_requests"]["data"][0]["stages"]) == 2
    assert triage_target(k8s_p)["artifact"]["detected_kind"] == "kubernetes-audit-log"

    # 2. auditd with hex proctitle
    pt_hex = b"/usr/bin/curl\x00https://example.test\x00".hex()
    aud_p = tmp_path / "audit.log"
    aud_p.write_text(f"type=PROCTITLE msg=audit(1700000000.123:42): proctitle={pt_hex}\n", encoding="utf-8")
    aenv = inspect_audit_log(aud_p)
    assert aenv["facets"]["auditd_records"]["data"][0]["proctitle"] == "/usr/bin/curl https://example.test"

    # 3. systemd journal binary header + 1 data object
    hdr = bytearray(224)
    hdr[0:8] = b"LPKSHHRH"
    struct.pack_into("<II", hdr, 8, 1, 0)
    hdr[16] = 2  # archived
    struct.pack_into("<QQ", hdr, 88, 224, 24)
    obj = struct.pack("<BB6xQ", 1, 0, 24) + b"\x00" * 8
    j_p = tmp_path / "system.journal"
    j_p.write_bytes(bytes(hdr) + obj)
    jenv = inspect_audit_log(j_p)
    assert jenv["facets"]["systemd_journal_header"]["data"]["state"] == "archived"
    assert jenv["facets"]["systemd_journal_header"]["data"]["object_type_counts"]["data"] == 1
    assert triage_target(j_p)["artifact"]["detected_kind"] == "systemd-journal"

    # 4. utmp glibc-time32 (384 bytes)
    ut = bytearray(384)
    struct.pack_into("<hi", ut, 0, 7, 1234)  # USER_PROCESS, pid=1234
    ut[8:13] = b"pts/0"
    ut[44:49] = b"alice"
    struct.pack_into("<iii", ut, 336, 99, 1700000000, 0)
    u_p = tmp_path / "utmp"
    u_p.write_bytes(bytes(ut))
    uenv = inspect_audit_log(u_p, fmt="utmp", profile="glibc-time32")
    assert uenv["facets"]["utmp_records"]["data"][0]["user"] == "alice"
    assert uenv["facets"]["utmp_records"]["data"][0]["type_name"] == "USER_PROCESS"

    res = CliRunner().invoke(cli, ["audit-log", str(u_p), "--format", "utmp"])
    assert res.exit_code == 0 and json.loads(res.output)["artifact"]["detected_kind"] == "utmp-records"
