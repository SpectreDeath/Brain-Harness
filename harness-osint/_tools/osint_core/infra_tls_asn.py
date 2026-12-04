"""Passive ASN/BGP/PTR lookups and pure-Python stdlib X.509 DER/PEM/TLS certificate inspection."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import socket
import ssl
from typing import Any
from urllib.parse import quote

from .envelope import (
    CoverageDeclaration,
    build_envelope,
    make_artifact,
    make_facet,
    make_signature,
    make_source_provenance,
    sha256_hex,
)
from .io_guard import (
    Budgets,
    TargetFailure,
    bounded_http_get,
    bounded_read_bytes,
    validate_public_http_url,
)

PLUGIN = "osint_core.infra_tls_asn"

_PEM_CERT_RX = re.compile(r"-----BEGIN CERTIFICATE-----\s*([A-Za-z0-9+/=\s]+?)\s*-----END CERTIFICATE-----")

_OID_NAMES: dict[tuple[int, ...], str] = {
    (2, 5, 4, 3): "CN",
    (2, 5, 4, 6): "C",
    (2, 5, 4, 7): "L",
    (2, 5, 4, 8): "ST",
    (2, 5, 4, 10): "O",
    (2, 5, 4, 11): "OU",
    (2, 5, 29, 17): "subjectAltName",
    (2, 5, 29, 19): "basicConstraints",
}


def _read_tlv(data: bytes, pos: int) -> tuple[int, bytes, int]:
    if pos >= len(data):
        raise TargetFailure("truncated", "truncated ASN.1 DER TLV", format="x509")
    tag = data[pos]
    pos += 1
    if (tag & 0x1F) == 0x1F:
        while pos < len(data) and (data[pos] & 0x80):
            pos += 1
        pos += 1
    if pos >= len(data):
        raise TargetFailure("truncated", "truncated ASN.1 DER length", format="x509")
    first = data[pos]
    pos += 1
    if first < 0x80:
        length = first
    else:
        nbytes = first & 0x7F
        if nbytes == 0 or pos + nbytes > len(data):
            raise TargetFailure("malformed", "invalid/indefinite ASN.1 DER length", format="x509")
        length = int.from_bytes(data[pos : pos + nbytes], "big")
        pos += nbytes
    if pos + length > len(data):
        raise TargetFailure("truncated", "ASN.1 DER value overflows certificate bounds", format="x509")
    return tag, data[pos : pos + length], pos + length


def _iter_tlvs(data: bytes) -> list[tuple[int, bytes]]:
    out: list[tuple[int, bytes]] = []
    pos = 0
    while pos < len(data):
        tag, val, pos = _read_tlv(data, pos)
        out.append((tag, val))
    return out


def _decode_oid(raw: bytes) -> tuple[int, ...]:
    if not raw:
        return ()
    arcs = [raw[0] // 40, raw[0] % 40]
    val = 0
    for b in raw[1:]:
        val = (val << 7) | (b & 0x7F)
        if not (b & 0x80):
            arcs.append(val)
            val = 0
    return tuple(arcs)


def _decode_name(seq_bytes: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    for tag, rdn in _iter_tlvs(seq_bytes):
        if tag != 0x31:
            continue
        for atag, atv in _iter_tlvs(rdn):
            if atag != 0x30:
                continue
            parts = _iter_tlvs(atv)
            if len(parts) >= 2 and parts[0][0] == 0x06:
                oid = _decode_oid(parts[0][1])
                key = _OID_NAMES.get(oid, ".".join(map(str, oid)))
                out[key] = parts[1][1].decode("utf-8", errors="replace")
    return out


def _decode_der_time(tag: int, raw: bytes) -> str:
    txt = raw.decode("ascii", errors="replace").rstrip("Z")
    fmt = "%y%m%d%H%M%S" if tag == 0x17 else "%Y%m%d%H%M%S"
    try:
        dt = datetime.strptime(txt[: (12 if tag == 0x17 else 14)], fmt).replace(tzinfo=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return raw.decode("ascii", errors="replace")


def _parse_san_ext(ext_val: bytes) -> list[str]:
    sans: list[str] = []
    tag, seq, _ = _read_tlv(ext_val, 0)
    if tag != 0x30:
        return sans
    for etag, eval_b in _iter_tlvs(seq):
        if etag == 0x82:  # dNSName
            sans.append(eval_b.decode("utf-8", errors="replace"))
        elif etag == 0x87 and len(eval_b) in (4, 16):  # iPAddress
            import ipaddress
            sans.append(str(ipaddress.ip_address(eval_b)))
    return sans


def parse_x509_der(der: bytes) -> dict[str, Any]:
    """Decode essential OSINT fields from a DER X.509 certificate purely via Python stdlib."""
    tag, cert_seq, _ = _read_tlv(der, 0)
    if tag != 0x30:
        raise TargetFailure("malformed", "expected outer ASN.1 SEQUENCE for X.509 certificate", format="x509")
    top = _iter_tlvs(cert_seq)
    if not top or top[0][0] != 0x30:
        raise TargetFailure("malformed", "missing TBSCertificate SEQUENCE", format="x509")
    tbs_items = _iter_tlvs(top[0][1])
    idx = 0
    version = 1
    if tbs_items and tbs_items[0][0] == 0xA0:
        v_tag, v_raw, _ = _read_tlv(tbs_items[0][1], 0)
        if v_tag == 0x02 and v_raw:
            version = v_raw[0] + 1
        idx = 1
    if len(tbs_items) < idx + 6:
        raise TargetFailure("malformed", "incomplete TBSCertificate structure", format="x509")

    serial_hex = tbs_items[idx][1].hex()
    issuer = _decode_name(tbs_items[idx + 2][1])
    validity_items = _iter_tlvs(tbs_items[idx + 3][1])
    not_before = _decode_der_time(validity_items[0][0], validity_items[0][1]) if len(validity_items) >= 1 else None
    not_after = _decode_der_time(validity_items[1][0], validity_items[1][1]) if len(validity_items) >= 2 else None
    subject = _decode_name(tbs_items[idx + 4][1])

    sans: list[str] = []
    is_ca: bool | None = None
    for ftag, fval in tbs_items[idx + 6 :]:
        if ftag != 0xA3:
            continue
        ext_tag, ext_seq, _ = _read_tlv(fval, 0)
        if ext_tag != 0x30:
            continue
        for etag, eval_raw in _iter_tlvs(ext_seq):
            if etag != 0x30:
                continue
            eparts = _iter_tlvs(eval_raw)
            if not eparts or eparts[0][0] != 0x06:
                continue
            oid_name = _OID_NAMES.get(_decode_oid(eparts[0][1]), "")
            octets = next((pv for pt, pv in eparts[1:] if pt == 0x04), b"")
            if oid_name == "subjectAltName" and octets:
                sans.extend(_parse_san_ext(octets))
            elif oid_name == "basicConstraints" and octets:
                btag, bseq, _ = _read_tlv(octets, 0)
                if btag == 0x30:
                    bitems = _iter_tlvs(bseq)
                    is_ca = bool(bitems and bitems[0][0] == 0x01 and bitems[0][1] != b"\x00")

    return {
        "version": version,
        "serial_hex": serial_hex,
        "sha256_fingerprint": hashlib.sha256(der).hexdigest(),
        "subject": subject,
        "issuer": issuer,
        "not_before": not_before,
        "not_after": not_after,
        "subject_alt_names": sans,
        "is_ca": is_ca,
    }


def inspect_tls_cert(
    target_or_path: str | Path,
    *,
    port: int = 443,
    live: bool = False,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Inspect offline PEM/DER X.509 certificate(s) or perform a passive TLS handshake when ``live=True``."""
    b = budgets or Budgets()
    certs: list[dict[str, Any]] = []
    raw = b""
    tls_protocol: str | None = None

    if not live:
        p = Path(target_or_path)
        raw = bounded_read_bytes(p, b.max_bytes, operation="tls-cert")
        prov = make_source_provenance(source_mode="offline_capture")
        text = raw.decode("utf-8", errors="replace")
        pem_blocks = _PEM_CERT_RX.findall(text)
        if pem_blocks:
            for blk in pem_blocks[:16]:
                try:
                    der = base64.b64decode("".join(blk.split()), validate=True)
                except ValueError as exc:
                    raise TargetFailure("malformed", f"invalid base64 in PEM cert: {exc}", format="pem") from exc
                certs.append(parse_x509_der(der))
        else:
            certs.append(parse_x509_der(raw))
    else:
        host = validate_public_http_url(f"https://{str(target_or_path).strip()}:{port}/", operation="tls-cert")
        ctx = ssl.create_default_context()
        try:
            with socket.create_connection((host, port), timeout=b.timeout_seconds) as sock:
                with ctx.wrap_socket(sock, server_hostname=host) as ssock:
                    der = ssock.getpeercert(binary_form=True)
                    tls_protocol = ssock.version()
                    if der:
                        raw = der
                        certs.append(parse_x509_der(der))
        except (OSError, ssl.SSLError) as exc:
            raise TargetFailure("io", f"TLS handshake failed for {host}:{port}: {exc}", operation="tls-cert", transient=True) from exc
        prov = make_source_provenance(source_mode="live", source_url=f"https://{host}:{port}/")

    lead = certs[0] if certs else {}
    sans = sorted({san for c in certs for san in c.get("subject_alt_names") or []})
    facets = {
        "tls_certificate": make_facet(
            "tls_certificate",
            {
                "certificate_count": len(certs),
                "tls_protocol": tls_protocol,
                "leaf": lead,
                "certificates": certs,
                "all_sans": sans,
            },
            coverage=CoverageDeclaration.complete(scope="records"),
            item_count=len(certs),
        )
    }
    sigs = [make_signature("cert_sha256", str(lead.get("sha256_fingerprint") or ""), {"cn": (lead.get("subject") or {}).get("CN")})]
    for san in sans[:32]:
        sigs.append(make_signature("cert_san", san, {}))

    artifact = make_artifact(str(target_or_path), sha256_hex(raw), len(raw), "osint_tls_cert", f"X.509 Certificate ({len(certs)} cert(s))", mime_type="application/pkix-cert")
    return build_envelope(artifact=artifact, facets=facets, signatures=sigs, tool="infra_tls_cert", plugin=PLUGIN, source_provenance=prov, budgets=b)


