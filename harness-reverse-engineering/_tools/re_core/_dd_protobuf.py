"""Pure-stdlib static Protobuf `FileDescriptorProto` wire scanner (#17287)."""

from __future__ import annotations

import gzip
import re
from typing import Any

from .envelope import CoverageDeclaration, make_facet, make_signature, sha256_hex

_PROTO_NAME_RX = re.compile(rb"[A-Za-z0-9_./-]{1,120}\.proto")
_MAX_DEPTH = 4


def _read_varint(buf: bytes, pos: int) -> tuple[int, int] | None:
    val = 0
    shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7
        if shift > 63:
            return None
    return None


def _parse_fields(buf: bytes, *, depth: int = 0) -> dict[int, list[tuple[int, Any]]] | None:
    if depth > _MAX_DEPTH:
        return None
    pos = 0
    fields: dict[int, list[tuple[int, Any]]] = {}
    while pos < len(buf):
        tag_res = _read_varint(buf, pos)
        if tag_res is None:
            return None
        tag, pos = tag_res
        if tag == 0:
            return None
        fnum = tag >> 3
        wtype = tag & 0x07
        if wtype == 0:
            vres = _read_varint(buf, pos)
            if vres is None:
                return None
            val, pos = vres
            fields.setdefault(fnum, []).append((wtype, val))
        elif wtype == 1:
            if pos + 8 > len(buf):
                return None
            fields.setdefault(fnum, []).append((wtype, int.from_bytes(buf[pos : pos + 8], "little")))
            pos += 8
        elif wtype == 2:
            lres = _read_varint(buf, pos)
            if lres is None:
                return None
            length, pos = lres
            if length < 0 or pos + length > len(buf):
                return None
            fields.setdefault(fnum, []).append((wtype, buf[pos : pos + length]))
            pos += length
        elif wtype == 5:
            if pos + 4 > len(buf):
                return None
            fields.setdefault(fnum, []).append((wtype, int.from_bytes(buf[pos : pos + 4], "little")))
            pos += 4
        else:
            return None
    return fields if pos == len(buf) else None


def _decode_str(raw: Any) -> str | None:
    if not isinstance(raw, (bytes, bytearray)):
        return None
    try:
        txt = bytes(raw).decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return None
    if not txt or any(ord(c) < 0x20 for c in txt):
        return None
    return txt


def parse_file_descriptor_proto(blob: bytes) -> dict[str, Any] | None:
    """Validate and decode a `google.protobuf.FileDescriptorProto` serialized message."""
    fields = _parse_fields(blob)
    if not fields or 1 not in fields:
        return None
    name_vals = [v for wt, v in fields[1] if wt == 2]
    if not name_vals:
        return None
    proto_name = _decode_str(name_vals[0])
    if not proto_name or not proto_name.endswith(".proto"):
        return None

    pkg_name = ""
    if 2 in fields:
        for wt, v in fields[2]:
            if wt == 2:
                pkg_name = _decode_str(v) or ""

    messages: list[dict[str, Any]] = []
    for wt, msg_raw in fields.get(4, []):
        if wt != 2:
            continue
        mf = _parse_fields(msg_raw, depth=1)
        if not mf or 1 not in mf:
            continue
        mname = _decode_str(mf[1][0][1])
        if not mname:
            continue
        msg_fields: list[dict[str, Any]] = []
        for fwt, fraw in mf.get(2, []):
            if fwt != 2:
                continue
            ff = _parse_fields(fraw, depth=2)
            if not ff or 1 not in ff:
                continue
            fn = _decode_str(ff[1][0][1])
            fnum = ff.get(3, [(0, None)])[0][1]
            ftype = ff.get(5, [(0, None)])[0][1]
            if fn:
                msg_fields.append({"name": fn, "number": fnum, "type_code": ftype})
        messages.append({"name": mname, "fields": msg_fields[:64]})

    services: list[dict[str, Any]] = []
    for wt, sraw in fields.get(6, []):
        if wt != 2:
            continue
        sf = _parse_fields(sraw, depth=1)
        if not sf or 1 not in sf:
            continue
        sname = _decode_str(sf[1][0][1])
        if not sname:
            continue
        methods: list[str] = []
        for mwt, mraw in sf.get(2, []):
            if mwt != 2:
                continue
            mf2 = _parse_fields(mraw, depth=2)
            if mf2 and 1 in mf2:
                mn = _decode_str(mf2[1][0][1])
                if mn:
                    methods.append(mn)
        services.append({"name": sname, "methods": methods[:64]})

    return {
        "name": proto_name,
        "package": pkg_name or None,
        "descriptor_sha256": sha256_hex(blob),
        "messages": messages[:64],
        "services": services[:32],
    }


