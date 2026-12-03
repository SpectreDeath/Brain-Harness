"""Passive PCAP/PCAPNG static dissector (Ethernet/IPv4/IPv6/TCP/UDP, DNS, TLS SNI/JA3, redacted HTTP)."""

from __future__ import annotations

import hashlib
import ipaddress
import re
import struct
from typing import Any

from ._pkg_archives import _EXPOSURE_RULES, _redact
from .envelope import CoverageDeclaration, make_facet, make_signature
from .io_guard import TargetFailure

_GREASE = frozenset({
    0x0A0A, 0x1A1A, 0x2A2A, 0x3A3A, 0x4A4A, 0x5A5A, 0x6A6A, 0x7A7A,
    0x8A8A, 0x9A9A, 0xAAAA, 0xBABA, 0xCACA, 0xDADA, 0xEAEA, 0xFAFA,
})
_HTTP_REQ_RE = re.compile(rb"^(GET|POST|PUT|DELETE|HEAD|OPTIONS|PATCH)\s+([^\r\n ]+)\s+HTTP/")
_HTTP_HOST_RE = re.compile(rb"(?im)^Host:\s*([^\r\n]+)")


def _scrub_str(text: str) -> str:
    raw = text.encode("utf-8", errors="replace")
    for rule_id, rx in _EXPOSURE_RULES:
        raw = rx.sub(lambda m: f"[REDACTED:{rule_id}:{_redact(m.group(0))}]".encode("utf-8"), raw)
    return raw.decode("utf-8", errors="replace")


def _parse_dns_qname(udp_payload: bytes) -> str | None:
    if len(udp_payload) < 17:
        return None
    flags, qdcount = struct.unpack_from(">HH", udp_payload, 2)
    if qdcount == 0 or (flags & 0x7800) != 0:
        return None
    pos = 12
    labels: list[str] = []
    while pos < len(udp_payload):
        ln = udp_payload[pos]
        pos += 1
        if ln == 0:
            break
        if ln > 63 or pos + ln > len(udp_payload):
            return None
        labels.append(udp_payload[pos : pos + ln].decode("utf-8", errors="replace"))
        pos += ln
    return ".".join(labels) if labels else None


def _parse_tls_client_hello(tcp_payload: bytes) -> dict[str, Any] | None:
    # TLS Record(22) + Version(0x0300..0x0304) + Handshake ClientHello(1)
    if len(tcp_payload) < 43 or tcp_payload[0] != 0x16 or tcp_payload[1] != 0x03 or tcp_payload[5] != 0x01:
        return None
    rec_len = struct.unpack_from(">H", tcp_payload, 3)[0]
    end = min(len(tcp_payload), 5 + rec_len)
    if 43 > end:
        return None
    client_ver = struct.unpack_from(">H", tcp_payload, 9)[0]
    pos = 43
    sid_len = tcp_payload[pos]
    pos += 1 + sid_len
    if pos + 2 > end:
        return None
    cs_len = struct.unpack_from(">H", tcp_payload, pos)[0]
    pos += 2
    if pos + cs_len + 1 > end:
        return None
    ciphers = [c for c in struct.unpack_from(f">{cs_len // 2}H", tcp_payload, pos) if c not in _GREASE]
    pos += cs_len
    comp_len = tcp_payload[pos]
    pos += 1 + comp_len
    if pos + 2 > end:
        return None
    ext_len = struct.unpack_from(">H", tcp_payload, pos)[0]
    pos += 2
    ext_end = min(end, pos + ext_len)

    exts: list[int] = []
    curves: list[int] = []
    ec_pts: list[int] = []
    sni: str | None = None
    alpn: list[str] = []

    while pos + 4 <= ext_end:
        etype, elen = struct.unpack_from(">HH", tcp_payload, pos)
        pos += 4
        if pos + elen > ext_end:
            break
        edata = tcp_payload[pos : pos + elen]
        pos += elen
        if etype not in _GREASE:
            exts.append(etype)
        if etype == 0x0000 and len(edata) >= 5:  # SNI
            slen = struct.unpack_from(">H", edata, 3)[0]
            if 5 + slen <= len(edata):
                sni = edata[5 : 5 + slen].decode("utf-8", errors="replace")
        elif etype == 0x000A and len(edata) >= 2:  # supported_groups
            glen = struct.unpack_from(">H", edata, 0)[0]
            if 2 + glen <= len(edata):
                curves = [g for g in struct.unpack_from(f">{glen // 2}H", edata, 2) if g not in _GREASE]
        elif etype == 0x000B and len(edata) >= 1:  # ec_point_formats
            plen = edata[0]
            ec_pts = list(edata[1 : 1 + plen])
        elif etype == 0x0010 and len(edata) >= 2:  # ALPN
            apos = 2
            while apos < len(edata):
                aln = edata[apos]
                apos += 1
                if apos + aln > len(edata):
                    break
                alpn.append(edata[apos : apos + aln].decode("utf-8", errors="replace"))
                apos += aln

    ja3_str = ",".join([
        str(client_ver),
        "-".join(str(c) for c in ciphers),
        "-".join(str(x) for x in exts),
        "-".join(str(c) for c in curves),
        "-".join(str(p) for p in ec_pts),
    ])
    return {"sni": sni, "alpn": alpn, "ja3_md5": hashlib.md5(ja3_str.encode("ascii")).hexdigest(), "ja3": ja3_str}


