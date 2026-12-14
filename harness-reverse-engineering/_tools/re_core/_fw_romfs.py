"""Passive Linux romfs (-rom1fs-) filesystem image parser (stdlib only; zero mounting or extraction)."""

from __future__ import annotations

import posixpath
import struct
from typing import Any

from .envelope import CoverageDeclaration, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure

ROMFS_MAGIC = b"-rom1fs-"
ROMFS_HEADER_BYTES = 16
ROMFS_ALIGNMENT = 16
ROMFS_SUPERBLOCK_CHECKSUM_BYTES = 512
ROMFS_MAX_DIRECTORY_DEPTH = 64
ROMFS_MAX_VISITED_ENTRIES = 65_536
ROMFS_MAX_NAME_BYTES = 4096

_ENTRY_TYPES: dict[int, str] = {
    0: "hardlink",
    1: "directory",
    2: "regular_file",
    3: "symlink",
    4: "block_device",
    5: "character_device",
    6: "socket",
    7: "fifo",
}

_OMISSION_TYPES = {4, 5, 6, 7}


def _align16(offset: int) -> int:
    return (offset + 15) & ~15


def _padded_string_bytes(name_len: int) -> int:
    return ((name_len // ROMFS_ALIGNMENT) + 1) * ROMFS_ALIGNMENT


def romfs_word_sum(buf: bytes) -> int:
    """Compute big-endian 32-bit wrapping word sum (valid romfs checksums sum to 0)."""
    word_end = len(buf) - (len(buf) % 4)
    total = 0
    for off in range(0, word_end, 4):
        total = (total + struct.unpack_from(">I", buf, off)[0]) & 0xFFFFFFFF
    return total


def has_romfs_magic(data: bytes) -> bool:
    """Recognize leading -rom1fs- superblock magic with at least 16 header bytes."""
    return len(data) >= ROMFS_HEADER_BYTES and data[:8] == ROMFS_MAGIC


def _read_cstring(buf: bytes, start: int, limit: int, *, context: str) -> tuple[bytes, int]:
    end_limit = min(limit, len(buf), start + ROMFS_MAX_NAME_BYTES)
    nul_pos = buf.find(b"\x00", start, end_limit)
    if nul_pos < 0:
        raise TargetFailure("malformed", f"Unterminated NUL string in romfs {context} at offset {start}", operation="romfs")
    return buf[start:nul_pos], nul_pos


def inspect_romfs_bytes(
    data: bytes,
    *,
    max_records: int = 10_000,
    max_depth: int = ROMFS_MAX_DIRECTORY_DEPTH,
) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Passively inspect a Linux -rom1fs- image without mounting, writing, or following links."""
    if not has_romfs_magic(data):
        raise TargetFailure("unrecognized", "Target does not start with -rom1fs- magic", operation="romfs")

    full_size, super_checksum = struct.unpack_from(">II", data, 8)
    if full_size < ROMFS_HEADER_BYTES:
        raise TargetFailure("malformed", f"Invalid romfs full_size={full_size} (< 16)", operation="romfs")
    if full_size > len(data):
        raise TargetFailure("truncated", f"romfs full_size={full_size} exceeds input length {len(data)}", operation="romfs")

    chk_len = min(ROMFS_SUPERBLOCK_CHECKSUM_BYTES, full_size)
    if romfs_word_sum(data[:chk_len]) != 0:
        raise TargetFailure("malformed", "romfs superblock checksum mismatch", operation="romfs")

    vol_raw, _ = _read_cstring(data, ROMFS_HEADER_BYTES, full_size, context="volume_name")
    volume_name = vol_raw.decode("utf-8", errors="replace")
    root_entries_offset = ROMFS_HEADER_BYTES + _padded_string_bytes(len(vol_raw))
    if root_entries_offset > full_size:
        raise TargetFailure("malformed", "romfs volume name extends past full_size", operation="romfs")

    limitations: list[str] = []
    truncated = False
    trailing_bytes = len(data) - full_size
    if trailing_bytes > 0:
        limitations.append(f"Trailing bytes after declared full_size: {trailing_bytes} byte(s)")
        truncated = True

    entry_cap = min(max(1, max_records), ROMFS_MAX_VISITED_ENTRIES)
    visited_offsets: set[int] = set()
    entries: list[dict[str, Any]] = []
    omissions: list[dict[str, Any]] = []
    offset_to_path: dict[int, str] = {}
    hardlinks_to_resolve: list[dict[str, Any]] = []
    corrupt_headers = 0
    cycle_detected = False
    limit_stopped = False

    # Iterative DFS queue: (header_offset, parent_path, depth)
    stack: list[tuple[int, str, int]] = [(root_entries_offset, "", 0)] if root_entries_offset < full_size else []

    while stack:
        off, parent_path, depth = stack.pop()
        if off == 0:
            continue
        if len(entries) + len(omissions) >= entry_cap:
            limit_stopped = True
            truncated = True
            limitations.append(f"Stopped at max_visited_entries budget ({entry_cap})")
            break
        if depth > max_depth:
            limit_stopped = True
            truncated = True
            limitations.append(f"Directory depth exceeded max_depth={max_depth} near {parent_path or '/'}")
            continue
        if off in visited_offsets:
            cycle_detected = True
            truncated = True
            limitations.append(f"Offset cycle detected at 0x{off:x}")
            continue
        if off < root_entries_offset or off + ROMFS_HEADER_BYTES > full_size:
            truncated = True
            limitations.append(f"Out-of-bounds entry header offset 0x{off:x}")
            continue
        visited_offsets.add(off)

        next_word, spec_info, size, _hdr_chk = struct.unpack_from(">IIII", data, off)
        next_off = next_word & ~0xF
        executable = bool(next_word & 0x8)
        raw_type = next_word & 0x7
        kind = _ENTRY_TYPES.get(raw_type, f"unknown_{raw_type}")

        try:
            name_raw, _ = _read_cstring(data, off + ROMFS_HEADER_BYTES, full_size, context=f"entry@0x{off:x}")
        except TargetFailure as exc:
            corrupt_headers += 1
            truncated = True
            limitations.append(exc.reason)
            continue

        entry_name = name_raw.decode("utf-8", errors="replace")
        hdr_end = off + ROMFS_HEADER_BYTES + _padded_string_bytes(len(name_raw))
        if hdr_end > full_size:
            corrupt_headers += 1
            truncated = True
            limitations.append(f"Entry header for {entry_name!r} at 0x{off:x} exceeds full_size")
            continue

        hdr_chk_valid = romfs_word_sum(data[off:hdr_end]) == 0
        if not hdr_chk_valid:
            corrupt_headers += 1
            truncated = True
            limitations.append(f"Entry header checksum invalid for {entry_name!r} at 0x{off:x}")

        # Queue sibling before descending into directory children so DFS order stays deterministic.
        if next_off != 0:
            stack.append((next_off, parent_path, depth))

        if entry_name in {".", ".."}:
            # Self and parent directory links do not emit child entries or recurse.
            if entry_name == ".":
                offset_to_path[off] = parent_path or "/"
            continue

        rel_path = posixpath.join(parent_path, entry_name) if parent_path else f"/{entry_name}"
        if not rel_path.startswith("/"):
            rel_path = "/" + rel_path
        offset_to_path[off] = rel_path

        if raw_type in _OMISSION_TYPES:
            omissions.append({"path": rel_path, "kind": kind, "header_offset": off, "spec_info": spec_info})
            continue

        data_offset: int | None = None
        payload_digest: str | None = None
        link_target: str | None = None
        entry_truncated = False

        if raw_type == 1:  # directory
            child_off = spec_info
            if child_off != 0:
                stack.append((child_off, rel_path, depth + 1))
        elif raw_type == 2:  # regular file
            data_offset = hdr_end
            avail = max(0, full_size - hdr_end)
            if size > avail:
                entry_truncated = True
                truncated = True
                limitations.append(f"Regular file {rel_path} truncated ({avail}/{size} bytes within full_size)")
            payload_slice = data[hdr_end : hdr_end + min(size, avail)]
            payload_digest = sha256_hex(payload_slice)
        elif raw_type == 3:  # symlink (passive target extraction only)
            data_offset = hdr_end
            avail = max(0, full_size - hdr_end)
            if size > avail:
                entry_truncated = True
                truncated = True
                limitations.append(f"Symlink {rel_path} truncated ({avail}/{size} bytes within full_size)")
            target_slice = data[hdr_end : hdr_end + min(size, avail)]
            link_target = target_slice.decode("utf-8", errors="replace")

        rec: dict[str, Any] = {
            "path": rel_path,
            "name": entry_name,
            "kind": kind,
            "header_offset": off,
            "data_offset": data_offset,
            "size": size if raw_type in (2, 3) else None,
            "spec_info": spec_info,
            "executable": executable,
            "header_checksum_valid": hdr_chk_valid,
            "sha256": payload_digest,
            "link_target": link_target,
            "truncated": entry_truncated,
        }
        if raw_type == 0:
            hardlinks_to_resolve.append(rec)
        entries.append(rec)

    for rec in hardlinks_to_resolve:
        target_off = int(rec["spec_info"])
        rec["link_target"] = offset_to_path.get(target_off)

    if omissions:
        limitations.append(f"Omitted {len(omissions)} special device/FIFO/socket inode(s) from regular traversal")

    cov = (
        CoverageDeclaration.partial(scope="container-entries")
        if (truncated or corrupt_headers > 0 or cycle_detected or limit_stopped)
        else CoverageDeclaration.complete(scope="container-entries")
    )
    summary = {
        "volume_name": volume_name,
        "full_size": full_size,
        "input_bytes": len(data),
        "trailing_bytes": trailing_bytes,
        "root_entries_offset": root_entries_offset,
        "entry_count": len(entries),
        "directory_count": sum(1 for e in entries if e["kind"] == "directory"),
        "file_count": sum(1 for e in entries if e["kind"] == "regular_file"),
        "symlink_count": sum(1 for e in entries if e["kind"] == "symlink"),
        "hardlink_count": sum(1 for e in entries if e["kind"] == "hardlink"),
        "omission_count": len(omissions),
        "corrupt_headers": corrupt_headers,
        "cycle_detected": cycle_detected,
        "limit_stopped": limit_stopped,
        "limitations": limitations,
    }
    facets = [
        make_facet("romfs_image", summary, coverage=cov),
        make_facet("romfs_entries", entries, coverage=cov, item_count=len(entries)),
    ]
    if omissions:
        facets.append(make_facet("romfs_omissions", omissions, coverage=cov, item_count=len(omissions)))
    sigs = [
        make_signature(
            "format",
            "romfs_image",
            {"volume_name": volume_name, "full_size": full_size, "entries": len(entries)},
        )
    ]
    return "romfs-image", f"Linux romfs ({volume_name!r}, {full_size}B, {len(entries)} entries)", facets, sigs
