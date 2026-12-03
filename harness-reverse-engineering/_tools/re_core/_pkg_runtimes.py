"""Passive PyInstaller CArchive, Windows .lnk Shell Link, and APK v2/v3/Flutter adapters (private; stdlib only)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import struct
from typing import Any
import uuid

from . import _pkg_archives as pa
from .envelope import CoverageDeclaration, make_facet
from .io_guard import BudgetExceededError, Budgets, TargetFailure, bounded_read_bytes, require_bytes, unpack_at

PYI_COOKIE = b"MEI\x0c\x0b\x0a\x0b\x0e"
LNK_CLSID = bytes.fromhex("0114020000000000c000000000000046")  # mixed-endian UUID {00021401-0000-0000-C000-000000000046}
APK_SIG_MAGIC = b"APK Sig Block 42"
APK_SCHEME_NAMES = {
    0x7109871A: "v2",
    0xF05368C0: "v3",
    0x1B93AD61: "v3.1",
}

_FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)


def _filetime_iso(ft: int) -> str | None:
    if ft <= 0:
        return None
    try:
        return (_FILETIME_EPOCH + timedelta(microseconds=ft // 10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OverflowError:
        return None


# ------------------------------------------------------------------ PyInstaller CArchive


def inspect_pyinstaller(path: Path, budgets: Budgets, *, strict_budgets: bool = False) -> dict[str, Any]:
    raw = bounded_read_bytes(path, budgets.max_bytes, operation="pyinstaller")
    tail_start = max(0, len(raw) - 8192)
    cookie_pos = raw.rfind(PYI_COOKIE, tail_start)
    if cookie_pos < 0:
        cookie_pos = raw.rfind(PYI_COOKIE)
    if cookie_pos < 0:
        raise TargetFailure("unrecognized", "PyInstaller MEI cookie not found", format="pyinstaller", path=path)

    remaining = len(raw) - cookie_pos
    pyvers: int | None = None
    pylib_name: str | None = None
    if remaining >= 88:
        # v2.1+ cookie (88 bytes): 8B magic, 4B pkg_len, 4B toc_offset, 4B toc_len, 4B pyvers, 64B pylibname
        _magic, pkg_len, toc_off, toc_len, pyvers = unpack_at(">8sIIII", raw, cookie_pos, format="pyinstaller", field="cookie_v21")
        pylib_name = raw[cookie_pos + 24 : cookie_pos + 88].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        cookie_ver = "2.1+"
        cookie_end = cookie_pos + 88
    elif remaining >= 24:
        _magic, pkg_len, toc_off, toc_len, pyvers = unpack_at(">8sIIII", raw, cookie_pos, format="pyinstaller", field="cookie_v20")
        cookie_ver = "2.0"
        cookie_end = cookie_pos + 24
    else:
        raise TargetFailure("truncated", "PyInstaller cookie truncated", format="pyinstaller", offset=cookie_pos, available_bytes=remaining, required_bytes=24)

    pkg_start = cookie_end - pkg_len
    if pkg_start < 0 or toc_off < 0 or toc_len < 0 or pkg_start + toc_off + toc_len > cookie_pos:
        raise TargetFailure("malformed", "PyInstaller TOC bounds invalid relative to archive", format="pyinstaller", field="toc", offset=cookie_pos)

    toc_abs = pkg_start + toc_off
    toc_end = toc_abs + toc_len
    cursor = toc_abs
    entries: list[dict[str, Any]] = []
    truncated = False
    omitted = 0

    while cursor < toc_end:
        if cursor + 18 > toc_end:
            raise TargetFailure("truncated", "PyInstaller TOC entry truncated", format="pyinstaller", offset=cursor, available_bytes=toc_end - cursor, required_bytes=18)
        entry_len, pos, dlen, ulen, cflag, typcd_b = unpack_at(">IIIIBB", raw, cursor, format="pyinstaller", field="toc_entry")
        if entry_len < 18 or cursor + entry_len > toc_end:
            raise TargetFailure("malformed", "invalid PyInstaller TOC entry_len", format="pyinstaller", offset=cursor)
        name = raw[cursor + 18 : cursor + entry_len].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        if len(entries) >= budgets.max_members:
            if strict_budgets:
                raise BudgetExceededError("max_members", budgets.max_members, len(entries) + 1, operation="pyinstaller")
            truncated = True
            omitted += 1
        else:
            entries.append({
                "name": name,
                "pos": pos,
                "compressed_size": dlen,
                "uncompressed_size": ulen,
                "compressed": bool(cflag),
                "typecode": chr(typcd_b) if 32 <= typcd_b < 127 else f"0x{typcd_b:02x}",
                "unsafe_path": pa.is_unsafe_archive_path(name),
            })
        cursor += entry_len

    entry_scripts = [e["name"] for e in entries if e["typecode"] == "s"]
    cov = CoverageDeclaration.partial(omitted, scope="container-entries", truncated=True) if truncated else None
    data = {
        "cookie_version": cookie_ver,
        "python_version": pyvers,
        "pylib_name": pylib_name,
        "package_length": pkg_len,
        "entry_scripts": entry_scripts,
        "member_count": len(entries),
        "members": entries,
    }
    return {"kind": "pyinstaller", "summary": "PyInstaller CArchive", "facets": {"pyinstaller_carchive": make_facet("pyinstaller_carchive", data, coverage=cov)}}


# ------------------------------------------------------------------ Windows .lnk (MS-SHLLINK)


def _read_counted_string(raw: bytes, pos: int, is_unicode: bool) -> tuple[str, int]:
    (count,) = unpack_at("<H", raw, pos, format="lnk", field="StringData.CountCharacters")
    pos += 2
    byte_len = count * (2 if is_unicode else 1)
    chunk = bytes(require_bytes(raw, pos, byte_len, format="lnk", field="StringData.String"))
    text = chunk.decode("utf-16-le" if is_unicode else "cp1252", errors="replace")
    return text, pos + byte_len


def inspect_lnk(path: Path, budgets: Budgets) -> dict[str, Any]:
    raw = bounded_read_bytes(path, budgets.max_bytes, operation="lnk")
    require_bytes(raw, 0, 76, format="lnk", field="ShellLinkHeader")
    (hdr_sz,) = unpack_at("<I", raw, 0, format="lnk", field="HeaderSize")
    if hdr_sz != 0x4C or raw[4:20] != LNK_CLSID:
        raise TargetFailure("unrecognized", "missing MS-SHLLINK header size 0x4C or CLSID", format="lnk", path=path)

    link_flags, file_attrs, ctime, atime, wtime, file_size, _icon_idx, show_cmd, _hotkey, _res1, _res2, _res3 = unpack_at(
        "<IIQQQIIHHHIQ", raw, 20, format="lnk", field="ShellLinkHeader"
    )
    pos = 76
    if link_flags & 0x01:  # HasLinkTargetIDList
        (idlist_sz,) = unpack_at("<H", raw, pos, format="lnk", field="LinkTargetIDList.IDListSize")
        pos += 2
        require_bytes(raw, pos, idlist_sz, format="lnk", field="LinkTargetIDList")
        pos += idlist_sz

    local_base_path: str | None = None
    common_suffix: str | None = None
    if link_flags & 0x02:  # HasLinkInfo
        (li_sz,) = unpack_at("<I", raw, pos, format="lnk", field="LinkInfoSize")
        if li_sz < 28:
            raise TargetFailure("malformed", "LinkInfoSize < 28", format="lnk", offset=pos)
        require_bytes(raw, pos, li_sz, format="lnk", field="LinkInfo")
        li_hdr_sz, li_flags, _vol_off, local_off, _cnrl_off, suffix_off = unpack_at("<IIIIII", raw, pos + 4, format="lnk", field="LinkInfoHeader")
        if (li_flags & 0x01) and local_off and pos + local_off < pos + li_sz:
            end_l = raw.find(b"\x00", pos + local_off, pos + li_sz)
            local_base_path = raw[pos + local_off : (end_l if end_l >= 0 else pos + li_sz)].decode("utf-8", errors="replace")
        if suffix_off and pos + suffix_off < pos + li_sz:
            end_s = raw.find(b"\x00", pos + suffix_off, pos + li_sz)
            common_suffix = raw[pos + suffix_off : (end_s if end_s >= 0 else pos + li_sz)].decode("utf-8", errors="replace")
        pos += li_sz

    is_unicode = bool(link_flags & 0x80)
    strings: dict[str, str] = {}
    for flag_bit, key in (
        (0x04, "name"),
        (0x08, "relative_path"),
        (0x10, "working_dir"),
        (0x20, "arguments"),
        (0x40, "icon_location"),
    ):
        if link_flags & flag_bit:
            strings[key], pos = _read_counted_string(raw, pos, is_unicode)

    tracker: dict[str, Any] | None = None
    while pos + 4 <= len(raw):
        (blk_sz,) = unpack_at("<I", raw, pos, format="lnk", field="ExtraData.BlockSize")
        if blk_sz < 4:
            break
        require_bytes(raw, pos, blk_sz, format="lnk", field="ExtraDataBlock")
        (blk_sig,) = unpack_at("<I", raw, pos + 4, format="lnk", field="ExtraData.BlockSignature")
        if blk_sig == 0xA0000003 and blk_sz >= 96:  # TrackerDataBlock
            machine_id = raw[pos + 16 : pos + 32].split(b"\x00", 1)[0].decode("ascii", errors="replace")
            droid_vol = str(uuid.UUID(bytes_le=raw[pos + 32 : pos + 48]))
            droid_file = str(uuid.UUID(bytes_le=raw[pos + 48 : pos + 64]))
            birth_vol = str(uuid.UUID(bytes_le=raw[pos + 64 : pos + 80]))
            birth_file = str(uuid.UUID(bytes_le=raw[pos + 80 : pos + 96]))
            tracker = {
                "machine_id": machine_id,
                "droid_volume_id": droid_vol,
                "droid_file_id": droid_file,
                "birth_volume_id": birth_vol,
                "birth_file_id": birth_file,
            }
        pos += blk_sz

    data = {
        "link_flags": f"0x{link_flags:08x}",
        "file_attributes": f"0x{file_attrs:08x}",
        "target_size": file_size,
        "creation_time": _filetime_iso(ctime),
        "access_time": _filetime_iso(atime),
        "write_time": _filetime_iso(wtime),
        "local_base_path": local_base_path,
        "common_path_suffix": common_suffix,
        **strings,
        "tracker": tracker,
    }
    return {"kind": "lnk", "summary": "Windows Shell Link (.lnk)", "facets": {"windows_shortcut": make_facet("windows_shortcut", data)}}


# ------------------------------------------------------------------ APK v2/v3 signing & Flutter


def _parse_apk_sig_block(raw: bytes) -> dict[str, Any]:
    eocd = raw.rfind(b"PK\x05\x06", max(0, len(raw) - 65558))
    if eocd < 0 or eocd + 22 > len(raw):
        return {"present": False, "schemes": [], "block_ids": []}
    (cd_offset,) = struct.unpack_from("<I", raw, eocd + 16)
    if cd_offset < 32 or cd_offset > eocd:
        return {"present": False, "schemes": [], "block_ids": []}
    if raw[cd_offset - 16 : cd_offset] != APK_SIG_MAGIC:
        return {"present": False, "schemes": [], "block_ids": []}
    (size_footer,) = struct.unpack_from("<Q", raw, cd_offset - 24)
    block_start = cd_offset - 8 - size_footer
    if block_start < 0:
        raise TargetFailure("malformed", "APK Signing Block size underflows file", format="apk", offset=cd_offset)
    (size_header,) = unpack_at("<Q", raw, block_start, format="apk", field="APKSigningBlock.size_of_block")
    if size_header != size_footer:
        raise TargetFailure("malformed", "APK Signing Block header and footer sizes disagree", format="apk", offset=block_start)

    pos = block_start + 8
    pairs_end = cd_offset - 24
    block_ids: list[str] = []
    schemes: list[str] = []
    while pos + 12 <= pairs_end:
        (pair_len,) = unpack_at("<Q", raw, pos, format="apk", field="APKSigningPair.len")
        pos += 8
        if pair_len < 4 or pos + pair_len > pairs_end:
            raise TargetFailure("malformed", "APK Signing Block pair length invalid", format="apk", offset=pos)
        (pair_id,) = unpack_at("<I", raw, pos, format="apk", field="APKSigningPair.id")
        block_ids.append(f"0x{pair_id:08x}")
        if pair_id in APK_SCHEME_NAMES:
            schemes.append(APK_SCHEME_NAMES[pair_id])
        pos += pair_len
    return {"present": True, "schemes": sorted(set(schemes)), "block_ids": block_ids}


def inspect_apk(path: Path, budgets: Budgets, *, strict_budgets: bool = False) -> dict[str, Any]:
    raw = bounded_read_bytes(path, budgets.max_bytes, operation="apk")
    sig_block = _parse_apk_sig_block(raw)
    zf, members, unsafe_paths, cov = pa.open_zip_inventory(path, budgets, fmt="apk", strict_budgets=strict_budgets)

    v1_certs: list[str] = []
    flutter_libs: dict[str, dict[str, str]] = {}
    has_flutter_assets = False

    with zf:
        for m in members:
            name = m["name"]
            if m["unsafe_path"]:
                continue
            low = name.lower()
            if low.startswith("meta-inf/") and low.endswith((".rsa", ".dsa", ".ec")):
                v1_certs.append(name)
            elif low.startswith("assets/flutter_assets"):
                has_flutter_assets = True
            elif low.startswith("lib/") and low.endswith(("/libflutter.so", "/libapp.so")):
                parts = name.split("/")
                if len(parts) >= 3:
                    abi, lib_name = parts[1], parts[-1]
                    info = zf.getinfo(name)
                    if info.file_size > budgets.max_member_bytes:
                        if strict_budgets:
                            raise BudgetExceededError("max_member_bytes", budgets.max_member_bytes, info.file_size, operation="apk-flutter")
                        flutter_libs.setdefault(abi, {})[lib_name] = "skipped:exceeds_max_member_bytes"
                    else:
                        h = hashlib.sha256()
                        with zf.open(info, "r") as handle:
                            while chunk := handle.read(65536):
                                h.update(chunk)
                        flutter_libs.setdefault(abi, {})[lib_name] = h.hexdigest()

    schemes = list(sig_block["schemes"])
    if v1_certs and "v1" not in schemes:
        schemes.insert(0, "v1")
    is_flutter = bool(flutter_libs) or has_flutter_assets

    sig_facet = make_facet(
        "apk_signatures",
        {"schemes": schemes, "v1_cert_files": v1_certs, "signing_block": sig_block, "verified": None, "limitations": ["signatures are parsed structurally, never cryptographically verified"]},
        coverage=cov,
    )
    flutter_facet = make_facet(
        "flutter_app",
        {"is_flutter": is_flutter, "has_flutter_assets": has_flutter_assets, "abi_digests": flutter_libs},
        coverage=cov,
        item_count=len(flutter_libs) if is_flutter else 0,
    )
    return {
        "kind": "apk",
        "summary": "Android APK Package",
        "facets": {"apk_signatures": sig_facet, "flutter_app": flutter_facet},
        "unsafe_paths": unsafe_paths,
    }


# ------------------------------------------------------------------ HarmonyOS (.hap / .hsp / .app)


def _read_bounded_json_member(zf: Any, name: str, max_bytes: int, *, strict_budgets: bool) -> dict[str, Any] | None:
    """Safely read and decode a JSON ZIP member without exceeding ``max_bytes``."""
    info = zf.getinfo(name)
    if info.flag_bits & 0x1:
        return None
    if info.file_size > max_bytes:
        if strict_budgets:
            raise BudgetExceededError("max_member_bytes", max_bytes, info.file_size, operation="harmony")
        return None
    with zf.open(info, "r") as handle:
        raw = handle.read(max_bytes + 1)
    if len(raw) > max_bytes:
        if strict_budgets:
            raise BudgetExceededError("max_member_bytes", max_bytes, len(raw), operation="harmony")
        return None
    try:
        parsed = json.loads(raw.decode("utf-8", errors="replace"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def inspect_harmony_package(path: Path, budgets: Budgets, *, strict_budgets: bool = False) -> dict[str, Any]:
    """Inspect HarmonyOS Stage (.hap/.hsp with module.json), FA (config.json), or App Pack (.app with pack.info)."""
    zf, members, unsafe_paths, inv_cov = pa.open_zip_inventory(path, budgets, fmt="harmony", strict_budgets=strict_budgets)

    ark_bytecode: list[dict[str, Any]] = []
    native_libs: dict[str, list[dict[str, Any]]] = {}
    nested_packages: list[dict[str, Any]] = []
    encrypted_entries: list[str] = []
    module_json: dict[str, Any] | None = None
    config_json: dict[str, Any] | None = None
    pack_info: dict[str, Any] | None = None
    member_map: dict[str, str] = {}

    with zf:
        for m in members:
            name = m["name"]
            if m["unsafe_path"] or m["is_dir"]:
                continue
            info = zf.getinfo(name)
            if info.flag_bits & 0x1:
                encrypted_entries.append(name)

            low = name.lower()
            member_map.setdefault(low, name)

            if low.endswith(".abc"):
                ark_bytecode.append({"path": name, "file_size": m["file_size"], "encrypted": bool(info.flag_bits & 0x1)})
            elif low.endswith((".hap", ".hsp", ".har")):
                nested_packages.append({"path": name, "kind": low.rsplit(".", 1)[-1], "file_size": m["file_size"]})
            elif (low.startswith("libs/") or low.startswith("lib/")) and low.endswith(".so"):
                parts = name.split("/")
                abi = parts[1] if len(parts) >= 3 else "unknown"
                native_libs.setdefault(abi, []).append({"name": parts[-1], "path": name, "file_size": m["file_size"]})

        if "module.json" in member_map:
            module_json = _read_bounded_json_member(zf, member_map["module.json"], budgets.max_member_bytes, strict_budgets=strict_budgets)
        if "config.json" in member_map:
            config_json = _read_bounded_json_member(zf, member_map["config.json"], budgets.max_member_bytes, strict_budgets=strict_budgets)
        if "pack.info" in member_map:
            pack_info = _read_bounded_json_member(zf, member_map["pack.info"], budgets.max_member_bytes, strict_budgets=strict_budgets)

    suffix = path.suffix.lower()
    if suffix == ".app" or pack_info is not None or nested_packages:
        harmony_model = "app_pack"
        kind = "harmony_app"
        summary = "HarmonyOS App Pack (.app)"
    elif module_json is not None or "module.json" in member_map:
        harmony_model = "stage"
        mod_type = str((module_json or {}).get("module", {}).get("type", "")).lower()
        is_shared = suffix == ".hsp" or mod_type == "shared"
        kind = "harmony_hsp" if is_shared else "harmony_hap"
        summary = "HarmonyOS Stage Shared Package (.hsp)" if is_shared else "HarmonyOS Stage Ability Package (.hap)"
    elif config_json is not None or "config.json" in member_map:
        harmony_model = "fa"
        kind = "harmony_hsp" if suffix == ".hsp" else "harmony_hap"
        summary = "HarmonyOS Feature Ability Package (.hap)"
    else:
        harmony_model = "unknown"
        kind = "harmony_hsp" if suffix == ".hsp" else "harmony_hap"
        summary = "HarmonyOS ZIP Package"

    bundle_name: str | None = None
    version_name: str | None = None
    version_code: Any = None
    module_name: str | None = None
    module_type: str | None = None
    abilities: list[str] = []
    permissions: list[str] = []
    device_types: list[str] = []

    if isinstance(module_json, dict):
        app_doc = module_json.get("app") if isinstance(module_json.get("app"), dict) else {}
        mod_doc = module_json.get("module") if isinstance(module_json.get("module"), dict) else {}
        bundle_name = app_doc.get("bundleName")
        version_name = app_doc.get("versionName")
        version_code = app_doc.get("versionCode")
        module_name = mod_doc.get("name")
        module_type = mod_doc.get("type")
        device_types = [str(x) for x in (mod_doc.get("deviceTypes") or [])]
        abilities = [str(a["name"]) for a in (mod_doc.get("abilities") or []) if isinstance(a, dict) and a.get("name")]
        permissions = [str(p["name"]) for p in (mod_doc.get("requestPermissions") or []) if isinstance(p, dict) and p.get("name")]
    elif isinstance(config_json, dict):
        app_doc = config_json.get("app") if isinstance(config_json.get("app"), dict) else {}
        mod_doc = config_json.get("module") if isinstance(config_json.get("module"), dict) else {}
        ver_doc = app_doc.get("version") if isinstance(app_doc.get("version"), dict) else {}
        bundle_name = app_doc.get("bundleName")
        version_name = ver_doc.get("name")
        version_code = ver_doc.get("code")
        module_name = mod_doc.get("name") or mod_doc.get("package")
        module_type = (mod_doc.get("distro") or {}).get("moduleType") if isinstance(mod_doc.get("distro"), dict) else None
        device_types = [str(x) for x in (mod_doc.get("deviceType") or [])]
        abilities = [str(a["name"]) for a in (mod_doc.get("abilities") or []) if isinstance(a, dict) and a.get("name")]
        permissions = [str(p["name"]) for p in (mod_doc.get("reqPermissions") or []) if isinstance(p, dict) and p.get("name")]
    elif isinstance(pack_info, dict):
        summary_doc = pack_info.get("summary") if isinstance(pack_info.get("summary"), dict) else {}
        app_doc = summary_doc.get("app") if isinstance(summary_doc.get("app"), dict) else {}
        bundle_name = app_doc.get("bundleName")
        ver_doc = app_doc.get("version") if isinstance(app_doc.get("version"), dict) else {}
        version_name = ver_doc.get("name")
        version_code = ver_doc.get("code")

    napi_hypotheses: list[dict[str, Any]] = []
    if native_libs and (ark_bytecode or harmony_model in ("stage", "fa")):
        for abi, libs in sorted(native_libs.items()):
            for lib in libs:
                napi_hypotheses.append({
                    "hypothesis": "napi_native_bridge",
                    "abi": abi,
                    "library": lib["name"],
                    "path": lib["path"],
                    "evidence": "Native .so shipped alongside ArkTS/Stage runtime without symbol disassembly",
                    "inferred": True,
                })

    omitted = (inv_cov.omitted_count if inv_cov else 0) + len(encrypted_entries)
    if encrypted_entries or inv_cov is not None:
        cov = CoverageDeclaration.partial(
            omitted_count=omitted,
            scope="container-entries",
            truncated=bool(inv_cov and inv_cov.truncated),
        )
    else:
        cov = CoverageDeclaration.complete(scope="container-entries")

    pkg_facet = make_facet(
        "harmony_package",
        {
            "harmony_model": harmony_model,
            "bundle_name": bundle_name,
            "version_name": version_name,
            "version_code": version_code,
            "module_name": module_name,
            "module_type": module_type,
            "device_types": device_types,
            "abilities": abilities,
            "permissions": permissions,
            "ark_bytecode": ark_bytecode,
            "nested_packages": nested_packages,
            "encrypted_entries": encrypted_entries,
            "unsafe_paths": unsafe_paths,
        },
        coverage=cov,
        item_count=len(members),
    )
    native_facet = make_facet(
        "harmony_native",
        {
            "abis": sorted(native_libs.keys()),
            "native_libs": native_libs,
            "napi_bridge_hypotheses": napi_hypotheses,
        },
        coverage=cov,
        item_count=sum(len(v) for v in native_libs.values()),
    )
    return {
        "kind": kind,
        "summary": summary,
        "facets": {"harmony_package": pkg_facet, "harmony_native": native_facet},
        "unsafe_paths": unsafe_paths,
    }
