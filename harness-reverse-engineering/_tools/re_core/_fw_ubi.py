"""Passive Linux UBI (Unsorted Block Images) NAND flash parser (stdlib only; zero mounting or extraction)."""

from __future__ import annotations

import struct
from typing import Any
import zlib

from .envelope import CoverageDeclaration, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure

_UBI_EC_MAGIC = b"UBI#"
_UBI_VID_MAGIC = b"UBI!"
_UBI_LAYOUT_VOL_ID = 0x7FFFEFFF
_UBI_MAX_PEB_BYTES = 16 * 1024 * 1024
_UBI_PEB_ALIGN = 512


def _ubi_crc32(buf: bytes) -> int:
    """Linux UBI CRC-32: ~zlib.crc32 (seeded 0xFFFFFFFF without final inversion)."""
    return (~zlib.crc32(buf)) & 0xFFFFFFFF


def has_ubi_magic(data: bytes) -> bool:
    """Detect UBI# erase-counter header at offset 0 with valid version and CRC-32."""
    if len(data) < 64 or data[:4] != _UBI_EC_MAGIC or data[4] != 1:
        return False
    return _ubi_crc32(data[:60]) == struct.unpack_from(">I", data, 60)[0]


def _parse_ec_header(buf: bytes, off: int) -> dict[str, Any] | None:
    if off + 64 > len(buf) or buf[off : off + 4] != _UBI_EC_MAGIC:
        return None
    ver = buf[off + 4]
    if ver != 1:
        return None
    hdr_crc = struct.unpack_from(">I", buf, off + 60)[0]
    if _ubi_crc32(buf[off : off + 60]) != hdr_crc:
        return None
    ec, = struct.unpack_from(">Q", buf, off + 8)
    vid_off, data_off, image_seq = struct.unpack_from(">III", buf, off + 16)
    return {"ec": ec, "vid_hdr_offset": vid_off, "data_offset": data_off, "image_seq": image_seq}


def _parse_vid_header(buf: bytes, off: int) -> dict[str, Any] | None:
    if off + 64 > len(buf) or buf[off : off + 4] != _UBI_VID_MAGIC:
        return None
    if buf[off + 4] != 1:
        return None
    hdr_crc = struct.unpack_from(">I", buf, off + 60)[0]
    if _ubi_crc32(buf[off : off + 60]) != hdr_crc:
        return None
    vol_type, copy_flag, compat = buf[off + 5], buf[off + 6], buf[off + 7]
    vol_id, lnum = struct.unpack_from(">II", buf, off + 8)
    data_size, used_ebs, data_pad, data_crc = struct.unpack_from(">IIII", buf, off + 20)
    sqnum, = struct.unpack_from(">Q", buf, off + 40)
    return {
        "vol_type": vol_type,
        "copy_flag": copy_flag,
        "compat": compat,
        "vol_id": vol_id,
        "lnum": lnum,
        "data_size": data_size,
        "used_ebs": used_ebs,
        "data_pad": data_pad,
        "data_crc": data_crc,
        "sqnum": sqnum,
    }


