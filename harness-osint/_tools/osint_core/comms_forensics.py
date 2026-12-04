"""Passive RFC 5322 email header forensics & RFC 4880 ASCII-armored PGP public key parser."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
from email.parser import BytesHeaderParser
import hashlib
import ipaddress
from pathlib import Path
import re
from typing import Any

from .envelope import (
    CoverageDeclaration,
    build_envelope,
    make_artifact,
    make_facet,
    make_signature,
    make_source_provenance,
    sha256_hex,
)
from .io_guard import Budgets, TargetFailure, bounded_read_bytes, redact_sensitive_text

PLUGIN = "osint_core.comms_forensics"

_IPV4_RX = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d\d?)\.){3}(?:25[0-5]|2[0-4]\d|1?\d\d?)\b")
_EMAIL_RX = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,16}")
_AUTH_RES_RX = re.compile(r"\b(spf|dkim|dmarc)=([a-z0-9_-]+)", re.IGNORECASE)
_PGP_ARMOR_RX = re.compile(
    r"-----BEGIN PGP PUBLIC KEY BLOCK-----\s*(?:[^\n:]+:[^\n]*\n)*\s*\n([A-Za-z0-9+/=\s]+?)(?:\n=[A-Za-z0-9+/=]{4})?\s*-----END PGP PUBLIC KEY BLOCK-----"
)
_PGP_ALGOS: dict[int, str] = {1: "RSA", 2: "RSA-E", 3: "RSA-S", 17: "DSA", 18: "ECDH", 19: "ECDSA", 22: "EdDSA"}


def _scrub_addr_field(val: str | None, *, redact_pii: bool) -> str | None:
    if not val:
        return None
    clean, _ = redact_sensitive_text(val.strip())
    if not redact_pii:
        return clean
    return _EMAIL_RX.sub(lambda m: f"<REDACTED>@{m.group(0).split('@', 1)[1].lower()}", clean)


def inspect_eml_headers(
    path: str | Path,
    *,
    redact_pii: bool = True,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse RFC 5322 headers only (no attachment decoding or HTML body execution) to trace Received hops."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="eml-headers")
    msg = BytesHeaderParser().parsebytes(raw, headersonly=True)

    received_raw = list(msg.get_all("Received") or [])
    if not received_raw and not msg.get("From") and not msg.get("Message-ID"):
        raise TargetFailure("malformed", "File does not contain valid RFC 5322 email headers", operation="eml-headers", path=p)

    # Reverse Received headers so index 0 is the earliest/originating hop
    hops: list[dict[str, Any]] = []
    public_ips: set[str] = set()
    hop_hosts: set[str] = set()
    for idx, hdr in enumerate(reversed(received_raw[: b.max_records])):
        flat = " ".join(str(hdr).split())
        ips = sorted(set(_IPV4_RX.findall(flat)))
        pub = []
        for ip_s in ips:
            ip_obj = ipaddress.IPv4Address(ip_s)
            if ip_obj.is_global and not (ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local):
                pub.append(ip_s)
                public_ips.add(ip_s)
        m_from = re.search(r"\bfrom\s+([A-Za-z0-9._-]+)", flat, re.IGNORECASE)
        m_by = re.search(r"\bby\s+([A-Za-z0-9._-]+)", flat, re.IGNORECASE)
        if m_from:
            hop_hosts.add(m_from.group(1).lower())
        if m_by:
            hop_hosts.add(m_by.group(1).lower())
        hops.append({
            "hop_index": idx,
            "from_host": m_from.group(1) if m_from else None,
            "by_host": m_by.group(1) if m_by else None,
            "public_ips": pub,
            "all_ips": ips,
            "raw_redacted": _scrub_addr_field(flat[:300], redact_pii=redact_pii),
        })

    auth_verdicts: dict[str, str] = {}
    for auth_hdr in msg.get_all("Authentication-Results") or []:
        for mech, res in _AUTH_RES_RX.findall(str(auth_hdr)):
            auth_verdicts[mech.lower()] = res.lower()

    msg_id = str(msg.get("Message-ID") or "").strip() or None
    msg_id_host = msg_id.strip("<>").split("@", 1)[1].lower() if (msg_id and "@" in msg_id) else None
    if msg_id_host:
        hop_hosts.add(msg_id_host)

    data = {
        "from": _scrub_addr_field(msg.get("From"), redact_pii=redact_pii),
        "to": _scrub_addr_field(msg.get("To"), redact_pii=redact_pii),
        "reply_to": _scrub_addr_field(msg.get("Reply-To"), redact_pii=redact_pii),
        "date": msg.get("Date"),
        "subject": msg.get("Subject"),
        "message_id": msg_id,
        "message_id_host": msg_id_host,
        "x_mailer": msg.get("X-Mailer") or msg.get("User-Agent"),
        "auth_results": auth_verdicts,
        "hop_count": len(hops),
        "hops": hops,
        "public_hop_ips": sorted(public_ips),
        "hop_hosts": sorted(hop_hosts),
        "pii_redacted": redact_pii,
    }
    facets = {"email_headers": make_facet("email_headers", data, coverage=CoverageDeclaration.complete(scope="headers"), item_count=len(hops))}
    sigs = [make_signature("email_hop_ip", ip, {}) for ip in sorted(public_ips)[:16]]
    if msg_id_host:
        sigs.append(make_signature("message_id_host", msg_id_host, {}))
    art = make_artifact(str(p), sha256_hex(raw), len(raw), "osint_eml_headers", f"EML headers ({len(hops)} hops)")
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="comms_eml_headers", plugin=PLUGIN, source_provenance=make_source_provenance(), budgets=b)


def _decode_pgp_packet_header(buf: bytes, pos: int) -> tuple[int, bytes, int]:
    if pos >= len(buf):
        raise TargetFailure("truncated", "truncated PGP packet", format="pgp")
    ptag = buf[pos]
    pos += 1
    if not (ptag & 0x80):
        raise TargetFailure("malformed", "invalid PGP packet header bit 7", format="pgp")
    if ptag & 0x40:  # New format
        tag = ptag & 0x3F
        if pos >= len(buf):
            raise TargetFailure("truncated", "truncated PGP new-format length", format="pgp")
        first = buf[pos]
        pos += 1
        if first < 192:
            plen = first
        elif first < 224:
            if pos >= len(buf):
                raise TargetFailure("truncated", "truncated 2-byte PGP length", format="pgp")
            plen = ((first - 192) << 8) + buf[pos] + 192
            pos += 1
        elif first == 255:
            if pos + 4 > len(buf):
                raise TargetFailure("truncated", "truncated 5-byte PGP length", format="pgp")
            plen = int.from_bytes(buf[pos : pos + 4], "big")
            pos += 4
        else:
            raise TargetFailure("unsupported", "partial-body OpenPGP packet length unsupported", format="pgp")
    else:  # Old format
        tag = (ptag >> 2) & 0x0F
        ltype = ptag & 0x03
        lbytes = {0: 1, 1: 2, 2: 4}.get(ltype)
        if lbytes is None:
            raise TargetFailure("malformed", "indeterminate OpenPGP old-format packet unsupported", format="pgp")
        if pos + lbytes > len(buf):
            raise TargetFailure("truncated", "truncated PGP old-format length", format="pgp")
        plen = int.from_bytes(buf[pos : pos + lbytes], "big")
        pos += lbytes
    if pos + plen > len(buf):
        raise TargetFailure("truncated", "PGP packet body overflows block", format="pgp")
    return tag, buf[pos : pos + plen], pos + plen


def inspect_pgp_key(
    path_or_file: str | Path,
    *,
    redact_pii: bool = False,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Decode an RFC 4880 ASCII-armored PGP Public Key block cleanly (fingerprint, Key ID, User IDs)."""
    b = budgets or Budgets()
    p = Path(path_or_file)
    raw = bounded_read_bytes(p, b.max_bytes, operation="pgp-key")
    text = raw.decode("utf-8", errors="replace")
    m = _PGP_ARMOR_RX.search(text)
    if not m:
        raise TargetFailure("unrecognized", "missing PGP PUBLIC KEY BLOCK armor", operation="pgp-key", path=p)

    b64 = "".join(m.group(1).split())
    try:
        pkt_bytes = base64.b64decode(b64, validate=True)
    except ValueError as exc:
        raise TargetFailure("malformed", f"corrupt base64 in PGP armor: {exc}", operation="pgp-key", path=p) from exc

    pos = 0
    primary_fpr: str | None = None
    key_id: str | None = None
    created_utc: str | None = None
    algorithm: str | None = None
    user_ids: list[str] = []
    subkey_count = 0

    while pos < len(pkt_bytes):
        tag, body, pos = _decode_pgp_packet_header(pkt_bytes, pos)
        if tag == 6 and len(body) >= 6:  # Public-Key Packet
            ver = body[0]
            ts = int.from_bytes(body[1:5], "big")
            created_utc = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            algorithm = _PGP_ALGOS.get(body[5], f"ALG_{body[5]}")
            if ver == 4:
                h_in = b"\x99" + len(body).to_bytes(2, "big") + body
                primary_fpr = hashlib.sha1(h_in).hexdigest().upper()
                key_id = primary_fpr[-16:]
        elif tag == 14:  # Public-Subkey
            subkey_count += 1
        elif tag == 13:  # User ID
            uid = body.decode("utf-8", errors="replace")
            if redact_pii:
                uid = _EMAIL_RX.sub(lambda em: f"<REDACTED>@{em.group(0).split('@', 1)[1].lower()}", uid)
            user_ids.append(uid)

    if primary_fpr is None:
        raise TargetFailure("malformed", "PGP armor contained no v4 Public-Key packet", operation="pgp-key", path=p)

    data = {
        "fingerprint": primary_fpr,
        "key_id": key_id,
        "algorithm": algorithm,
        "created_utc": created_utc,
        "user_ids": user_ids,
        "subkey_count": subkey_count,
    }
    facets = {"pgp_public_key": make_facet("pgp_public_key", data, coverage=CoverageDeclaration.complete(scope="records"), item_count=len(user_ids) + 1)}
    sigs = [make_signature("pgp_fingerprint", primary_fpr, {"key_id": str(key_id), "algorithm": str(algorithm or "")})]
    art = make_artifact(str(p), sha256_hex(raw), len(raw), "osint_pgp_key", f"PGP v4 key {key_id}")
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="comms_pgp_key", plugin=PLUGIN, source_provenance=make_source_provenance(), budgets=b)
