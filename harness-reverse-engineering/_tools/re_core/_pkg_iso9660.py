"""Passive ISO 9660 / Joliet disc image reader (stdlib only; zero mounting or execution)."""

from __future__ import annotations

import hashlib
from pathlib import Path
import re
import struct
from typing import Any

from .envelope import CoverageDeclaration, make_facet, sha256_hex
from .io_guard import BudgetExceededError, Budgets, TargetFailure, bounded_read_bytes

_SECTOR_SIZE = 2048
_PVD_OFFSET = 16 * _SECTOR_SIZE
_MAX_DESCRIPTORS = 64
_MAX_DEPTH = 64
_JOLIET_ESCAPES = (b"%/@", b"%/C", b"%/E")
_VERSION_SUFFIX_RE = re.compile(r";\d+$")


def has_iso9660_magic(data: bytes) -> bool:
    """Detect ISO 9660 (ECMA-119) CD001 volume descriptor signature at sector 16."""
    return len(data) >= _PVD_OFFSET + 6 and data[_PVD_OFFSET + 1 : _PVD_OFFSET + 6] == b"CD001"


def _both_u32(data: bytes, off: int, *, field: str, allow_mismatch: bool = False, limitations: list[str] | None = None) -> int:
    le = struct.unpack_from("<I", data, off)[0]
    be = struct.unpack_from(">I", data, off + 4)[0]
    if le != be:
        if allow_mismatch:
            if limitations is not None:
                limitations.append(f"Both-endian u32 mismatch in {field} at offset {off}: LE={le} BE={be}; using LE")
            return le
        raise TargetFailure("malformed", f"ISO 9660 both-endian u32 mismatch in {field}: LE={le} BE={be}", format="iso9660", offset=off, field=field)
    return le


def _both_u16(data: bytes, off: int, *, field: str) -> int:
    le = struct.unpack_from("<H", data, off)[0]
    be = struct.unpack_from(">H", data, off + 2)[0]
    if le != be:
        raise TargetFailure("malformed", f"ISO 9660 both-endian u16 mismatch in {field}: LE={le} BE={be}", format="iso9660", offset=off, field=field)
    return le


def _decode_iso_str(raw: bytes) -> str:
    return raw.decode("latin-1").rstrip(" \x00")


def _parse_dir_record(data: bytes, pos: int, limitations: list[str]) -> tuple[dict[str, Any], int]:
    rec_len = data[pos]
    if rec_len < 34 or pos + rec_len > len(data):
        raise TargetFailure("malformed", "ISO 9660 directory record length invalid or truncated", format="iso9660", offset=pos)
    ext_attr_len = data[pos + 1]
    extent_lba = _both_u32(data, pos + 2, field="extent_lba")
    data_len = _both_u32(data, pos + 10, field="data_length", allow_mismatch=True, limitations=limitations)
    flags = data[pos + 25]
    file_unit_size = data[pos + 26]
    interleave_gap = data[pos + 27]
    vol_seq = _both_u16(data, pos + 28, field="volume_sequence_number")
    id_len = data[pos + 32]
    if 33 + id_len > rec_len:
        raise TargetFailure("malformed", "ISO 9660 file identifier exceeds directory record", format="iso9660", offset=pos + 32)
    raw_id = data[pos + 33 : pos + 33 + id_len]
    return {
        "offset": pos,
        "ext_attr_len": ext_attr_len,
        "extent_lba": extent_lba,
        "data_len": data_len,
        "flags": flags,
        "is_dir": bool(flags & 0x02),
        "hidden": bool(flags & 0x01),
        "associated": bool(flags & 0x04),
        "multi_extent": bool(flags & 0x80),
        "file_unit_size": file_unit_size,
        "interleave_gap": interleave_gap,
        "vol_seq": vol_seq,
        "raw_id": raw_id,
    }, pos + rec_len


