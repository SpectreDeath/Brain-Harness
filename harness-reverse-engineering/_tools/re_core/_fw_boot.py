"""Passive boot, flash, FIT, AVB vbmeta, sparse, OTA CrAU, MBN, ESP32/NVS & bFLT parsers."""

from __future__ import annotations

import hashlib
import struct
import zlib
from typing import Any

from ._fw_dtb import FDT_MAGIC, parse_fdt_blob
from ._fw_mcuboot import has_mcuboot_header, inspect_mcuboot_bytes
from .envelope import CoverageDeclaration, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure

_UIMAGE_OS = {5: "linux", 17: "firmware"}
_UIMAGE_ARCH = {2: "arm", 5: "mips", 7: "powerpc", 10: "x86", 22: "arm64", 26: "riscv"}
_UIMAGE_TYPE = {2: "kernel", 3: "ramdisk", 4: "multi", 5: "firmware", 7: "script", 8: "filesystem", 9: "flat_dt"}
_UIMAGE_COMP = {0: "none", 1: "gzip", 2: "bzip2", 3: "lzma", 4: "lzo", 5: "lz4", 6: "zstd"}

_AVB_ALGS = {0: "NONE", 1: "SHA256_RSA2048", 2: "SHA256_RSA4096", 3: "SHA256_RSA8192", 4: "SHA512_RSA2048", 5: "SHA512_RSA4096", 6: "SHA512_RSA8192"}
_SPARSE_TYPES = {0xCAC1: "RAW", 0xCAC2: "FILL", 0xCAC3: "DONT_CARE", 0xCAC4: "CRC32"}


