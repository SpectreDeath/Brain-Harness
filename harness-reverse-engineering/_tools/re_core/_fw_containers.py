"""Passive Image4 (IM4P/IM4M/IMG4), UEFI Firmware Volume (_FVH), Intel HEX, Motorola S-Record & UF2 parsers."""

from __future__ import annotations

import re
import struct
import uuid
from dataclasses import dataclass
from typing import Any

from .envelope import CoverageDeclaration, FacetAvailability, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure

_IMAGE4_MAX_DEPTH = 32
_IMAGE4_MAX_ELEMENTS = 4096
_IMAGE4_MAX_PROPERTIES = 256
_IMAGE4_MAX_STRING = 4096
_IMAGE4_LARGE_PRIMITIVE = 4096

UF2_MAGIC_START0 = 0x0A324655
UF2_MAGIC_START1 = 0x9E5D5157
UF2_MAGIC_END = 0x0AB16F30

_FFS_TYPES = {
    0x01: "RAW",
    0x02: "FREEFORM",
    0x03: "SECURITY_CORE",
    0x04: "PEI_CORE",
    0x05: "DXE_CORE",
    0x06: "PEIM",
    0x07: "DRIVER",
    0x08: "COMBINED_PEIM_DRIVER",
    0x09: "APPLICATION",
    0x0A: "MM",
    0x0B: "FIRMWARE_VOLUME_IMAGE",
    0x0C: "COMBINED_MM_DXE",
    0x0D: "MM_CORE",
    0xF0: "FFS_PAD",
}

_SREC_ADDR_HEX_LEN = {"0": 4, "1": 4, "2": 6, "3": 8, "5": 4, "6": 6, "7": 8, "8": 6, "9": 4}
_SREC_LINE_RE = re.compile(r"^S([0-9])([0-9A-Fa-f]+)$")


@dataclass
class _DerNode:
    tag_class: int  # 0=universal, 1=app, 2=ctx, 3=private
    constructed: bool
    tag_num: int
    header_offset: int
    value_offset: int
    length: int | None  # None == indefinite
    end_offset: int | None
    children: list[_DerNode]


def _decode_tag_and_len(data: bytes, pos: int, limit: int, limitations: list[str]) -> tuple[int, bool, int, int | None, int]:
    if pos >= limit:
        raise TargetFailure("truncated", "Truncated DER TLV header", format="image4", offset=pos)
    first = data[pos]
    pos += 1
    tag_class = (first >> 6) & 0x3
    constructed = bool(first & 0x20)
    tag_num = first & 0x1F
    if tag_num == 0x1F:
        tag_num = 0
        octets = 0
        while True:
            if pos >= limit:
                raise TargetFailure("truncated", "Truncated DER high-tag number", format="image4", offset=pos)
            b = data[pos]
            pos += 1
            octets += 1
            if octets == 1 and (b & 0x7F) == 0:
                raise TargetFailure("malformed", "DER high-tag has leading zero octet", format="image4", offset=pos - 1)
            if octets > 5:
                raise TargetFailure("malformed", "DER high-tag exceeds 5 octets", format="image4", offset=pos - 1)
            tag_num = (tag_num << 7) | (b & 0x7F)
            if not (b & 0x80):
                break
        if tag_num < 31:
            raise TargetFailure("malformed", f"DER high-tag value {tag_num} < 31", format="image4", offset=pos - 1)

    if pos >= limit:
        raise TargetFailure("truncated", "Truncated DER length byte", format="image4", offset=pos)
    len_b = data[pos]
    pos += 1
    if len_b == 0xFF:
        raise TargetFailure("malformed", "Reserved DER length 0xff", format="image4", offset=pos - 1)
    if len_b == 0x80:
        limitations.append(f"Indefinite DER length at offset {pos - 1}")
        return tag_class, constructed, tag_num, None, pos
    if (len_b & 0x80) == 0:
        return tag_class, constructed, tag_num, len_b, pos
    num_len = len_b & 0x7F
    if pos + num_len > limit:
        raise TargetFailure("truncated", "Truncated DER multi-byte length", format="image4", offset=pos)
    length = int.from_bytes(data[pos : pos + num_len], "big")
    # Minimal length check
    if length < 128 or data[pos] == 0:
        limitations.append(f"Non-minimal DER length encoding at offset {pos - 1}")
    pos += num_len
    return tag_class, constructed, tag_num, length, pos


