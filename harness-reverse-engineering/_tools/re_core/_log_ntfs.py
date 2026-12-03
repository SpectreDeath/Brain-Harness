"""Passive NTFS $MFT (FILE records + USA fixup + timestomp check + ADS) & $UsnJrnl parser."""

from __future__ import annotations

from datetime import datetime, timezone
import struct
from typing import Any

from .envelope import CoverageDeclaration, make_facet, make_signature
from .io_guard import TargetFailure

_FILETIME_EPOCH_DIFF = 116444736000000000
_USN_REASONS = {
    0x00000001: "DATA_OVERWRITE",
    0x00000002: "DATA_EXTEND",
    0x00000100: "FILE_CREATE",
    0x00000200: "FILE_DELETE",
    0x00001000: "RENAME_OLD_NAME",
    0x00002000: "RENAME_NEW_NAME",
    0x00008000: "BASIC_INFO_CHANGE",
    0x80000000: "CLOSE",
}


def _ft_to_iso(ft: int) -> tuple[str | None, float | None]:
    if ft <= _FILETIME_EPOCH_DIFF:
        return None, None
    secs = (ft - _FILETIME_EPOCH_DIFF) / 10_000_000
    try:
        return datetime.fromtimestamp(secs, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), secs
    except (OverflowError, OSError, ValueError):
        return None, None


def _apply_usa_fixup(raw_rec: bytes) -> bytes:
    rec = bytearray(raw_rec)
    usa_off, usa_cnt = struct.unpack_from("<HH", rec, 4)
    if usa_cnt < 2 or usa_off + usa_cnt * 2 > len(rec):
        raise TargetFailure("malformed", "Invalid NTFS MFT Update Sequence Array bounds", format="ntfs-mft")
    usn_sig = rec[usa_off : usa_off + 2]
    for sec_idx in range(1, usa_cnt):
        sec_end = sec_idx * 512
        if sec_end > len(rec):
            break
        if rec[sec_end - 2 : sec_end] != usn_sig:
            raise TargetFailure("malformed", f"NTFS MFT fixup mismatch at sector {sec_idx}", format="ntfs-mft")
        repl_off = usa_off + sec_idx * 2
        rec[sec_end - 2 : sec_end] = rec[repl_off : repl_off + 2]
    return bytes(rec)