def _decode_identifier(raw_id: bytes, *, joliet: bool, limitations: list[str]) -> tuple[str, str]:
    if joliet:
        if len(raw_id) % 2 != 0:
            raise TargetFailure("malformed", "Joliet UCS-2 identifier has odd byte length", format="iso9660")
        try:
            source_name = raw_id.decode("utf-16-be", errors="strict")
        except UnicodeDecodeError as exc:
            raise TargetFailure("malformed", f"Invalid Joliet UCS-2 name: {exc}", format="iso9660") from exc
    else:
        if any(b > 0x7F for b in raw_id):
            limitations.append("Primary tree contains non-ASCII (>0x7F) identifier decoded as Latin-1")
        source_name = raw_id.decode("latin-1")
    clean = _VERSION_SUFFIX_RE.sub("", source_name)
    if clean.endswith(".") and len(clean) > 1:
        clean = clean[:-1]
    return source_name, clean


def _safe_entry_name(name: str, idx: int, limitations: list[str]) -> str:
    if not name or name in (".", "..") or any(ch in name for ch in ("/", "\\", "\x00")) or any(ord(ch) < 32 for ch in name):
        safe = f"entry-{idx}"
        limitations.append(f"Renamed unsafe ISO 9660 entry {name!r} to {safe!r}")
        return safe
    return name