def _parse_der_node(
    data: bytes,
    pos: int,
    limit: int,
    depth: int,
    state: dict[str, Any],
    limitations: list[str],
) -> _DerNode:
    if depth > _IMAGE4_MAX_DEPTH:
        raise TargetFailure("malformed", f"Image4 DER depth exceeds {_IMAGE4_MAX_DEPTH}", format="image4", offset=pos)
    state["elements"] += 1
    if state["elements"] > _IMAGE4_MAX_ELEMENTS:
        raise TargetFailure("malformed", f"Image4 DER element count exceeds {_IMAGE4_MAX_ELEMENTS}", format="image4", offset=pos)

    hdr_off = pos
    tag_class, constructed, tag_num, length, val_off = _decode_tag_and_len(data, pos, limit, limitations)
    if tag_class == 0 and tag_num in (4, 19, 22, 12) and constructed:
        limitations.append(f"Constructed DER string/octet tag {tag_num} at offset {hdr_off}")

    if length is None:
        if not constructed:
            raise TargetFailure("malformed", "Primitive DER element cannot use indefinite length", format="image4", offset=hdr_off)
        children: list[_DerNode] = []
        cur = val_off
        indef_cap = min(limit, val_off + 256 * 1024)
        found_eoc = False
        while cur + 2 <= indef_cap:
            if data[cur] == 0 and data[cur + 1] == 0:
                cur += 2
                found_eoc = True
                break
            child = _parse_der_node(data, cur, indef_cap, depth + 1, state, limitations)
            children.append(child)
            if child.end_offset is None:
                break
            cur = child.end_offset
        if not found_eoc:
            limitations.append(f"Unbounded indefinite DER element at offset {hdr_off}")
            return _DerNode(tag_class, constructed, tag_num, hdr_off, val_off, None, None, children)
        return _DerNode(tag_class, constructed, tag_num, hdr_off, val_off, cur - val_off, cur, children)

    end_off = val_off + length
    if end_off > limit:
        raise TargetFailure(
            "truncated",
            f"DER element at offset {hdr_off} requires {end_off} bytes, available {limit}",
            format="image4",
            offset=hdr_off,
            available_bytes=limit,
            required_bytes=end_off,
        )
    children = []
    if constructed:
        cur = val_off
        while cur < end_off:
            child = _parse_der_node(data, cur, end_off, depth + 1, state, limitations)
            children.append(child)
            if child.end_offset is None:
                break
            cur = child.end_offset
    return _DerNode(tag_class, constructed, tag_num, hdr_off, val_off, length, end_off, children)


def _der_string(data: bytes, node: _DerNode, limitations: list[str]) -> str | None:
    if node.tag_class != 0 or node.tag_num not in (12, 19, 22):
        return None
    if node.constructed or node.length is None:
        return None
    if node.length > _IMAGE4_MAX_STRING or node.length > _IMAGE4_LARGE_PRIMITIVE:
        limitations.append(f"Image4 string length {node.length} exceeds {_IMAGE4_MAX_STRING}")
        return None
    return data[node.value_offset : node.value_offset + node.length].decode("utf-8", errors="replace")


def _der_int(data: bytes, node: _DerNode) -> int | None:
    if node.tag_class != 0 or node.tag_num != 2 or node.constructed or node.length is None or node.length == 0 or node.length > 16:
        return None
    return int.from_bytes(data[node.value_offset : node.value_offset + node.length], "big", signed=True)


def _private_tag_4cc(tag_num: int) -> str | None:
    try:
        raw = tag_num.to_bytes(4, "big")
    except OverflowError:
        return None
    if all(0x20 <= b <= 0x7E for b in raw):
        return raw.decode("ascii")
    return None


def _detect_im4p_compression(payload: memoryview) -> str:
    if len(payload) >= 4 and bytes(payload[:4]) in (b"bvx2", b"bvxn", b"bvx-", b"bv41"):
        return "bvx*"
    if len(payload) >= 8 and bytes(payload[:8]) == b"complzss":
        return "complzss"
    return "none"