def _inspect_mft_bytes(data: bytes, max_records: int) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    rec_sz = 1024
    total_recs = len(data) // rec_sz
    entries: list[dict[str, Any]] = []
    truncated = total_recs > max_records

    for idx in range(min(total_recs, max_records)):
        chunk = data[idx * rec_sz : (idx + 1) * rec_sz]
        if chunk[:4] != b"FILE":
            continue
        rec = _apply_usa_fixup(chunk)
        attr_off, flags = struct.unpack_from("<HH", rec, 20)
        si_created_s: float | None = None
        si_created_iso: str | None = None
        fn_created_s: float | None = None
        fn_created_iso: str | None = None
        filenames: list[str] = []
        ads_streams: list[dict[str, Any]] = []
        default_data_size: int | None = None

        pos = attr_off
        while pos + 16 <= len(rec):
            atype, alen = struct.unpack_from("<II", rec, pos)
            if atype == 0xFFFFFFFF or alen < 16 or pos + alen > len(rec):
                break
            non_res = rec[pos + 8]
            name_len = rec[pos + 9]
            name_off = struct.unpack_from("<H", rec, pos + 10)[0]
            attr_name = ""
            if name_len and pos + name_off + name_len * 2 <= pos + alen:
                attr_name = rec[pos + name_off : pos + name_off + name_len * 2].decode("utf-16-le", errors="replace")

            val_off = struct.unpack_from("<H", rec, pos + 20)[0] if not non_res else 0
            if atype == 0x10 and not non_res and pos + val_off + 32 <= pos + alen:
                c_ft = struct.unpack_from("<Q", rec, pos + val_off)[0]
                si_created_iso, si_created_s = _ft_to_iso(c_ft)
            elif atype == 0x30 and not non_res and pos + val_off + 66 <= pos + alen:
                c_ft = struct.unpack_from("<Q", rec, pos + val_off + 8)[0]
                fn_created_iso, fn_created_s = _ft_to_iso(c_ft)
                nlen_chars = rec[pos + val_off + 64]
                if pos + val_off + 66 + nlen_chars * 2 <= pos + alen:
                    filenames.append(rec[pos + val_off + 66 : pos + val_off + 66 + nlen_chars * 2].decode("utf-16-le", errors="replace"))
            elif atype == 0x80:
                dsz = struct.unpack_from("<Q", rec, pos + 48)[0] if non_res and pos + 56 <= pos + alen else struct.unpack_from("<I", rec, pos + 16)[0]
                if attr_name:
                    ads_streams.append({"name": attr_name, "size": dsz})
                else:
                    default_data_size = dsz
            pos += alen

        timestomp_suspect = (
            si_created_s is not None
            and fn_created_s is not None
            and abs(fn_created_s - si_created_s) > 86400.0
        )
        entries.append({
            "record_index": idx,
            "in_use": bool(flags & 0x01),
            "is_directory": bool(flags & 0x02),
            "filenames": filenames,
            "si_created": si_created_iso,
            "fn_created": fn_created_iso,
            "timestomp_suspect": timestomp_suspect,
            "data_size": default_data_size,
            "alternate_data_streams": ads_streams,
        })

    cov = CoverageDeclaration.partial(scope="container-entries") if truncated else CoverageDeclaration.complete(scope="container-entries")
    facets = [
        make_facet("ntfs_mft_records", entries, coverage=cov, item_count=len(entries)),
        make_facet("ntfs_summary", {"kind": "mft", "record_count": len(entries), "timestomp_suspects": sum(1 for e in entries if e["timestomp_suspect"])}),
    ]
    return "ntfs-mft", f"NTFS $MFT ({len(entries)} FILE records)", facets, [make_signature("format", "ntfs_mft", {"records": len(entries)})]


def _inspect_usn_bytes(data: bytes, max_records: int) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    pos = 0
    records: list[dict[str, Any]] = []
    while pos + 60 <= len(data) and len(records) < max_records:
        rlen, maj, minv = struct.unpack_from("<IHH", data, pos)
        if rlen == 0:
            pos += 8
            continue
        if rlen < 60 or maj not in (2, 3) or pos + rlen > len(data):
            break
        if maj == 2:
            frn, pfrn, usn, ft, reason, _src, _sec, attr, fn_len, fn_off = struct.unpack_from("<QQQqIIIIHH", data, pos + 8)
        else:
            fn_len, fn_off = struct.unpack_from("<HH", data, pos + 72)
            usn, ft, reason, attr = struct.unpack_from("<QqII", data, pos + 40)
        fname = ""
        if fn_len and pos + fn_off + fn_len <= pos + rlen:
            fname = data[pos + fn_off : pos + fn_off + fn_len].decode("utf-16-le", errors="replace")
        iso, _ = _ft_to_iso(ft)
        records.append({
            "usn": usn,
            "version": maj,
            "timestamp": iso,
            "filename": fname,
            "reasons": [name for bit, name in _USN_REASONS.items() if reason & bit],
        })
        pos += rlen
    facets = [make_facet("ntfs_usn_records", records, item_count=len(records))]
    return "ntfs-usnjrnl", f"NTFS $UsnJrnl ({len(records)} records)", facets, [make_signature("format", "ntfs_usnjrnl", {"records": len(records)})]


def inspect_ntfs_bytes(data: bytes, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Dispatch NTFS $MFT FILE records or $UsnJrnl journal records passively."""
    if len(data) >= 1024 and data[:4] == b"FILE":
        return _inspect_mft_bytes(data, max_records)
    if len(data) >= 60:
        rlen, maj, _min = struct.unpack_from("<IHH", data, 0)
        if rlen >= 60 and maj in (2, 3):
            return _inspect_usn_bytes(data, max_records)
    raise TargetFailure("unrecognized", "Expected NTFS $MFT ('FILE') or $UsnJrnl v2/v3 record stream", format="ntfs")