def _find_longest_valid_wire_prefix(buf: bytes, start: int, max_len: int) -> int:
    """Scan a single top-level protobuf message from ``start`` in O(len) and return the largest valid end offset."""
    pos = start
    end_limit = min(len(buf), start + max_len)
    last_good = start
    saw_field = False
    while pos < end_limit:
        tag_res = _read_varint(buf, pos)
        if tag_res is None:
            break
        tag, cur = tag_res
        if tag == 0 or cur > end_limit:
            break
        fnum = tag >> 3
        wtype = tag & 0x07
        if fnum == 0 or fnum > 536_870_911:
            break
        if wtype == 0:
            vres = _read_varint(buf, cur)
            if vres is None or vres[1] > end_limit:
                break
            cur = vres[1]
        elif wtype == 1:
            if cur + 8 > end_limit:
                break
            cur += 8
        elif wtype == 2:
            lres = _read_varint(buf, cur)
            if lres is None:
                break
            length, cur = lres
            if length < 0 or cur + length > end_limit:
                break
            cur += length
        elif wtype == 5:
            if cur + 4 > end_limit:
                break
            cur += 4
        else:
            break
        pos = cur
        saw_field = True
        last_good = pos
    return last_good if saw_field else start


def _scan_raw_buffer(buf: bytes, descriptors: dict[str, dict[str, Any]], max_records: int, max_desc_bytes: int) -> None:
    for m in _PROTO_NAME_RX.finditer(buf):
        if len(descriptors) >= max_records:
            break
        nbytes = m.group(0)
        nlen = len(nbytes)
        if nlen >= 128:
            continue
        hdr = bytes([0x0A, nlen])
        name_start = m.start()
        if name_start < 2 or buf[name_start - 2 : name_start] != hdr:
            continue
        msg_start = name_start - 2
        best_end = _find_longest_valid_wire_prefix(buf, msg_start, max_desc_bytes)
        if best_end > msg_start:
            parsed = parse_file_descriptor_proto(buf[msg_start:best_end])
            if parsed is not None:
                descriptors.setdefault(best_parsed_key := parsed["descriptor_sha256"], parsed)
                del best_parsed_key


def scan_protobuf_descriptors_bytes(
    data: bytes,
    *,
    max_records: int = 128,
    max_descriptor_bytes: int = 16_384,
    max_decomp_bytes: int = 1024 * 1024,
) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Scan raw binary and embedded gzip streams for serialized `FileDescriptorProto` records."""
    descriptors: dict[str, dict[str, Any]] = {}
    _scan_raw_buffer(data[: min(len(data), 16 * 1024 * 1024)], descriptors, max_records, max_descriptor_bytes)

    # Also check embedded gzip streams (common in golang/protobuf)
    pos = 0
    gz_checked = 0
    while len(descriptors) < max_records and gz_checked < 64:
        idx = data.find(b"\x1f\x8b\x08", pos)
        if idx < 0:
            break
        gz_checked += 1
        try:
            decomp = gzip.decompress(data[idx : min(len(data), idx + max_decomp_bytes)])
            if len(decomp) <= max_decomp_bytes:
                _scan_raw_buffer(decomp, descriptors, max_records, max_descriptor_bytes)
        except OSError:
            pass
        pos = idx + 3

    found = sorted(descriptors.values(), key=lambda d: (d["name"], d["descriptor_sha256"]))[:max_records]
    payload = {
        "descriptor_count": len(found),
        "descriptors": found,
    }
    cov = CoverageDeclaration.complete("root") if len(found) < max_records else CoverageDeclaration.partial(scope="root", truncated=True)
    facets = [make_facet("protobuf_descriptors", payload, coverage=cov, item_count=len(found))]
    sigs = [make_signature("protobuf_descriptor", d["name"], {"package": d["package"]}) for d in found[:20]]
    return "protobuf-scan", f"Recovered {len(found)} protobuf FileDescriptorProto(s)", facets, sigs