def _parse_im4p(data: bytes, seq: _DerNode, limitations: list[str]) -> dict[str, Any]:
    children = seq.children
    if len(children) < 4:
        raise TargetFailure("malformed", "IM4P SEQUENCE requires at least 4 elements", format="image4", offset=seq.header_offset)
    type_code = _der_string(data, children[1], limitations)
    description = _der_string(data, children[2], limitations)
    payload_node = children[3]
    if payload_node.tag_class != 0 or payload_node.tag_num != 4:
        raise TargetFailure("malformed", "IM4P payload element must be OCTET STRING", format="image4", offset=payload_node.header_offset)
    payload_len = payload_node.length or 0
    has_keybag = False
    if len(children) >= 5 and children[4].tag_class == 0 and children[4].tag_num == 4:
        kb_len = children[4].length or 0
        has_keybag = kb_len > 0

    head_slice = memoryview(data)[payload_node.value_offset : min(len(data), payload_node.value_offset + 16)]
    if has_keybag:
        compression = "encrypted"
    else:
        compression = _detect_im4p_compression(head_slice)

    return {
        "kind": "IM4P",
        "type": type_code,
        "description": description,
        "payload_offset": payload_node.value_offset,
        "compressed_size": payload_len,
        "compression": compression,
        "has_keybag": has_keybag,
        "decoded": False,
        "unpacked": False,
    }


def _collect_manifest_props(data: bytes, node: _DerNode, out: list[dict[str, Any]], limitations: list[str]) -> None:
    if len(out) >= _IMAGE4_MAX_PROPERTIES:
        limitations.append(f"Image4 properties truncated at {_IMAGE4_MAX_PROPERTIES}")
        return
    if node.tag_class == 3 and node.constructed and len(node.children) == 1 and node.children[0].tag_class == 0 and node.children[0].tag_num == 16:
        inner = node.children[0]
        if len(inner.children) >= 2:
            key = _der_string(data, inner.children[0], limitations)
            tag_4cc = _private_tag_4cc(node.tag_num)
            if key and tag_4cc and key != tag_4cc:
                limitations.append(f"Manifest PRIVATE tag {tag_4cc!r} mismatches key {key!r}")
            val_node = inner.children[1]
            if val_node.constructed and val_node.tag_num in (16, 17):
                nested: list[dict[str, Any]] = []
                for sub in val_node.children:
                    _collect_manifest_props(data, sub, nested, limitations)
                out.append({"key": key or tag_4cc or f"tag_{node.tag_num}", "nested_count": len(nested), "entries": nested})
                return
            val_repr: Any
            if val_node.tag_class == 0 and val_node.tag_num == 2:
                val_repr = _der_int(data, val_node)
            elif val_node.tag_class == 0 and val_node.tag_num == 1:
                val_repr = bool(val_node.length and data[val_node.value_offset] != 0)
            elif val_node.tag_class == 0 and val_node.tag_num == 4 and val_node.length is not None:
                val_repr = data[val_node.value_offset : val_node.value_offset + min(val_node.length, 64)].hex()
            else:
                val_repr = _der_string(data, val_node, limitations) or f"tag({val_node.tag_class},{val_node.tag_num})"
            out.append({"key": key or tag_4cc or f"tag_{node.tag_num}", "value": val_repr})
            return
    for ch in node.children:
        if len(out) >= _IMAGE4_MAX_PROPERTIES:
            break
        _collect_manifest_props(data, ch, out, limitations)


def _parse_im4m(data: bytes, seq: _DerNode, limitations: list[str]) -> dict[str, Any]:
    version = _der_int(data, seq.children[1]) if len(seq.children) >= 2 else None
    props: list[dict[str, Any]] = []
    if len(seq.children) >= 3:
        _collect_manifest_props(data, seq.children[2], props, limitations)
    return {
        "kind": "IM4M",
        "version": version,
        "property_count": len(props),
        "properties": props,
        "has_signature": len(seq.children) >= 4 and seq.children[3].tag_class == 0 and seq.children[3].tag_num == 4,
        "has_certificates": len(seq.children) >= 5,
    }


def _parse_im4r(data: bytes, seq: _DerNode, limitations: list[str]) -> dict[str, Any]:
    names: list[str] = []
    for ch in seq.children[1:]:
        if ch.tag_class == 3 and ch.constructed and ch.children:
            inner = ch.children[0]
            if inner.children:
                k = _der_string(data, inner.children[0], limitations)
                if k:
                    names.append(k)
                    continue
        t4 = _private_tag_4cc(ch.tag_num) if ch.tag_class == 3 else None
        if t4:
            names.append(t4)
    return {
        "present": True,
        "properties_present": names,
        "values": "redacted",
    }