def inspect_fit_bytes(data: bytes, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse U-Boot FIT (Flattened Image Tree) layered cleanly on _fw_dtb.parse_fdt_blob."""
    fdt = parse_fdt_blob(data, max_records=max_records)
    images: list[dict[str, Any]] = []
    configs: list[dict[str, Any]] = []
    for node in fdt["nodes"]:
        p = node["path"]
        props = node["properties"]
        if p.startswith("/images/") and p.count("/") == 2:
            images.append({
                "name": node["name"],
                "description": (props.get("description", {}).get("strings") or [None])[0],
                "type": (props.get("type", {}).get("strings") or [None])[0],
                "arch": (props.get("arch", {}).get("strings") or [None])[0],
                "os": (props.get("os", {}).get("strings") or [None])[0],
                "compression": (props.get("compression", {}).get("strings") or [None])[0],
                "data_size": props.get("data", {}).get("size"),
            })
        elif p.startswith("/configurations/") and p.count("/") == 2:
            configs.append({
                "name": node["name"],
                "description": (props.get("description", {}).get("strings") or [None])[0],
                "kernel": (props.get("kernel", {}).get("strings") or [None])[0],
                "fdt": (props.get("fdt", {}).get("strings") or [None])[0],
                "ramdisk": (props.get("ramdisk", {}).get("strings") or [None])[0],
            })
    summary = {"image_count": len(images), "config_count": len(configs), "root_description": fdt["derived"]["root_model"]}
    facets = [
        make_facet("fit_summary", summary),
        make_facet("fit_images", images, item_count=len(images)),
        make_facet("fit_configurations", configs, item_count=len(configs)),
    ]
    return "uboot-fit", f"U-Boot FIT ({len(images)} images, {len(configs)} configs)", facets, [make_signature("format", "uboot_fit", summary)]


_NVS_PAGE_BYTES = 4096
_NVS_ENTRY_COUNT = 126
_NVS_PAGE_STATES = {
    0xFFFFFFFF: "empty",
    0xFFFFFFFE: "active",
    0xFFFFFFFC: "full",
    0xFFFFFFF8: "freeing",
    0xFFFFFFF0: "corrupt",
    0x00000000: "invalid",
}
_NVS_READABLE_STATES = frozenset({"active", "full", "freeing"})
_NVS_PRIMITIVES: dict[int, tuple[str, str]] = {
    0x01: ("u8", "<B"),
    0x11: ("i8", "<b"),
    0x02: ("u16", "<H"),
    0x12: ("i16", "<h"),
    0x04: ("u32", "<I"),
    0x14: ("i32", "<i"),
    0x08: ("u64", "<Q"),
    0x18: ("i64", "<q"),
    0x24: ("float", "<f"),
    0x28: ("double", "<d"),
}


def _esp_idf_crc32(buf: bytes) -> int:
    return zlib.crc32(buf, 0xFFFFFFFF) & 0xFFFFFFFF


def has_esp_nvs_header(data: bytes) -> bool:
    """Detect standalone 4096-byte-multiple ESP-IDF v1/v2 NVS partitions via page header CRC32."""
    if len(data) < _NVS_PAGE_BYTES or len(data) % _NVS_PAGE_BYTES != 0:
        return False
    state_raw = struct.unpack_from("<I", data, 0)[0]
    state = _NVS_PAGE_STATES.get(state_raw)
    if state not in {"active", "full", "freeing", "corrupt"}:
        return False
    if data[8] not in (0xFE, 0xFF) or data[9:28] != b"\xff" * 19:
        return False
    return _esp_idf_crc32(data[4:28]) == struct.unpack_from("<I", data, 28)[0]


def inspect_esp_nvs_bytes(data: bytes, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Decode ESP-IDF v1/v2 NVS 4 KiB pages, namespaces, and entries without target execution (#14436)."""
    if len(data) < _NVS_PAGE_BYTES or len(data) % _NVS_PAGE_BYTES != 0:
        raise TargetFailure("malformed", "ESP-IDF NVS partition size must be a positive multiple of 4096 bytes", format="esp-nvs")

    page_count = len(data) // _NVS_PAGE_BYTES
    pages: list[dict[str, Any]] = []
    namespaces: dict[int, str] = {0: "namespace"}
    entries: list[dict[str, Any]] = []
    anomalies: list[str] = []
    corrupt_items = 0
    undecoded_pages = 0
    truncated = False

    for p_idx in range(page_count):
        p_off = p_idx * _NVS_PAGE_BYTES
        page = data[p_off : p_off + _NVS_PAGE_BYTES]
        state_raw, seq_no = struct.unpack_from("<II", page, 0)
        ver_byte = page[8]
        hdr_crc = struct.unpack_from("<I", page, 28)[0]
        state_name = _NVS_PAGE_STATES.get(state_raw, f"unknown_0x{state_raw:08x}")
        hdr_crc_valid = _esp_idf_crc32(page[4:28]) == hdr_crc if state_name != "empty" else True
        walk_ok = state_name in _NVS_READABLE_STATES and hdr_crc_valid and ver_byte in (0xFE, 0xFF)
        if state_name in _NVS_READABLE_STATES and not walk_ok:
            undecoded_pages += 1
            anomalies.append(f"page {p_idx} ({state_name}) header invalid or encrypted (header_crc_valid={hdr_crc_valid})")

        bitmap = page[32:64]
        slot_counts = {"empty": 0, "written": 0, "erased": 0, "illegal": 0}
        for s in range(_NVS_ENTRY_COUNT):
            bits = (bitmap[s >> 2] >> ((s & 3) * 2)) & 3
            sname = {3: "empty", 2: "written", 0: "erased"}.get(bits, "illegal")
            slot_counts[sname] += 1

        pages.append({
            "page_index": p_idx,
            "file_offset": p_off,
            "state": state_name,
            "seq_no": seq_no if state_name != "empty" else None,
            "format_version": (2 if ver_byte == 0xFE else (1 if ver_byte == 0xFF else None)),
            "header_crc_valid": hdr_crc_valid,
            "entries_decoded": walk_ok,
            "slot_counts": slot_counts,
        })
        if not walk_ok:
            continue

        slot = 0
        while slot < _NVS_ENTRY_COUNT:
            bits = (bitmap[slot >> 2] >> ((slot & 3) * 2)) & 3
            if bits != 2:
                slot += 1
                continue
            s_off = 64 + slot * 32
            raw_slot = page[s_off : s_off + 32]
            ns_idx, tcode, span, chunk_idx, item_crc = struct.unpack_from("<BBBBI", raw_slot, 0)
            calc_crc = _esp_idf_crc32(raw_slot[0:4] + raw_slot[8:32])
            if calc_crc != item_crc or span == 0 or slot + span > _NVS_ENTRY_COUNT:
                corrupt_items += 1
                slot += 1
                continue

            key_raw = raw_slot[8:24].split(b"\x00", 1)[0]
            key_txt = key_raw.decode("utf-8", errors="replace")

            if ns_idx == 0 and tcode == 0x01:
                ns_id = raw_slot[24]
                namespaces[ns_id] = key_txt
            elif tcode in _NVS_PRIMITIVES:
                dtype, fmt = _NVS_PRIMITIVES[tcode]
                val = struct.unpack_from(fmt, raw_slot, 24)[0]
                entries.append({
                    "page_index": p_idx,
                    "seq_no": seq_no,
                    "slot": slot,
                    "ns_index": ns_idx,
                    "namespace": namespaces.get(ns_idx, f"ns_{ns_idx}"),
                    "key": key_txt,
                    "data_type": dtype,
                    "value": val,
                })
            elif tcode in (0x21, 0x41, 0x42):  # sz, blob, blob_data
                d_len, d_crc = struct.unpack_from("<HI", raw_slot, 24)
                max_avail = (span - 1) * 32
                if d_len > max_avail:
                    corrupt_items += 1
                    slot += 1
                    continue
                payload = page[s_off + 32 : s_off + 32 + d_len]
                d_crc_valid = _esp_idf_crc32(payload) == d_crc
                rec: dict[str, Any] = {
                    "page_index": p_idx,
                    "seq_no": seq_no,
                    "slot": slot,
                    "ns_index": ns_idx,
                    "namespace": namespaces.get(ns_idx, f"ns_{ns_idx}"),
                    "key": key_txt,
                    "data_type": {0x21: "sz", 0x41: "blob", 0x42: "blob_data"}[tcode],
                    "size_bytes": d_len,
                    "data_crc_valid": d_crc_valid,
                    "sha256": sha256_hex(payload),
                }
                if tcode == 0x21:
                    rec["value_text"] = payload.rstrip(b"\x00").decode("utf-8", errors="replace")
                else:
                    rec["blob_preview_hex"] = payload[:32].hex()
                if tcode == 0x42:
                    rec["chunk_index"] = chunk_idx
                entries.append(rec)
            elif tcode == 0x48:  # blob_idx
                total_sz = struct.unpack_from("<I", raw_slot, 24)[0]
                c_cnt, c_start = raw_slot[28], raw_slot[29]
                entries.append({
                    "page_index": p_idx,
                    "seq_no": seq_no,
                    "slot": slot,
                    "ns_index": ns_idx,
                    "namespace": namespaces.get(ns_idx, f"ns_{ns_idx}"),
                    "key": key_txt,
                    "data_type": "blob_idx",
                    "total_size": total_sz,
                    "chunk_count": c_cnt,
                    "chunk_start": c_start,
                })

            if len(entries) >= max_records:
                truncated = True
                break
            slot += span
        if truncated:
            break

    cov = (
        CoverageDeclaration.partial(scope="container-entries")
        if (truncated or corrupt_items > 0 or undecoded_pages > 0)
        else CoverageDeclaration.complete(scope="container-entries")
    )
    summary = {
        "page_count": page_count,
        "namespace_count": len(namespaces) - 1,
        "entry_count": len(entries),
        "corrupt_item_count": corrupt_items,
        "undecoded_page_count": undecoded_pages,
    }
    facets = [
        make_facet("esp_nvs_summary", summary, coverage=cov),
        make_facet("esp_nvs_pages", pages, item_count=len(pages)),
        make_facet("esp_nvs_namespaces", [{"id": k, "name": v} for k, v in sorted(namespaces.items()) if k != 0], item_count=max(0, len(namespaces) - 1)),
        make_facet("esp_nvs_entries", entries, coverage=cov, item_count=len(entries)),
    ]
    if anomalies:
        facets.append(make_facet("anomalies", anomalies, item_count=len(anomalies)))
    return "esp-nvs", f"ESP-IDF NVS ({page_count} pages, {len(entries)} entries)", facets, [make_signature("format", "esp_nvs", summary)]


def has_android_super_header(data: bytes) -> bool:
    """Detect Android dynamic partition `super` geometry (0x616c4467) or standalone metadata (0x414c5030)."""
    for off in (0, 4096, 8192):
        if len(data) >= off + 8 and struct.unpack_from("<II", data, off) == (0x616C4467, 52):
            return True
    if len(data) >= 128 and struct.unpack_from("<I", data, 0)[0] == 0x414C5030:
        return True
    return False


def inspect_android_super_bytes(data: bytes, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Decode Android `super` image geometry and checksummed logical partition tables (#14928)."""
    geom_off: int | None = None
    for off in (4096, 8192, 0):
        if len(data) >= off + 52 and struct.unpack_from("<II", data, off) == (0x616C4467, 52):
            geom_off = off
            break

    geometry_info: dict[str, Any] | None = None
    if geom_off is not None:
        g = bytearray(data[geom_off : geom_off + 52])
        expected_g_sha = bytes(g[8:40])
        g[8:40] = b"\x00" * 32
        if hashlib.sha256(g).digest() != expected_g_sha:
            raise TargetFailure("malformed", "Android super geometry SHA-256 mismatch", format="android-super-image", offset=geom_off + 8)
        meta_max_sz, slot_cnt, blk_sz = struct.unpack_from("<III", data, geom_off + 40)
        geometry_info = {
            "offset": geom_off,
            "metadata_max_size": meta_max_sz,
            "metadata_slot_count": slot_cnt,
            "logical_block_size": blk_sz,
            "geometry_sha256": expected_g_sha.hex(),
        }
        meta_off = 12288 if geom_off in (4096, 8192) else 52
    elif len(data) >= 128 and struct.unpack_from("<I", data, 0)[0] == 0x414C5030:
        meta_off = 0
    else:
        raise TargetFailure("unrecognized", "Missing Android super geometry or metadata header", format="android-super-image")

    if meta_off + 128 > len(data):
        raise TargetFailure("truncated", "Android super metadata header truncated", format="android-super-image", offset=meta_off)
    if struct.unpack_from("<I", data, meta_off)[0] != 0x414C5030:
        raise TargetFailure("malformed", "Invalid Android super metadata header magic", format="android-super-image", offset=meta_off)
    maj, minv, hdr_sz = struct.unpack_from("<HHI", data, meta_off + 4)
    if maj != 10 or minv > 2 or hdr_sz not in (128, 256) or meta_off + hdr_sz > len(data):
        raise TargetFailure("malformed", f"Invalid Android super metadata header v{maj}.{minv} size={hdr_sz}", format="android-super-image", offset=meta_off + 4)

    hdr_buf = bytearray(data[meta_off : meta_off + hdr_sz])
    expected_h_sha = bytes(hdr_buf[12:44])
    hdr_buf[12:44] = b"\x00" * 32
    if hashlib.sha256(hdr_buf).digest() != expected_h_sha:
        raise TargetFailure("malformed", "Android super header SHA-256 mismatch", format="android-super-image", offset=meta_off + 12)

    tables_sz = struct.unpack_from("<I", data, meta_off + 44)[0]
    expected_t_sha = data[meta_off + 48 : meta_off + 80]
    tables_off = meta_off + hdr_sz
    if tables_off + tables_sz > len(data):
        raise TargetFailure("truncated", "Android super tables extend past EOF", format="android-super-image", offset=tables_off)
    tables_raw = data[tables_off : tables_off + tables_sz]
    if hashlib.sha256(tables_raw).digest() != expected_t_sha:
        raise TargetFailure("malformed", "Android super tables SHA-256 mismatch", format="android-super-image", offset=meta_off + 48)

    p_off, p_cnt, p_stride = struct.unpack_from("<III", data, meta_off + 80)
    e_off, e_cnt, e_stride = struct.unpack_from("<III", data, meta_off + 92)
    g_off, g_cnt, g_stride = struct.unpack_from("<III", data, meta_off + 104)
    d_off, d_cnt, d_stride = struct.unpack_from("<III", data, meta_off + 116)
    if (p_stride, e_stride, g_stride, d_stride) != (52, 24, 48, 64):
        raise TargetFailure("malformed", "Unexpected Android super table stride", format="android-super-image", offset=meta_off + 80)

    def _name36(rec: bytes) -> str:
        return rec[:36].split(b"\x00", 1)[0].decode("utf-8", errors="replace")

    groups = []
    for gi in range(min(g_cnt, max_records)):
        rec = tables_raw[g_off + gi * 48 : g_off + (gi + 1) * 48]
        g_flags, g_max = struct.unpack_from("<IQ", rec, 36)
        groups.append({"name": _name36(rec), "flags": f"0x{g_flags:08x}", "maximum_size": g_max})

    extents = []
    for ei in range(min(e_cnt, max_records)):
        rec = tables_raw[e_off + ei * 24 : e_off + (ei + 1) * 24]
        sectors, t_type, p_sector, dev_idx = struct.unpack_from("<QIQI", rec, 0)
        extents.append({
            "kind": "zero" if t_type == 1 else ("linear" if t_type == 0 else f"type_{t_type}"),
            "num_sectors": sectors,
            "length_bytes": sectors * 512,
            "physical_sector": p_sector,
            "device_index": dev_idx,
        })

    partitions = []
    for pi in range(min(p_cnt, max_records)):
        rec = tables_raw[p_off + pi * 52 : p_off + (pi + 1) * 52]
        attrs, first_ext, ext_cnt, grp_idx = struct.unpack_from("<IIII", rec, 36)
        part_exts = extents[first_ext : first_ext + ext_cnt] if first_ext + ext_cnt <= len(extents) else []
        partitions.append({
            "name": _name36(rec),
            "group": groups[grp_idx]["name"] if grp_idx < len(groups) else f"group_{grp_idx}",
            "attributes": f"0x{attrs:08x}",
            "extent_count": ext_cnt,
            "total_bytes": sum(e["length_bytes"] for e in part_exts),
            "extents": part_exts,
        })

    summary = {
        "version": f"{maj}.{minv}",
        "geometry": geometry_info,
        "header_sha256": expected_h_sha.hex(),
        "tables_sha256": expected_t_sha.hex(),
        "partition_count": p_cnt,
        "extent_count": e_cnt,
        "group_count": g_cnt,
        "block_device_count": d_cnt,
    }
    facets = [
        make_facet("android_super_summary", summary),
        make_facet("android_super_groups", groups, item_count=len(groups)),
        make_facet("android_super_partitions", partitions, item_count=len(partitions)),
    ]
    return "android-super-image", f"Android super v{maj}.{minv} ({p_cnt} partitions, {g_cnt} groups)", facets, [make_signature("format", "android_super", {"partitions": p_cnt})]


def inspect_boot_flash_bytes(data: bytes, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Auto-detect & parse Android bootimg/vbmeta/sparse/super/OTA CrAU, U-Boot uImage/FIT, MCUboot, ESP32/NVS, Qualcomm MBN, uClinux bFLT."""
    if len(data) < 16:
        if has_mcuboot_header(data):
            return inspect_mcuboot_bytes(data, max_records=max_records)
        raise TargetFailure("truncated", "Image shorter than 16 bytes", format="firmware-boot")
    if has_android_super_header(data):
        return inspect_android_super_bytes(data, max_records=max_records)
    if has_esp_nvs_header(data):
        return inspect_esp_nvs_bytes(data, max_records=max_records)
    if has_mcuboot_header(data):
        return inspect_mcuboot_bytes(data, max_records=max_records)

    # 1. Android Boot Image ("ANDROID!")
    if data[:8] == b"ANDROID!":
        if len(data) < 64:
            raise TargetFailure("truncated", "Android boot header < 64 bytes", format="android-boot")
        kern_sz, kern_addr, ram_sz, ram_addr, sec_sz, sec_addr, tags_addr, page_sz, hdr_ver, os_ver = struct.unpack_from("<10I", data, 8)
        name = data[48:64].split(b"\x00", 1)[0].decode("utf-8", errors="replace") if hdr_ver < 3 else ""
        cmdline = data[64:576].split(b"\x00", 1)[0].decode("utf-8", errors="replace") if len(data) >= 576 and hdr_ver < 3 else ""
        meta = {
            "header_version": hdr_ver,
            "page_size": page_sz,
            "kernel_size": kern_sz,
            "ramdisk_size": ram_sz,
            "second_size": sec_sz,
            "os_version": f"0x{os_ver:08x}",
            "name": name,
            "cmdline": cmdline,
        }
        return "android-boot-image", f"Android Boot Image v{hdr_ver}", [make_facet("android_boot", meta)], [make_signature("format", "android_boot", {"version": hdr_ver})]

    # 2. Android Verified Boot vbmeta ("AVB0")
    if data[:4] == b"AVB0":
        if len(data) < 256:
            raise TargetFailure("truncated", "AVB vbmeta header < 256 bytes", format="android-vbmeta")
        auth_sz, aux_sz = struct.unpack_from(">QQ", data, 12)
        alg_type, rollback_idx, flags = struct.unpack_from(">IQI", data, 28)
        pubkey_off, pubkey_sz = struct.unpack_from(">QQ", data, 80)
        rel_str = data[128:176].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        abs_pk = 256 + auth_sz + pubkey_off
        pk_sha = hashlib.sha256(data[abs_pk : abs_pk + pubkey_sz]).hexdigest() if pubkey_sz and abs_pk + pubkey_sz <= len(data) else None
        meta = {
            "algorithm": _AVB_ALGS.get(alg_type, f"alg_{alg_type}"),
            "rollback_index": rollback_idx,
            "flags": f"0x{flags:08x}",
            "release_string": rel_str,
            "public_key_sha256": pk_sha,
            "auth_block_size": auth_sz,
            "aux_block_size": aux_sz,
        }
        return "android-vbmeta", f"AVB vbmeta ({meta['algorithm']})", [make_facet("android_vbmeta", meta)], [make_signature("format", "android_vbmeta", meta)]

    # 3. Android Sparse Image (0xed26ff3a)
    if struct.unpack_from("<I", data, 0)[0] == 0xED26FF3A:
        if len(data) < 28:
            raise TargetFailure("truncated", "Android sparse header < 28 bytes", format="android-sparse")
        magic, maj, minv, file_hdr_sz, chunk_hdr_sz, blk_sz, total_blks, total_chunks, img_crc = struct.unpack_from("<IHHHHIIII", data, 0)
        counts: dict[str, int] = {}
        pos = file_hdr_sz
        for _ in range(min(total_chunks, max_records)):
            if pos + chunk_hdr_sz > len(data):
                break
            ctype, _resv, chunk_sz_blks, total_sz = struct.unpack_from("<HHII", data, pos)
            cname = _SPARSE_TYPES.get(ctype, f"0x{ctype:04x}")
            counts[cname] = counts.get(cname, 0) + 1
            pos += max(chunk_hdr_sz, total_sz)
        meta = {
            "version": f"{maj}.{minv}",
            "block_size": blk_sz,
            "total_blocks": total_blks,
            "declared_chunks": total_chunks,
            "image_checksum": f"0x{img_crc:08x}",
            "chunk_counts": counts,
        }
        return "android-sparse", f"Android Sparse ({total_chunks} chunks, {blk_sz}B blocks)", [make_facet("android_sparse", meta)], [make_signature("format", "android_sparse", meta)]

    # 4. Android / ChromeOS OTA Payload ("CrAU")
    if data[:4] == b"CrAU":
        if len(data) < 24:
            raise TargetFailure("truncated", "OTA CrAU header < 24 bytes", format="ota-crau")
        fmt_ver, manifest_sz = struct.unpack_from(">QQ", data, 4)
        meta_sig_sz = struct.unpack_from(">I", data, 20)[0] if fmt_ver >= 2 else None
        meta = {"format_version": fmt_ver, "manifest_size": manifest_sz, "metadata_signature_size": meta_sig_sz}
        return "android-ota-payload", f"OTA CrAU Payload v{fmt_ver}", [make_facet("ota_payload", meta)], [make_signature("format", "ota_crau", meta)]

    # 5. Legacy U-Boot uImage (0x27051956)
    if struct.unpack_from(">I", data, 0)[0] == 0x27051956:
        if len(data) < 64:
            raise TargetFailure("truncated", "uImage header shorter than 64 bytes", format="uimage")
        _mag, hcrc, tm, sz, load, ep, dcrc, os_id, arch_id, itype, comp = struct.unpack_from(">7IBBBB", data, 0)
        name = data[32:64].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        hdr_copy = bytearray(data[:64])
        hdr_copy[4:8] = b"\x00\x00\x00\x00"
        hcrc_valid = (zlib.crc32(hdr_copy) & 0xFFFFFFFF) == hcrc
        dcrc_valid = (zlib.crc32(data[64 : 64 + sz]) & 0xFFFFFFFF) == dcrc if 64 + sz <= len(data) else None
        meta = {
            "name": name,
            "os": _UIMAGE_OS.get(os_id, str(os_id)),
            "arch": _UIMAGE_ARCH.get(arch_id, str(arch_id)),
            "type": _UIMAGE_TYPE.get(itype, str(itype)),
            "compression": _UIMAGE_COMP.get(comp, str(comp)),
            "size": sz,
            "load_addr": f"0x{load:08x}",
            "entry_point": f"0x{ep:08x}",
            "header_crc_valid": hcrc_valid,
            "data_crc_valid": dcrc_valid,
        }
        return "uboot-uimage", f"U-Boot uImage ({name or meta['type']})", [make_facet("uimage", meta)], [make_signature("format", "uboot_uimage", meta)]

    # 6. U-Boot FIT (0xd00dfeed FDT containing /images)
    if struct.unpack_from(">I", data, 0)[0] == FDT_MAGIC:
        return inspect_fit_bytes(data, max_records=max_records)

    # 7. ESP32 App Image (magic 0xE9)
    if data[0] == 0xE9 and len(data) >= 24:
        seg_cnt = data[1]
        entry = struct.unpack_from("<I", data, 4)[0]
        chip_id = struct.unpack_from("<H", data, 12)[0]
        pos = 24
        segs = []
        for i in range(seg_cnt):
            if pos + 8 > len(data):
                break
            laddr, dlen = struct.unpack_from("<II", data, pos)
            segs.append({"index": i, "load_addr": f"0x{laddr:08x}", "data_len": dlen})
            pos += 8 + dlen
        meta = {"chip_id": chip_id, "segment_count": seg_cnt, "entry_point": f"0x{entry:08x}", "segments": segs}
        return "esp32-image", f"ESP32 Image ({seg_cnt} segments)", [make_facet("esp32_image", meta, item_count=len(segs))], [make_signature("format", "esp32_image", {"segments": seg_cnt})]

    # 8. uClinux bFLT ("bFLT")
    if data[:4] == b"bFLT" and len(data) >= 64:
        ver, entry, data_start, data_end, bss_end, stack_sz, reloc_start, reloc_count, flags = struct.unpack_from(">9I", data, 4)
        meta = {
            "version": ver,
            "entry": f"0x{entry:08x}",
            "data_start": data_start,
            "data_end": data_end,
            "bss_end": bss_end,
            "stack_size": stack_sz,
            "reloc_start": reloc_start,
            "reloc_count": reloc_count,
            "flags": f"0x{flags:08x}",
        }
        return "uclinux-bflt", f"uClinux bFLT v{ver}", [make_facet("bflt_header", meta)], [make_signature("format", "uclinux_bflt", meta)]

    # 9. Qualcomm MBN (40-byte image_header v3/v5 signature: image_id < 32, image_src=0, image_size > 0 & fits file)
    if len(data) >= 40:
        img_id, hdr_ver, img_src, img_dest, img_sz, code_sz, sig_ptr, sig_sz, cert_ptr, cert_sz = struct.unpack_from("<10I", data, 0)
        if hdr_ver in (3, 5, 6) and img_id < 64 and img_sz == code_sz + sig_sz + cert_sz and 40 + img_sz <= len(data) and img_sz > 0:
            meta = {
                "header_version": hdr_ver,
                "image_id": img_id,
                "dest_addr": f"0x{img_dest:08x}",
                "code_size": code_sz,
                "sig_size": sig_sz,
                "cert_chain_size": cert_sz,
            }
            return "qualcomm-mbn", f"Qualcomm MBN v{hdr_ver} (image_id={img_id})", [make_facet("qualcomm_mbn", meta)], [make_signature("format", "qualcomm_mbn", meta)]

    raise TargetFailure("unrecognized", "Unrecognized Android boot/vbmeta/sparse/OTA, uImage/FIT, MCUboot, ESP32, bFLT, or MBN header", format="firmware-boot")