def inspect_iso9660(path: Path, budgets: Budgets, *, strict_budgets: bool = False) -> dict[str, Any]:
    """Passively inventory an ISO 9660 / Joliet disc image without mounting or executing."""
    raw = bounded_read_bytes(path, budgets.max_bytes, operation="iso9660")
    if not has_iso9660_magic(raw):
        raise TargetFailure("unrecognized", "Missing ISO 9660 CD001 volume descriptor at sector 16", format="iso9660", path=path)

    limitations: list[str] = []
    pvd: dict[str, Any] | None = None
    root_primary: dict[str, Any] | None = None
    joliet_svd: dict[str, Any] | None = None
    root_joliet: dict[str, Any] | None = None
    other_trees = 0
    el_torito_sector: int | None = None
    descriptor_count = 0
    terminator_seen = False

    pos = _PVD_OFFSET
    while descriptor_count < _MAX_DESCRIPTORS and pos + _SECTOR_SIZE <= len(raw):
        vd = raw[pos : pos + _SECTOR_SIZE]
        if vd[1:6] != b"CD001":
            raise TargetFailure("malformed", f"Invalid ISO 9660 descriptor magic at offset {pos}", format="iso9660", path=path, offset=pos)
        vtype = vd[0]
        descriptor_count += 1
        if vtype == 255:
            terminator_seen = True
            break
        if vtype == 1:
            if vd[6] != 1:
                raise TargetFailure("unsupported", f"Unsupported PVD version {vd[6]}", format="iso9660", path=path, offset=pos)
            blk_sz = _both_u16(vd, 128, field="logical_block_size")
            if blk_sz != _SECTOR_SIZE:
                raise TargetFailure("unsupported", f"Unsupported ISO 9660 logical block size {blk_sz}", format="iso9660", path=path, offset=pos + 128)
            vol_space = _both_u32(vd, 80, field="volume_space_size")
            vol_set_sz = _both_u16(vd, 120, field="volume_set_size")
            vol_seq = _both_u16(vd, 124, field="volume_sequence_number")
            if vol_set_sz == 0 or vol_seq == 0 or vol_seq > vol_set_sz:
                raise TargetFailure("malformed", "Invalid ISO 9660 volume set/sequence numbers", format="iso9660", path=path, offset=pos + 120)
            if vol_space * _SECTOR_SIZE > len(raw):
                raise TargetFailure("truncated", "ISO 9660 volume_space_size exceeds file size", format="iso9660", path=path, available_bytes=len(raw), required_bytes=vol_space * _SECTOR_SIZE)
            root_rec, _ = _parse_dir_record(vd, 156, limitations)
            pvd = {
                "system_id": _decode_iso_str(vd[8:40]),
                "volume_id": _decode_iso_str(vd[40:72]),
                "volume_space_blocks": vol_space,
                "logical_block_size": blk_sz,
                "volume_set_size": vol_set_sz,
                "volume_sequence_number": vol_seq,
                "volume_set_id": _decode_iso_str(vd[190:318]),
                "publisher_id": _decode_iso_str(vd[318:446]),
                "data_preparer_id": _decode_iso_str(vd[446:574]),
                "application_id": _decode_iso_str(vd[574:702]),
            }
            root_primary = root_rec
        elif vtype == 0:
            if vd[6] != 1:
                raise TargetFailure("unsupported", f"Unsupported ISO 9660 boot record version {vd[6]}", format="iso9660", path=path, offset=pos)
            boot_sys = vd[7:39].rstrip(b"\x00 ")
            if boot_sys == b"EL TORITO SPECIFICATION":
                el_torito_sector = struct.unpack_from("<I", vd, 71)[0]
        elif vtype == 2:
            esc = vd[88:91]
            if vd[6] == 1 and esc in _JOLIET_ESCAPES and joliet_svd is None:
                j_space = _both_u32(vd, 80, field="joliet_volume_space_size")
                j_blk = _both_u16(vd, 128, field="joliet_logical_block_size")
                if pvd is not None and (j_space != pvd["volume_space_blocks"] or j_blk != pvd["logical_block_size"]):
                    raise TargetFailure("malformed", "Joliet descriptor disagrees with primary volume descriptor", format="iso9660", path=path, offset=pos)
                j_level = {b"%/@": 1, b"%/C": 2, b"%/E": 3}[esc]
                root_joliet, _ = _parse_dir_record(vd, 156, limitations)
                joliet_svd = {"joliet_level": j_level, "volume_id": vd[40:72].decode("utf-16-be", errors="replace").rstrip("\x00 ")}
            else:
                other_trees += 1
        pos += _SECTOR_SIZE

    if pvd is None or root_primary is None:
        raise TargetFailure("malformed", "Missing ISO 9660 Primary Volume Descriptor", format="iso9660", path=path)
    if not terminator_seen:
        raise TargetFailure("malformed", "Missing ISO 9660 volume descriptor terminator", format="iso9660", path=path)

    use_joliet = joliet_svd is not None and root_joliet is not None
    active_root = root_joliet if use_joliet else root_primary
    name_source = "joliet" if use_joliet else "primary"
    if use_joliet:
        limitations.append("Walked Joliet supplementary tree; primary ISO 9660 tree was not walked independently")
    if other_trees > 0:
        limitations.append(f"{other_trees} additional supplementary descriptor tree(s) were not walked")

    entries: list[dict[str, Any]] = []
    visited_extents: set[int] = set()
    dir_count = 0
    file_count = 0
    truncated = False
    omitted = 0

    def _walk_dir(extent_lba: int, data_len: int, prefix: str, depth: int) -> None:
        nonlocal dir_count, file_count, truncated, omitted
        if depth > _MAX_DEPTH:
            raise TargetFailure("malformed", f"ISO 9660 directory depth exceeds {_MAX_DEPTH}", format="iso9660", path=path)
        if extent_lba in visited_extents:
            raise TargetFailure("malformed", f"ISO 9660 directory cycle at LBA {extent_lba}", format="iso9660", path=path)
        visited_extents.add(extent_lba)

        dir_start = extent_lba * _SECTOR_SIZE
        dir_end = dir_start + data_len
        if dir_end > len(raw):
            raise TargetFailure("truncated", "ISO 9660 directory extent extends past EOF", format="iso9660", path=path, offset=dir_start)

        cur = dir_start
        pending_file: dict[str, Any] | None = None

        def _flush_pending() -> None:
            nonlocal file_count, truncated, omitted, pending_file
            if pending_file is None:
                return
            pf = pending_file
            pending_file = None
            if len(entries) >= budgets.max_members:
                if strict_budgets:
                    raise BudgetExceededError("max_members", budgets.max_members, operation="iso9660")
                truncated = True
                omitted += 1
                return
            file_count += 1
            if pf["interleaved"]:
                sha_val: str | None = None
                hash_status = "unavailable"
            else:
                hasher = hashlib.sha256()
                total_sz = 0
                for elba, elen in pf["extents"]:
                    s_off = elba * _SECTOR_SIZE
                    if s_off + elen > len(raw):
                        raise TargetFailure("truncated", "ISO 9660 file extent extends past EOF", format="iso9660", path=path, offset=s_off)
                    hasher.update(raw[s_off : s_off + elen])
                    total_sz += elen
                sha_val = hasher.hexdigest()
                hash_status = "verified"
            entries.append({
                "path": pf["path"],
                "source_name": pf["source_name"],
                "kind": "file",
                "size_bytes": pf["total_size"],
                "extent_count": len(pf["extents"]),
                "first_extent_lba": pf["extents"][0][0],
                "hidden": pf["hidden"],
                "associated": pf["associated"],
                "hash_status": hash_status,
                "sha256": sha_val,
            })

        while cur < dir_end:
            if raw[cur] == 0:
                next_sec = ((cur // _SECTOR_SIZE) + 1) * _SECTOR_SIZE
                cur = next_sec
                continue
            rec, next_cur = _parse_dir_record(raw, cur, limitations)
            cur = next_cur
            if rec["vol_seq"] == 0 or rec["vol_seq"] > pvd["volume_set_size"]:
                raise TargetFailure("malformed", "ISO 9660 entry has invalid volume_sequence_number", format="iso9660", path=path, offset=rec["offset"])
            if rec["vol_seq"] != pvd["volume_sequence_number"]:
                raise TargetFailure("unsupported", "Multi-volume ISO 9660 extent references another disc", format="iso9660", path=path)
            if rec["raw_id"] in (b"\x00", b"\x01"):
                continue

            src_name, clean_name = _decode_identifier(rec["raw_id"], joliet=use_joliet, limitations=limitations)
            safe_name = _safe_entry_name(clean_name, len(entries) + 1, limitations)
            rel_path = f"{prefix}/{safe_name}" if prefix else safe_name

            if rec["is_dir"]:
                _flush_pending()
                if len(entries) >= budgets.max_members:
                    if strict_budgets:
                        raise BudgetExceededError("max_members", budgets.max_members, operation="iso9660")
                    truncated = True
                    omitted += 1
                    continue
                dir_count += 1
                entries.append({
                    "path": rel_path,
                    "source_name": src_name,
                    "kind": "directory",
                    "size_bytes": rec["data_len"],
                    "extent_lba": rec["extent_lba"],
                    "hidden": rec["hidden"],
                })
                _walk_dir(rec["extent_lba"], rec["data_len"], rel_path, depth + 1)
            else:
                interleaved = rec["file_unit_size"] != 0 or rec["interleave_gap"] != 0
                if pending_file is not None and pending_file["raw_id"] == rec["raw_id"] and pending_file["associated"] == rec["associated"]:
                    pending_file["extents"].append((rec["extent_lba"], rec["data_len"]))
                    pending_file["total_size"] += rec["data_len"]
                    pending_file["interleaved"] = pending_file["interleaved"] or interleaved
                else:
                    _flush_pending()
                    pending_file = {
                        "path": rel_path,
                        "source_name": src_name,
                        "raw_id": rec["raw_id"],
                        "associated": rec["associated"],
                        "hidden": rec["hidden"],
                        "extents": [(rec["extent_lba"], rec["data_len"])],
                        "total_size": rec["data_len"],
                        "interleaved": interleaved,
                    }
                if not rec["multi_extent"]:
                    _flush_pending()
        _flush_pending()

    assert active_root is not None
    _walk_dir(active_root["extent_lba"], active_root["data_len"], "", 0)

    if use_joliet or other_trees > 0:
        cov = CoverageDeclaration(scope="container-entries", status="unknown", truncated=truncated, omitted_count=omitted)
    elif truncated:
        cov = CoverageDeclaration.partial(omitted, scope="container-entries", truncated=True)
    else:
        cov = CoverageDeclaration.complete(scope="container-entries")

    meta = {
        **pvd,
        "descriptor_count": descriptor_count,
        "name_source": name_source,
        "joliet_level": joliet_svd["joliet_level"] if joliet_svd else None,
        "el_torito_boot_catalog_sector": el_torito_sector,
        "directory_count": dir_count,
        "file_count": file_count,
        "member_count": len(entries),
        "limitations": limitations,
        "members": entries,
    }
    return {
        "kind": "iso9660",
        "summary": f"ISO 9660 ({pvd['volume_id'] or 'disc'}, {file_count} files, {name_source})",
        "facets": {"iso9660": make_facet("iso9660", meta, coverage=cov, item_count=len(entries))},
    }