def inspect_image4_bytes(data: bytes) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse Apple Image4 (IMG4 / IM4P / IM4M) DER container cleanly without exposing keybag/IM4R secrets."""
    if len(data) < 6 or data[0] != 0x30:
        raise TargetFailure("unrecognized", "Not a DER SEQUENCE (expected 0x30 root tag)", format="image4", offset=0)
    limitations: list[str] = []
    state = {"elements": 0}
    root = _parse_der_node(data, 0, len(data), 1, state, limitations)
    if root.tag_class != 0 or root.tag_num != 16 or not root.constructed or not root.children:
        raise TargetFailure("malformed", "Image4 root must be non-empty DER SEQUENCE", format="image4", offset=0)
    trailing_bytes = (len(data) - root.end_offset) if root.end_offset is not None else None
    if trailing_bytes and trailing_bytes > 0:
        limitations.append(f"{trailing_bytes} trailing bytes after root DER container")

    tag_str = _der_string(data, root.children[0], limitations)
    if tag_str not in ("IMG4", "IM4P", "IM4M"):
        raise TargetFailure("unrecognized", f"Expected IMG4/IM4P/IM4M root tag, got {tag_str!r}", format="image4", offset=0)

    payload_info: dict[str, Any] | None = None
    manifest_info: dict[str, Any] | None = None
    restore_info: dict[str, Any] = {"present": False, "properties_present": [], "values": "redacted"}

    if tag_str == "IM4P":
        payload_info = _parse_im4p(data, root, limitations)
    elif tag_str == "IM4M":
        manifest_info = _parse_im4m(data, root, limitations)
    else:
        for child in root.children[1:]:
            if child.tag_class == 0 and child.tag_num == 16 and child.constructed and child.children:
                if _der_string(data, child.children[0], limitations) == "IM4P":
                    payload_info = _parse_im4p(data, child, limitations)
            elif child.tag_class == 2 and child.tag_num == 0 and child.constructed and child.children:
                m_node = child.children[0]
                if m_node.tag_class == 0 and m_node.tag_num == 16 and m_node.children and _der_string(data, m_node.children[0], limitations) == "IM4M":
                    manifest_info = _parse_im4m(data, m_node, limitations)
            elif child.tag_class == 2 and child.tag_num == 1 and child.constructed and child.children:
                r_node = child.children[0]
                if r_node.tag_class == 0 and r_node.tag_num == 16:
                    restore_info = _parse_im4r(data, r_node, limitations)

    cov = CoverageDeclaration(scope="container-entries", status="unknown" if limitations else "complete", truncated=bool(limitations))
    facets = [
        make_facet("image4_container", {
            "kind": tag_str,
            "der_elements_walked": state["elements"],
            "trailing_bytes": trailing_bytes,
            "limitations": limitations,
        }, coverage=cov),
        make_facet("payload", payload_info, availability=FacetAvailability(True) if payload_info else FacetAvailability(False, "No IM4P section present")),
        make_facet("manifest", manifest_info, availability=FacetAvailability(True) if manifest_info else FacetAvailability(False, "No IM4M section present")),
        make_facet("restore_info", restore_info, availability=FacetAvailability(True) if restore_info["present"] else FacetAvailability(False, "No IM4R section present")),
    ]
    sigs = [make_signature("format", f"apple_{tag_str.lower()}", {"encrypted": bool(payload_info and payload_info["has_keybag"])})]
    if payload_info and payload_info.get("type"):
        sigs.append(make_signature("image4_type", str(payload_info["type"])))
    return f"apple-{tag_str.lower()}", f"Apple {tag_str}", facets, sigs


def inspect_uefi_fv_bytes(data: bytes, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse UEFI Firmware Volume (_FVH) header + FFS file entries."""
    if len(data) < 72 or data[40:44] != b"_FVH":
        raise TargetFailure("unrecognized", "Missing UEFI _FVH signature at offset 40", format="uefi-fv")
    fs_guid = str(uuid.UUID(bytes_le=data[16:32]))
    fv_len, sig, attrs, hdr_len, checksum, ext_off, _resv, rev = struct.unpack_from("<Q4sIHHHBB", data, 32)
    if hdr_len < 56 or hdr_len > len(data):
        raise TargetFailure("malformed", f"Invalid UEFI FV header length {hdr_len}", format="uefi-fv")
    # 16-bit sum over hdr_len bytes should equal 0 mod 65536
    words = struct.unpack_from(f"<{hdr_len // 2}H", data, 0)
    checksum_valid = (sum(words) & 0xFFFF) == 0

    pos = (hdr_len + 7) & ~7
    fv_limit = min(len(data), fv_len if fv_len > 0 else len(data))
    ffs_entries: list[dict[str, Any]] = []
    truncated = False
    while pos + 24 <= fv_limit:
        if data[pos : pos + 16] == b"\xff" * 16:
            break
        name_guid = str(uuid.UUID(bytes_le=data[pos : pos + 16]))
        _integ = struct.unpack_from("<H", data, pos + 16)[0]
        ftype = data[pos + 18]
        fattr = data[pos + 19]
        fsize = int.from_bytes(data[pos + 20 : pos + 23], "little")
        fstate = data[pos + 23]
        if fsize < 24 or pos + fsize > fv_limit:
            break
        ffs_entries.append({
            "offset": pos,
            "guid": name_guid,
            "type": _FFS_TYPES.get(ftype, f"0x{ftype:02x}"),
            "size": fsize,
            "attributes": f"0x{fattr:02x}",
            "state": f"0x{fstate:02x}",
        })
        pos = (pos + fsize + 7) & ~7
        if len(ffs_entries) >= max_records:
            truncated = True
            break

    cov = CoverageDeclaration.partial(scope="container-entries") if truncated else CoverageDeclaration.complete(scope="container-entries")
    facets = [
        make_facet("uefi_fv_header", {
            "filesystem_guid": fs_guid,
            "fv_length": fv_len,
            "header_length": hdr_len,
            "revision": rev,
            "attributes": f"0x{attrs:08x}",
            "checksum": f"0x{checksum:04x}",
            "checksum_valid": checksum_valid,
            "ext_header_offset": ext_off,
        }),
        make_facet("ffs_files", ffs_entries, coverage=cov, item_count=len(ffs_entries)),
    ]
    sigs = [make_signature("format", "uefi_fv", {"checksum_valid": checksum_valid, "ffs_count": len(ffs_entries)})]
    return "uefi-fv", f"UEFI Firmware Volume ({len(ffs_entries)} FFS entries)", facets, sigs