def _iter_pcap_packets(data: bytes, max_records: int) -> tuple[str, list[bytes], bool]:
    mag_le = struct.unpack_from("<I", data, 0)[0]
    mag_be = struct.unpack_from(">I", data, 0)[0]
    pkts: list[bytes] = []
    if mag_le in (0xA1B2C3D4, 0xA1B23C4D) or mag_be in (0xA1B2C3D4, 0xA1B23C4D):
        e = "<" if mag_le in (0xA1B2C3D4, 0xA1B23C4D) else ">"
        if len(data) < 24:
            raise TargetFailure("truncated", "PCAP global header < 24 bytes", format="pcap")
        pos = 24
        while pos + 16 <= len(data):
            _ts, _tu, incl_len, _orig_len = struct.unpack_from(e + "IIII", data, pos)
            pos += 16
            if pos + incl_len > len(data):
                break
            pkts.append(data[pos : pos + incl_len])
            pos += incl_len
            if len(pkts) >= max_records:
                return "pcap", pkts, pos < len(data)
        return "pcap", pkts, False

    if mag_le == 0x0A0D0D0A:
        pos = 0
        e = "<"
        while pos + 12 <= len(data):
            btype, blen = struct.unpack_from(e + "II", data, pos)
            if blen < 12 or pos + blen > len(data):
                break
            if btype == 0x00000006 and blen >= 32:  # EPB
                cap_len = struct.unpack_from(e + "I", data, pos + 20)[0]
                if pos + 28 + cap_len <= pos + blen:
                    pkts.append(data[pos + 28 : pos + 28 + cap_len])
                    if len(pkts) >= max_records:
                        return "pcapng", pkts, pos + blen < len(data)
            pos += blen
        return "pcapng", pkts, False

    raise TargetFailure("unrecognized", "Expected PCAP or PCAPNG header magic", format="pcap")


def inspect_pcap_bytes(data: bytes, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Passively dissect PCAP/PCAPNG Ethernet/IP/TCP/UDP metadata, DNS queries, HTTP hosts & TLS SNI/JA3."""
    if len(data) < 24:
        raise TargetFailure("truncated", "Capture file shorter than 24 bytes", format="pcap")
    fmt_name, pkts, truncated = _iter_pcap_packets(data, max_records)
    flows: dict[str, int] = {}
    dns_queries: set[str] = set()
    tls_hellos: list[dict[str, Any]] = []
    http_requests: list[dict[str, Any]] = []

    for pkt in pkts:
        if len(pkt) < 14:
            continue
        eth_type = struct.unpack_from(">H", pkt, 12)[0]
        off = 14
        if eth_type == 0x8100 and len(pkt) >= 18:
            eth_type = struct.unpack_from(">H", pkt, 16)[0]
            off = 18
        if eth_type == 0x0800 and len(pkt) >= off + 20:
            ihl = (pkt[off] & 0x0F) * 4
            proto = pkt[off + 9]
            src_ip = str(ipaddress.IPv4Address(pkt[off + 12 : off + 16]))
            dst_ip = str(ipaddress.IPv4Address(pkt[off + 16 : off + 20]))
            l4_off = off + max(20, ihl)
        elif eth_type == 0x86DD and len(pkt) >= off + 40:
            proto = pkt[off + 6]
            src_ip = str(ipaddress.IPv6Address(pkt[off + 8 : off + 24]))
            dst_ip = str(ipaddress.IPv6Address(pkt[off + 24 : off + 40]))
            l4_off = off + 40
        else:
            continue

        payload = b""
        sport = dport = 0
        p_name = "OTHER"
        if proto == 6 and len(pkt) >= l4_off + 20:
            sport, dport = struct.unpack_from(">HH", pkt, l4_off)
            doff = ((pkt[l4_off + 12] >> 4) & 0xF) * 4
            payload = pkt[l4_off + max(20, doff) :]
            p_name = "TCP"
        elif proto == 17 and len(pkt) >= l4_off + 8:
            sport, dport = struct.unpack_from(">HH", pkt, l4_off)
            payload = pkt[l4_off + 8 :]
            p_name = "UDP"
        fkey = f"{p_name} {src_ip}:{sport} -> {dst_ip}:{dport}"
        flows[fkey] = flows.get(fkey, 0) + 1

        if p_name == "UDP" and 53 in (sport, dport) and payload:
            qn = _parse_dns_qname(payload)
            if qn:
                dns_queries.add(qn)
        elif p_name == "TCP" and payload:
            ch = _parse_tls_client_hello(payload)
            if ch:
                tls_hellos.append({"src": f"{src_ip}:{sport}", "dst": f"{dst_ip}:{dport}", **ch})
            else:
                hm = _HTTP_REQ_RE.match(payload[:512])
                if hm:
                    host_m = _HTTP_HOST_RE.search(payload[:1024])
                    http_requests.append({
                        "method": hm.group(1).decode("ascii", errors="replace"),
                        "host": host_m.group(1).decode("utf-8", errors="replace").strip() if host_m else dst_ip,
                        "path": _scrub_str(hm.group(2).decode("utf-8", errors="replace")),
                    })

    cov = CoverageDeclaration.partial(scope="container-entries") if truncated else CoverageDeclaration.complete(scope="container-entries")
    summary = {
        "format": fmt_name,
        "packets_parsed": len(pkts),
        "unique_flows": len(flows),
        "dns_query_count": len(dns_queries),
        "tls_client_hello_count": len(tls_hellos),
        "http_request_count": len(http_requests),
    }
    facets = [
        make_facet("pcap_summary", summary, coverage=cov),
        make_facet("pcap_flows", flows, item_count=len(flows)),
        make_facet("dns_queries", sorted(dns_queries), item_count=len(dns_queries)),
        make_facet("tls_client_hellos", tls_hellos, item_count=len(tls_hellos)),
        make_facet("http_requests", http_requests, item_count=len(http_requests)),
    ]
    return f"capture-{fmt_name}", f"{fmt_name.upper()} ({len(pkts)} packets, {len(tls_hellos)} TLS hellos)", facets, [make_signature("format", fmt_name, summary)]
