"""Binwalk/Unblob-style passive entropy changepoints & embedded filesystem/stream carver (zero disk extraction)."""

from __future__ import annotations

from collections import Counter
import math
import struct
from typing import Any

_SQFS_COMP = {1: "gzip", 2: "lzma", 3: "lzo", 4: "xz", 5: "lz4", 6: "zstd"}


def _shannon_entropy(data: bytes) -> float:
    n = len(data)
    if n == 0:
        return 0.0
    counts = Counter(data)
    return round(-sum((c / n) * math.log2(c / n) for c in counts.values()), 4)

_CARVE_MAGICS: tuple[tuple[bytes, str], ...] = (
    (b"hsqs", "squashfs_le"),
    (b"sqsh", "squashfs_be"),
    (b"qshs", "squashfs_alt"),
    (b"shsq", "squashfs_alt2"),
    (b"\xfd7zXZ\x00", "xz_stream"),
    (b"\x28\xb5\x2f\xfd", "zstd_frame"),
    (b"\x1f\x8b\x08", "gzip_member"),
    (b"\x27\x05\x19\x56", "uboot_uimage"),
    (b"\xd0\x0d\xfe\xed", "fdt_or_fit"),
    (b"HDR0", "trx_firmware"),
    (b"\x45\x3d\xcd\x28", "cramfs_le"),
    (b"\x28\xcd\x3d\x45", "cramfs_be"),
)


def _decode_squashfs_meta(data: bytes, off: int, endian: str) -> dict[str, Any] | None:
    if off + 96 > len(data):
        return None
    inodes, mkfs_time, block_size, frag_cnt, comp_id, _bl_log, _flags, _ids, s_maj, s_min, _root, bytes_used = struct.unpack_from(
        endian + "IIIIHHHHHHQQ", data, off + 4
    )
    if s_maj != 4 or block_size == 0 or (block_size & (block_size - 1)) != 0:
        return None
    return {
        "version": f"{s_maj}.{s_min}",
        "inodes": inodes,
        "block_size": block_size,
        "fragments": frag_cnt,
        "compression": _SQFS_COMP.get(comp_id, f"id_{comp_id}"),
        "bytes_used": bytes_used,
    }


_MAX_CARVE_WINDOWS = 1024
_MAX_CHANGEPOINTS = 200


def carve_firmware_bytes(data: bytes, *, window_size: int = 1024, max_records: int = 10_000) -> dict[str, Any]:
    """Compute entropy changepoints and scan embedded filesystem/compression signatures passively."""
    step = max(128, window_size)
    win_ents: list[dict[str, Any]] = []
    window_limit = step * _MAX_CARVE_WINDOWS
    windows_total = (len(data) + step - 1) // step if data else 0
    for off in range(0, min(len(data), window_limit), step):
        ent = _shannon_entropy(data[off : off + step])
        win_ents.append({"offset": off, "entropy": ent})
    omitted_windows = max(0, windows_total - len(win_ents))

    changepoints: list[dict[str, Any]] = []
    for i in range(1, len(win_ents)):
        delta = win_ents[i]["entropy"] - win_ents[i - 1]["entropy"]
        if abs(delta) >= 1.5:
            changepoints.append({
                "offset": win_ents[i]["offset"],
                "prev_entropy": win_ents[i - 1]["entropy"],
                "new_entropy": win_ents[i]["entropy"],
                "delta": round(delta, 4),
            })
    omitted_changepoints = max(0, len(changepoints) - _MAX_CHANGEPOINTS)

    regions: list[dict[str, Any]] = []
    omitted_regions = 0
    for magic, label in _CARVE_MAGICS:
        pos = 0
        while True:
            hit = data.find(magic, pos)
            if hit < 0:
                break
            meta: dict[str, Any] = {"offset": hit, "offset_hex": f"0x{hit:x}", "kind": label}
            if label == "squashfs_le":
                sq = _decode_squashfs_meta(data, hit, "<")
                if sq:
                    meta["details"] = sq
                elif hit > 0:
                    # Skip false-positive magic inside random bytes unless superblock validates at non-zero offset
                    pos = hit + 4
                    continue
            elif label == "squashfs_be":
                sq = _decode_squashfs_meta(data, hit, ">")
                if sq:
                    meta["details"] = sq
                elif hit > 0:
                    pos = hit + 4
                    continue
            elif label == "uboot_uimage" and hit + 64 <= len(data):
                ih_size = struct.unpack_from(">I", data, hit + 12)[0]
                meta["details"] = {"payload_size": ih_size}
            if len(regions) >= max_records:
                omitted_regions += 1
            else:
                regions.append(meta)
            pos = hit + len(magic)

    regions.sort(key=lambda r: r["offset"])
    return {
        "total_size": len(data),
        "window_size": step,
        "windows_sampled": len(win_ents),
        "windows_truncated": omitted_windows > 0,
        "omitted_windows": omitted_windows,
        "changepoint_count": len(changepoints),
        "changepoints": changepoints[:_MAX_CHANGEPOINTS],
        "omitted_changepoints": omitted_changepoints,
        "carved_region_count": len(regions),
        "carved_regions": regions,
        "regions_truncated": omitted_regions > 0,
        "omitted_regions": omitted_regions,
    }