def inspect_asn_bgp(
    target_or_path: str | Path,
    *,
    live: bool = False,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse offline RIPEstat/BGP JSON or query public RIPEstat network-info/PTR endpoints when ``live=True``."""
    b = budgets or Budgets()
    t_str = str(target_or_path).strip()
    ptr_hosts: list[str] = []

    if not live:
        p = Path(target_or_path)
        if p.exists() and p.is_file():
            raw = bounded_read_bytes(p, b.max_bytes, operation="asn")
        elif t_str.startswith("{"):
            raw = t_str.encode("utf-8")
        else:
            raise TargetFailure("selection", f"Offline ASN JSON {target_or_path!r} missing (pass --live to query stat.ripe.net)", operation="asn", path=p)
        prov = make_source_provenance(source_mode="offline_capture")
    else:
        live_url = f"https://stat.ripe.net/data/network-info/data.json?resource={quote(t_str)}"
        resp = bounded_http_get(live_url, budgets=b, operation="asn")
        raw = resp["body"]
        prov = make_source_provenance(
            source_mode="cached" if resp.get("cached") else "live",
            source_url=resp["url"],
            fetched_at_utc=resp["fetched_at_utc"],
            ttl_seconds=b.cache_ttl_seconds,
        )
        try:
            ptr_resp = bounded_http_get(f"https://stat.ripe.net/data/reverse-dns-ip/data.json?resource={quote(t_str)}", budgets=b, operation="asn-ptr")
            ptr_doc = json.loads(ptr_resp["body"].decode("utf-8", errors="replace"))
            ptr_hosts = [str(r) for r in ((ptr_doc.get("data") or {}).get("result") or [])]
        except (TargetFailure, json.JSONDecodeError):
            ptr_hosts = []

    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"invalid ASN/BGP JSON: {exc}", operation="asn", format="asn-json") from exc
    if not isinstance(doc, dict):
        raise TargetFailure("malformed", "ASN JSON must be an object", operation="asn", format="asn-json")

    inner = doc.get("data") if isinstance(doc.get("data"), dict) else doc
    asns = [str(a) for a in (inner.get("asns") or ([inner["asn"]] if inner.get("asn") else []))]
    prefix = inner.get("prefix")
    holder = inner.get("holder") or inner.get("as_name") or inner.get("org")
    country = inner.get("country")
    if not ptr_hosts and isinstance(inner.get("ptr_records"), list):
        ptr_hosts = [str(x) for x in inner["ptr_records"]]

    data = {
        "resource": inner.get("resource") or t_str,
        "asns": asns,
        "prefix": prefix,
        "holder": holder,
        "country": country,
        "ptr_records": ptr_hosts,
    }
    facets = {"asn_bgp": make_facet("asn_bgp", data, coverage=CoverageDeclaration.complete(scope="records"), item_count=len(asns) + (1 if prefix else 0))}
    sigs = [make_signature("asn", a, {"prefix": str(prefix or ""), "holder": str(holder or "")}) for a in asns[:16]]
    artifact = make_artifact(str(target_or_path), sha256_hex(raw), len(raw), "osint_asn_bgp", f"ASN/BGP {prefix or t_str} ({','.join(asns) or 'none'})")
    return build_envelope(artifact=artifact, facets=facets, signatures=sigs, tool="infra_asn_bgp", plugin=PLUGIN, source_provenance=prov, budgets=b)