def _parse_vtbl(leb_bytes: bytes) -> list[dict[str, Any]] | None:
    records: list[dict[str, Any]] = []
    for idx in range(min(128, len(leb_bytes) // 172)):
        off = idx * 172
        rec = leb_bytes[off : off + 172]
        if len(rec) < 172:
            break
        crc = struct.unpack_from(">I", rec, 168)[0]
        if _ubi_crc32(rec[:168]) != crc:
            return None
        reserved_pebs, alignment, data_pad = struct.unpack_from(">III", rec, 0)
        vol_type = rec[12]
        upd_marker = rec[13]
        name_len = struct.unpack_from(">H", rec, 14)[0]
        flags = rec[144]
        if reserved_pebs == 0 and vol_type == 0 and name_len == 0:
            continue
        if name_len > 127:
            return None
        name_raw = rec[16 : 16 + name_len]
        records.append({
            "vol_id": idx,
            "name": name_raw.decode("utf-8", errors="replace"),
            "vol_type": "dynamic" if vol_type == 1 else ("static" if vol_type == 2 else f"unknown_{vol_type}"),
            "reserved_pebs": reserved_pebs,
            "alignment": alignment,
            "data_pad": data_pad,
            "update_marker": upd_marker,
            "autoresize": bool(flags & 0x01),
        })
    return records


def inspect_ubi_bytes(data: bytes, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Inspect a Linux UBI NAND image, validate headers/volume table, and reassemble volume digests in memory."""
    if len(data) < 64 or data[:4] != _UBI_EC_MAGIC:
        raise TargetFailure("unrecognized", "Missing UBI# erase-counter magic", format="ubi-image")
    first_ec = _parse_ec_header(data, 0)
    if first_ec is None:
        raise TargetFailure("malformed", "Invalid UBI# erase-counter header or CRC at offset 0", format="ubi-image", offset=0)

    vid_off = first_ec["vid_hdr_offset"]
    data_off = first_ec["data_offset"]
    img_seq = first_ec["image_seq"]
    if vid_off < 64 or data_off < vid_off + 64:
        raise TargetFailure("malformed", "Invalid UBI vid_hdr_offset/data_offset", format="ubi-image", offset=16)

    # Infer PEB size on 512-byte grid
    peb_size: int | None = None
    scan_limit = min(len(data), _UBI_MAX_PEB_BYTES)
    for cand in range(max(_UBI_PEB_ALIGN, ((data_off + _UBI_PEB_ALIGN - 1) // _UBI_PEB_ALIGN) * _UBI_PEB_ALIGN), scan_limit, _UBI_PEB_ALIGN):
        ec2 = _parse_ec_header(data, cand)
        if ec2 is not None and ec2["vid_hdr_offset"] == vid_off and ec2["data_offset"] == data_off:
            if img_seq == 0 or ec2["image_seq"] == 0 or ec2["image_seq"] == img_seq:
                peb_size = cand
                break
    if peb_size is None:
        if len(data) <= _UBI_MAX_PEB_BYTES and len(data) >= data_off:
            peb_size = len(data)
        else:
            raise TargetFailure("malformed", "Could not establish UBI PEB size within 16 MiB", format="ubi-image")
    if len(data) % peb_size != 0:
        raise TargetFailure("malformed", f"UBI image size {len(data)} is not a whole multiple of PEB size {peb_size}", format="ubi-image")

    peb_count = len(data) // peb_size
    leb_size = peb_size - data_off
    limitations: list[str] = []

    mapped_pebs = 0
    free_pebs = 0
    erased_pebs = 0
    corrupt_pebs = 0
    stale_lebs = 0
    ec_values: list[int] = []
    # (vol_id, lnum) -> best entry
    leb_winners: dict[tuple[int, int], dict[str, Any]] = {}
    truncated = peb_count > max_records

    for p_idx in range(min(peb_count, max_records)):
        base = p_idx * peb_size
        if data[base : base + 64] == b"\xff" * 64:
            erased_pebs += 1
            continue
        ec = _parse_ec_header(data, base)
        if ec is None or ec["vid_hdr_offset"] != vid_off or ec["data_offset"] != data_off:
            corrupt_pebs += 1
            continue
        if img_seq != 0 and ec["image_seq"] != 0 and ec["image_seq"] != img_seq:
            corrupt_pebs += 1
            continue
        ec_values.append(ec["ec"])

        vpos = base + vid_off
        if data[vpos : vpos + 64] == b"\xff" * 64:
            free_pebs += 1
            continue
        vid = _parse_vid_header(data, vpos)
        if vid is None:
            corrupt_pebs += 1
            continue

        mapped_pebs += 1
        payload_start = base + data_off
        usable = leb_size - vid["data_pad"]
        if usable <= 0 or payload_start + leb_size > base + peb_size:
            corrupt_pebs += 1
            continue
        payload_full = data[payload_start : payload_start + usable]
        if vid["copy_flag"] != 0 and vid["vol_type"] == 2:
            check_sz = min(vid["data_size"], len(payload_full))
            if _ubi_crc32(payload_full[:check_sz]) != vid["data_crc"]:
                stale_lebs += 1
                continue

        key = (vid["vol_id"], vid["lnum"])
        prev = leb_winners.get(key)
        if prev is not None:
            stale_lebs += 1
            if vid["sqnum"] <= prev["sqnum"]:
                continue
        leb_winners[key] = {
            "sqnum": vid["sqnum"],
            "vol_type": vid["vol_type"],
            "data_size": vid["data_size"],
            "used_ebs": vid["used_ebs"],
            "data_pad": vid["data_pad"],
            "payload": payload_full,
        }

    if corrupt_pebs:
        limitations.append(f"{corrupt_pebs} PEB(s) had invalid EC/VID headers or sizes and were skipped")

    # Volume table from layout volume 0x7FFFEFFF
    vtbl_copies: list[list[dict[str, Any]]] = []
    for copy_lnum in (0, 1):
        w = leb_winners.get((_UBI_LAYOUT_VOL_ID, copy_lnum))
        if w is not None:
            parsed_vtbl = _parse_vtbl(w["payload"])
            if parsed_vtbl is not None:
                vtbl_copies.append(parsed_vtbl)
    if not vtbl_copies:
        raise TargetFailure("malformed", "UBI image has no valid volume table copy in layout volume 0x7fffefff", format="ubi-image")
    if len(vtbl_copies) == 1:
        limitations.append("Only one valid UBI volume table copy found")
    elif vtbl_copies[0] != vtbl_copies[1]:
        limitations.append("The two UBI volume table copies disagree; used first valid copy")
    vtbl = vtbl_copies[0]

    volumes: list[dict[str, Any]] = []
    for rec in vtbl:
        vid_num = rec["vol_id"]
        vol_lebs = {lnum: info for (v, lnum), info in leb_winners.items() if v == vid_num}
        if not vol_lebs:
            volumes.append({**rec, "mapped_lebs": 0, "reassembled": False, "data_bytes": 0, "sha256": None})
            continue
        if rec["vol_type"] == "static":
            used_ebs = next(iter(vol_lebs.values()))["used_ebs"]
            missing = [i for i in range(used_ebs) if i not in vol_lebs]
            if missing or used_ebs == 0:
                limitations.append(f"Static volume {rec['name']!r} missing {len(missing)} LEB(s); skipped reassembly")
                volumes.append({**rec, "mapped_lebs": len(vol_lebs), "reassembled": False, "data_bytes": 0, "sha256": None})
                continue
            parts = []
            for i in range(used_ebs):
                chunk = vol_lebs[i]["payload"]
                if i == used_ebs - 1:
                    chunk = chunk[: vol_lebs[i]["data_size"]]
                parts.append(chunk)
            blob = b"".join(parts)
        else:
            max_lnum = max(vol_lebs)
            missing = [i for i in range(max_lnum + 1) if i not in vol_lebs]
            if missing:
                limitations.append(f"Dynamic volume {rec['name']!r} missing {len(missing)} LEB(s); skipped reassembly")
                volumes.append({**rec, "mapped_lebs": len(vol_lebs), "reassembled": False, "data_bytes": 0, "sha256": None})
                continue
            blob = b"".join(vol_lebs[i]["payload"] for i in range(max_lnum + 1))
        volumes.append({
            **rec,
            "mapped_lebs": len(vol_lebs),
            "reassembled": True,
            "data_bytes": len(blob),
            "sha256": sha256_hex(blob),
        })

    cov = CoverageDeclaration.partial(scope="container-entries") if (truncated or corrupt_pebs > 0) else CoverageDeclaration.complete(scope="container-entries")
    summary = {
        "peb_size": peb_size,
        "leb_size": leb_size,
        "vid_hdr_offset": vid_off,
        "data_offset": data_off,
        "image_seq": img_seq,
        "peb_count": peb_count,
        "mapped_pebs": mapped_pebs,
        "free_pebs": free_pebs,
        "erased_pebs": erased_pebs,
        "corrupt_pebs": corrupt_pebs,
        "stale_lebs": stale_lebs,
        "min_ec": min(ec_values) if ec_values else None,
        "max_ec": max(ec_values) if ec_values else None,
        "volume_count": len(volumes),
        "limitations": limitations,
    }
    facets = [
        make_facet("ubi_image", summary, coverage=cov),
        make_facet("ubi_volumes", volumes, coverage=cov, item_count=len(volumes)),
    ]
    sigs = [make_signature("format", "ubi_image", {"peb_size": peb_size, "volumes": len(volumes)})]
    return "ubi-image", f"Linux UBI ({peb_count} PEBs @ {peb_size}B, {len(volumes)} volumes)", facets, sigs