def inspect_uf2_bytes(data: bytes, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse Microsoft UF2 (512-byte blocks)."""
    if len(data) < 512 or struct.unpack_from("<II", data, 0) != (UF2_MAGIC_START0, UF2_MAGIC_START1):
        raise TargetFailure("unrecognized", "Not a Microsoft UF2 image", format="uf2")
    if len(data) % 512 != 0:
        raise TargetFailure("malformed", f"UF2 length {len(data)} is not a multiple of 512", format="uf2")
    block_count = len(data) // 512
    families: set[str] = set()
    min_addr: int | None = None
    max_addr: int | None = None
    total_payload = 0
    bad_end_magic = 0
    truncated = block_count > max_records

    for idx in range(min(block_count, max_records)):
        off = idx * 512
        m0, m1, flags, target_addr, payload_size, block_no, num_blocks, family_or_size = struct.unpack_from("<8I", data, off)
        end_magic = struct.unpack_from("<I", data, off + 508)[0]
        if m0 != UF2_MAGIC_START0 or m1 != UF2_MAGIC_START1:
            raise TargetFailure("malformed", f"Invalid UF2 header magic in block {idx}", format="uf2", offset=off)
        if end_magic != UF2_MAGIC_END:
            bad_end_magic += 1
        if flags & 0x00002000:
            families.add(f"0x{family_or_size:08x}")
        if not (flags & 0x00000001) and payload_size <= 476:
            min_addr = target_addr if min_addr is None else min(min_addr, target_addr)
            end_a = target_addr + payload_size
            max_addr = end_a if max_addr is None else max(max_addr, end_a)
            total_payload += payload_size

    cov = CoverageDeclaration.partial(scope="container-entries") if truncated else CoverageDeclaration.complete(scope="container-entries")
    summary = {
        "block_count": block_count,
        "total_payload_bytes": total_payload,
        "min_address": f"0x{min_addr:08x}" if min_addr is not None else None,
        "max_address": f"0x{max_addr:08x}" if max_addr is not None else None,
        "family_ids": sorted(families),
        "bad_end_magic_blocks": bad_end_magic,
    }
    facets = [make_facet("uf2_summary", summary, coverage=cov)]
    sigs = [make_signature("format", "microsoft_uf2", summary)]
    return "microsoft-uf2", f"Microsoft UF2 ({block_count} blocks)", facets, sigs


def inspect_intel_hex_text(text: str, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse Intel HEX ASCII records and verify 8-bit checksums."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines or not lines[0].startswith(":"):
        raise TargetFailure("unrecognized", "Not an Intel HEX file", format="ihex")

    ext_base = 0
    total_data_bytes = 0
    min_addr: int | None = None
    max_addr: int | None = None
    checksum_errors = 0
    eof_seen = False
    entry_point: str | None = None
    truncated = len(lines) > max_records

    for idx, line in enumerate(lines[:max_records]):
        if not line.startswith(":") or len(line) < 11 or (len(line) - 1) % 2 != 0:
            raise TargetFailure("malformed", f"Invalid Intel HEX record syntax at line {idx + 1}", format="ihex")
        try:
            raw = bytes.fromhex(line[1:])
        except ValueError as exc:
            raise TargetFailure("malformed", f"Non-hex characters on line {idx + 1}", format="ihex") from exc
        byte_count = raw[0]
        if len(raw) != byte_count + 5:
            raise TargetFailure("malformed", f"Intel HEX byte count mismatch at line {idx + 1}", format="ihex")
        if (sum(raw) & 0xFF) != 0:
            checksum_errors += 1
        addr = (raw[1] << 8) | raw[2]
        rec_type = raw[3]
        payload = raw[4:-1]
        if rec_type == 0x00 and byte_count > 0:
            full_addr = ext_base + addr
            min_addr = full_addr if min_addr is None else min(min_addr, full_addr)
            end_a = full_addr + byte_count
            max_addr = end_a if max_addr is None else max(max_addr, end_a)
            total_data_bytes += byte_count
        elif rec_type == 0x01:
            eof_seen = True
        elif rec_type == 0x02 and byte_count == 2:
            ext_base = ((payload[0] << 8) | payload[1]) << 4
        elif rec_type == 0x04 and byte_count == 2:
            ext_base = ((payload[0] << 8) | payload[1]) << 16
        elif rec_type == 0x05 and byte_count == 4:
            entry_point = f"0x{int.from_bytes(payload, 'big'):08x}"

    summary = {
        "record_count": len(lines),
        "total_data_bytes": total_data_bytes,
        "min_address": f"0x{min_addr:08x}" if min_addr is not None else None,
        "max_address": f"0x{max_addr:08x}" if max_addr is not None else None,
        "entry_point": entry_point,
        "eof_seen": eof_seen,
        "checksum_errors": checksum_errors,
    }
    cov = CoverageDeclaration.partial(scope="container-entries") if truncated else CoverageDeclaration.complete(scope="container-entries")
    facets = [make_facet("ihex_summary", summary, coverage=cov)]
    sigs = [make_signature("format", "intel_hex", summary)]
    return "intel-hex", f"Intel HEX ({len(lines)} records, {total_data_bytes} bytes)", facets, sigs


def inspect_srec_text(text: str, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse Motorola S-Record ASCII files and verify 8-bit one's-complement checksums."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines or not _SREC_LINE_RE.match(lines[0]):
        raise TargetFailure("unrecognized", "Not a Motorola S-Record file", format="srec")

    total_data_bytes = 0
    min_addr: int | None = None
    max_addr: int | None = None
    checksum_errors = 0
    start_address: str | None = None
    header_text: str | None = None
    truncated = len(lines) > max_records

    for idx, line in enumerate(lines[:max_records]):
        m = _SREC_LINE_RE.match(line)
        if not m:
            raise TargetFailure("malformed", f"Invalid S-Record line {idx + 1}", format="srec")
        rtype, hex_body = m.group(1), m.group(2)
        if rtype not in _SREC_ADDR_HEX_LEN or len(hex_body) % 2 != 0:
            raise TargetFailure("malformed", f"Unsupported S-Record type S{rtype} at line {idx + 1}", format="srec")
        raw = bytes.fromhex(hex_body)
        if len(raw) < 3 or raw[0] != len(raw) - 1:
            raise TargetFailure("malformed", f"S-Record length mismatch at line {idx + 1}", format="srec")
        if (sum(raw) & 0xFF) != 0xFF:
            checksum_errors += 1
        addr_bytes = _SREC_ADDR_HEX_LEN[rtype] // 2
        addr = int.from_bytes(raw[1 : 1 + addr_bytes], "big")
        payload = raw[1 + addr_bytes : -1]
        if rtype == "0":
            header_text = payload.decode("ascii", errors="replace").rstrip("\x00")
        elif rtype in ("1", "2", "3") and payload:
            min_addr = addr if min_addr is None else min(min_addr, addr)
            end_a = addr + len(payload)
            max_addr = end_a if max_addr is None else max(max_addr, end_a)
            total_data_bytes += len(payload)
        elif rtype in ("7", "8", "9"):
            start_address = f"0x{addr:x}"

    summary = {
        "record_count": len(lines),
        "header": header_text,
        "total_data_bytes": total_data_bytes,
        "min_address": f"0x{min_addr:08x}" if min_addr is not None else None,
        "max_address": f"0x{max_addr:08x}" if max_addr is not None else None,
        "start_address": start_address,
        "checksum_errors": checksum_errors,
    }
    cov = CoverageDeclaration.partial(scope="container-entries") if truncated else CoverageDeclaration.complete(scope="container-entries")
    facets = [make_facet("srec_summary", summary, coverage=cov)]
    sigs = [make_signature("format", "motorola_srec", summary)]
    return "motorola-srec", f"Motorola S-Record ({len(lines)} records, {total_data_bytes} bytes)", facets, sigs


_EFI_VARIABLE_GUID_LE = uuid.UUID("ddcf3616-3275-4164-98b6-fe85707ffe7d").bytes_le
_EFI_AUTH_VARIABLE_GUID_LE = uuid.UUID("aaf32c78-947b-439a-a180-2e144ec37792").bytes_le
_EDK2_VAR_STATES = {
    0x3F: "added",
    0x3E: "in-deleted-transition",
    0x3D: "deleted",
    0x3C: "deleted",
    0x7F: "header-only",
}


def has_uefi_nvram_store(data: bytes) -> bool:
    """Detect EDK2 VARIABLE_STORE_HEADER or AMI NVAR variable store in image."""
    for sig in (_EFI_VARIABLE_GUID_LE, _EFI_AUTH_VARIABLE_GUID_LE):
        pos = data.find(sig)
        if pos >= 0 and pos + 28 <= len(data) and data[pos + 20] == 0x5A and data[pos + 21] == 0xFE:
            return True
    npos = data.find(b"NVAR")
    if npos >= 0 and npos + 11 <= len(data):
        sz = struct.unpack_from("<H", data, npos + 4)[0]
        if sz >= 11 and npos + sz <= len(data):
            return True
    return False


def inspect_uefi_nvram_bytes(data: bytes, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Scan image for TianoCore EDK2 variable stores and AMI NVAR variable chains (passive, redacted)."""
    edk2_stores: list[dict[str, Any]] = []
    nvar_entries: list[dict[str, Any]] = []
    truncated = False

    # 1. Scan EDK2 VARIABLE_STORE_HEADER regions
    for sig, auth in ((_EFI_VARIABLE_GUID_LE, False), (_EFI_AUTH_VARIABLE_GUID_LE, True)):
        pos = 0
        while pos + 28 <= len(data):
            idx = data.find(sig, pos)
            if idx < 0 or idx + 28 > len(data):
                break
            store_sz = struct.unpack_from("<I", data, idx + 16)[0]
            fmt_b, state_b = data[idx + 20], data[idx + 21]
            if fmt_b == 0x5A and state_b == 0xFE and store_sz >= 28:
                store_end = min(len(data), idx + store_sz)
                cur = idx + 28
                vars_list: list[dict[str, Any]] = []
                hdr_sz = 60 if auth else 32
                while cur + hdr_sz <= store_end:
                    start_id = struct.unpack_from("<H", data, cur)[0]
                    if start_id != 0x55AA:
                        break
                    vstate = data[cur + 2]
                    attrs = struct.unpack_from("<I", data, cur + 4)[0]
                    name_off, data_off, guid_off = (36, 40, 44) if auth else (8, 12, 16)
                    name_sz, data_sz = struct.unpack_from("<II", data, cur + name_off)
                    vguid = str(uuid.UUID(bytes_le=data[cur + guid_off : cur + guid_off + 16]))
                    body_start = cur + hdr_sz
                    if body_start + name_sz + data_sz > store_end:
                        truncated = True
                        break
                    raw_name = data[body_start : body_start + name_sz]
                    vname = raw_name.decode("utf-16-le", errors="replace").rstrip("\x00")
                    vdata = data[body_start + name_sz : body_start + name_sz + data_sz]
                    vars_list.append({
                        "offset": cur,
                        "name": vname,
                        "state": _EDK2_VAR_STATES.get(vstate, "unknown"),
                        "state_raw": f"0x{vstate:02x}",
                        "attributes": f"0x{attrs:08x}",
                        "vendor_guid": vguid,
                        "data_length": data_sz,
                        "data_sha256": sha256_hex(vdata),
                        "preview_hex": vdata[:32].hex(),
                    })
                    cur = (body_start + name_sz + data_sz + 3) & ~3
                    if len(vars_list) >= max_records:
                        truncated = True
                        break
                edk2_stores.append({
                    "offset": idx,
                    "store_guid": str(uuid.UUID(bytes_le=sig)),
                    "authenticated": auth,
                    "declared_size": store_sz,
                    "variable_count": len(vars_list),
                    "variables": vars_list,
                })
                pos = max(idx + 28, store_end)
            else:
                pos = idx + 4

    # 2. Scan AMI NVAR chains (including nested containers)
    seen_nvar: set[int] = set()

    def _walk_nvar(start_off: int, limit: int, depth: int, parent_off: int | None) -> int:
        nonlocal truncated
        cur = start_off
        while cur + 10 <= limit and data[cur : cur + 4] == b"NVAR":
            if cur in seen_nvar:
                break
            total_sz = struct.unpack_from("<H", data, cur + 4)[0]
            if total_sz < 10 or cur + total_sz > limit:
                break
            seen_nvar.add(cur)
            next_disp = struct.unpack_from("<H", data, cur + 6)[0] | (data[cur + 8] << 16)
            attrs = data[cur + 9]
            valid = bool(attrs & 0x80)
            body_start = cur + 10
            data_end = cur + total_sz
            if attrs & 0x10 and data_end - body_start >= 3:
                ext_sz = struct.unpack_from("<H", data, data_end - 2)[0]
                if 3 <= ext_sz <= data_end - body_start:
                    data_end -= ext_sz
            vname: str | None = None
            vguid: str | None = None
            data_off = body_start
            if valid and not (attrs & 0x08):
                inline_guid = bool(attrs & 0x04)
                name_start = body_start + (16 if inline_guid else 1)
                if inline_guid and body_start + 16 <= data_end:
                    vguid = str(uuid.UUID(bytes_le=data[body_start : body_start + 16]))
                ascii_mode = bool(attrs & 0x02)
                step = 1 if ascii_mode else 2
                ncur = name_start
                while ncur + step <= data_end:
                    unit = data[ncur] if ascii_mode else struct.unpack_from("<H", data, ncur)[0]
                    if unit == 0:
                        raw_n = data[name_start:ncur]
                        vname = raw_n.decode("ascii" if ascii_mode else "utf-16-le", errors="replace")
                        data_off = ncur + step
                        break
                    ncur += step
            payload = data[data_off:data_end]
            nvar_entries.append({
                "offset": cur,
                "depth": depth,
                "parent_offset": parent_off,
                "name": vname,
                "valid": valid,
                "next": next_disp,
                "attributes": f"0x{attrs:02x}",
                "guid": vguid,
                "data_length": len(payload),
                "data_sha256": sha256_hex(payload),
            })
            if len(nvar_entries) >= max_records:
                truncated = True
                return cur + total_sz
            if valid and depth < 4 and len(payload) >= 10 and payload[:4] == b"NVAR":
                _walk_nvar(data_off, data_end, depth + 1, cur)
            cur += total_sz
        return cur

    npos = 0
    while npos + 10 <= len(data) and not truncated:
        found = data.find(b"NVAR", npos)
        if found < 0:
            break
        if found in seen_nvar:
            npos = found + 4
            continue
        end_pos = _walk_nvar(found, len(data), 0, None)
        npos = max(found + 4, end_pos)

    if not edk2_stores and not nvar_entries:
        raise TargetFailure("unrecognized", "No EDK2 variable store or AMI NVAR chain found", format="uefi-nvram")

    cov = CoverageDeclaration.partial(scope="container-entries") if truncated else CoverageDeclaration.complete(scope="container-entries")
    total_vars = sum(s["variable_count"] for s in edk2_stores) + len(nvar_entries)
    facets = [
        make_facet("edk2_nvram_stores", edk2_stores, coverage=cov, item_count=len(edk2_stores)),
        make_facet("ami_nvar_entries", nvar_entries, coverage=cov, item_count=len(nvar_entries)),
    ]
    sigs = [make_signature("format", "uefi_nvram", {"edk2_stores": len(edk2_stores), "ami_nvar_entries": len(nvar_entries)})]
    return "uefi-nvram", f"UEFI NVRAM ({len(edk2_stores)} EDK2 stores, {len(nvar_entries)} AMI NVAR entries, {total_vars} total)", facets, sigs
