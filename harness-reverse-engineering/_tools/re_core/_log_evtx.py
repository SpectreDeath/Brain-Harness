"""Passive Windows Event Log (.evtx) ElfFile/ElfChnk & BXml record reader."""

from __future__ import annotations

from datetime import datetime, timezone
import re
import struct
import zlib
from typing import Any

from ._pkg_archives import _EXPOSURE_RULES, _redact
from .envelope import CoverageDeclaration, make_facet, make_signature
from .io_guard import TargetFailure

_FILETIME_EPOCH_DIFF = 116444736000000000
_UTF16_TXT_RE = re.compile(rb"(?:[\x20-\x7e]\x00){3,128}")


def _filetime_to_iso(ft: int) -> str | None:
    if ft <= _FILETIME_EPOCH_DIFF:
        return None
    secs = (ft - _FILETIME_EPOCH_DIFF) / 10_000_000
    try:
        return datetime.fromtimestamp(secs, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None


def _scrub(text: str) -> str:
    raw = text.encode("utf-8", errors="replace")
    for rule_id, rx in _EXPOSURE_RULES:
        raw = rx.sub(lambda m: f"[REDACTED:{rule_id}:{_redact(m.group(0))}]".encode("utf-8"), raw)
    return raw.decode("utf-8", errors="replace")


def inspect_evtx_bytes(
    data: bytes,
    *,
    max_records: int = 10_000,
    offset: int = 0,
    limit: int | None = None,
) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Inspect .evtx file header, chunk CRCs, and paged BXml events.

    Walks every chunk/record to report exact ``page.total``; caller-selected paging
    keeps ``coverage`` tied strictly to parse/CRC loss (#15636).
    """
    if len(data) < 4096 or data[:8] != b"ElfFile\x00":
        raise TargetFailure("unrecognized", "Expected ElfFile\\x00 EVTX file header", format="evtx")
    if offset < 0 or (limit is not None and limit <= 0):
        raise TargetFailure("selection", "offset must be >= 0 and limit > 0", format="evtx")
    page_limit = min(limit if limit is not None else max_records, max_records)

    first_chunk, cur_chunk, next_rec_id, hdr_sz, minor, major, hdr_blk_sz, chunk_cnt = struct.unpack_from("<QQQHHHHH", data, 8)
    flags, checksum = struct.unpack_from("<II", data, 120)
    hdr_crc_valid = (zlib.crc32(data[:120]) & 0xFFFFFFFF) == checksum

    events: list[dict[str, Any]] = []
    chunks_summary: list[dict[str, Any]] = []
    pos = hdr_blk_sz if hdr_blk_sz >= 4096 else 4096
    parse_loss = False
    total_events = 0

    while pos + 512 <= len(data):
        if data[pos : pos + 8] != b"ElfChnk\x00":
            pos += 65536
            continue
        f_rec, l_rec, f_ev, l_ev, hdr_ev_sz, last_ev_off, free_off, ev_crc = struct.unpack_from("<QQQQIIII", data, pos + 8)
        chk_crc = struct.unpack_from("<I", data, pos + 124)[0]
        chunk_end = min(len(data), pos + 65536)
        chunk_hdr_crc_valid = (zlib.crc32(data[pos : pos + 120] + data[pos + 128 : pos + 512]) & 0xFFFFFFFF) == chk_crc
        if not chunk_hdr_crc_valid:
            parse_loss = True
        chunks_summary.append({
            "offset": pos,
            "first_record_id": f_rec,
            "last_record_id": l_rec,
            "chunk_crc_valid": chunk_hdr_crc_valid,
        })

        epos = pos + max(512, hdr_ev_sz)
        lim = min(chunk_end, pos + free_off) if free_off >= 512 else chunk_end
        while epos + 24 <= lim:
            sig, r_len = struct.unpack_from("<II", data, epos)
            if sig != 0x00002A2A or r_len < 28 or epos + r_len > lim:
                parse_loss = True
                break
            if offset <= total_events < offset + page_limit:
                rec_id, written_ft = struct.unpack_from("<QQ", data, epos + 8)
                bxml = data[epos + 24 : epos + r_len - 4]
                tokens = []
                for m in _UTF16_TXT_RE.finditer(bxml[:4096]):
                    s = _scrub(m.group(0).decode("utf-16-le", errors="ignore"))
                    if s not in tokens:
                        tokens.append(s)
                    if len(tokens) >= 16:
                        break
                events.append({
                    "record_id": rec_id,
                    "timestamp": _filetime_to_iso(written_ft),
                    "size": r_len,
                    "bxml_tokens": tokens,
                })
            total_events += 1
            epos += r_len
        pos += 65536

    next_offset = (offset + len(events)) if (offset + len(events)) < total_events else None
    page_meta = {
        "offset": offset,
        "limit": page_limit,
        "returned": len(events),
        "total": total_events,
        "next_offset": next_offset,
    }
    cov = CoverageDeclaration.partial(scope="container-entries") if parse_loss else CoverageDeclaration.complete(scope="container-entries")
    hdr = {
        "version": f"{major}.{minor}",
        "declared_chunk_count": chunk_cnt,
        "header_crc_valid": hdr_crc_valid,
        "next_record_id": next_rec_id,
        "flags": f"0x{flags:08x}",
        "chunks_examined": len(chunks_summary),
        "event_count": len(events),
        "total_events": total_events,
        "page": page_meta,
    }
    facets = [
        make_facet("evtx_header", hdr),
        make_facet("evtx_chunks", chunks_summary, item_count=len(chunks_summary)),
        make_facet("evtx_events", events, coverage=cov, item_count=len(events)),
    ]
    return "evtx-log", f"Windows EVTX v{major}.{minor} ({total_events} events, returned {len(events)})", facets, [make_signature("format", "evtx", {"events": total_events})]
