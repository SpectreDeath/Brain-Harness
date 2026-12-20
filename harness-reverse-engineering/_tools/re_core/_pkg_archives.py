"""Passive archive, OCI, VSIX, NuGet, Debian .deb, and Unix ar adapters (private; stdlib only)."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import re
import struct
import tarfile
from typing import Any
import xml.etree.ElementTree as ET
from xml.parsers import expat
import zipfile
import zlib

from .envelope import CoverageDeclaration, FacetAvailability, make_facet, sha256_hex
from .io_guard import BudgetExceededError, Budgets, TargetFailure, bounded_read_bytes, sha256_file

_DOCTYPE_ENTITY_RX = re.compile(rb"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_DOCTYPE_ENTITY_STR_RX = re.compile(r"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_NATIVE_OR_WASM_EXTS = (".node", ".wasm", ".dll", ".so", ".dylib", ".exe")
_DEB_SCRIPTS = frozenset({"preinst", "postinst", "prerm", "postrm", "config"})


def is_unsafe_archive_path(member_name: str) -> bool:
    """Detect Zip-Slip / path-traversal archive member names without touching disk."""
    if not member_name or member_name.startswith(("/", "\\")):
        return True
    if len(member_name) >= 2 and member_name[1] == ":" and member_name[0].isalpha():
        return True
    norm = member_name.replace("\\", "/")
    return any(seg == ".." for seg in norm.split("/"))


def _has_forbidden_xml_decl(raw: bytes) -> bool:
    if _DOCTYPE_ENTITY_RX.search(raw):
        return True
    for enc in ("utf-8", "utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le", "utf-32-be", "latin-1"):
        try:
            decoded = raw.decode(enc, errors="ignore")
        except LookupError:
            continue
        if _DOCTYPE_ENTITY_STR_RX.search(decoded) or _DOCTYPE_ENTITY_STR_RX.search(decoded.replace("\x00", "")):
            return True
    return False


def safe_parse_xml(raw: bytes, *, format: str = "xml", field: str = "xml") -> ET.Element:  # noqa: A002
    """Parse XML strictly after rejecting DOCTYPE/ENTITY declarations across encodings (XXE/billion-laughs defense)."""
    if _has_forbidden_xml_decl(raw):
        raise TargetFailure("malformed", "XML contains forbidden DOCTYPE or ENTITY declaration", format=format, field=field)

    def _forbid(*_args: Any, **_kwargs: Any) -> None:
        raise TargetFailure("malformed", "XML contains forbidden DOCTYPE or ENTITY declaration", format=format, field=field)

    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = _forbid
    parser.EntityDeclHandler = _forbid
    parser.UnparsedEntityDeclHandler = _forbid
    parser.NotationDeclHandler = _forbid
    try:
        parser.Parse(raw, True)
        return ET.fromstring(raw)
    except TargetFailure:
        raise
    except (expat.ExpatError, ET.ParseError) as exc:
        raise TargetFailure("malformed", f"invalid XML in {field}: {exc}", format=format, field=field) from exc


def _read_zip_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, max_bytes: int, *, fmt: str) -> bytes:
    if info.file_size > max_bytes:
        raise BudgetExceededError("max_member_bytes", max_bytes, info.file_size, operation=fmt)
    with zf.open(info, "r") as handle:
        data = handle.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise BudgetExceededError("max_member_bytes", max_bytes, len(data), operation=fmt)
    return data


def _trailing_bytes_after_zip_eocd(path: Path) -> tuple[int, str | None]:
    """Detect non-zero bytes appended after a ZIP End-Of-Central-Directory record."""
    try:
        size = path.stat().st_size
        if size < 22:
            return 0, None
        window = min(size, 66_000)
        with open(path, "rb") as handle:
            handle.seek(size - window)
            tail = handle.read(window)
        idx = tail.rfind(b"PK\x05\x06")
        if idx < 0 or idx + 22 > len(tail):
            return 0, None
        comment_len = struct.unpack_from("<H", tail, idx + 20)[0]
        eocd_end = (size - window) + idx + 22 + comment_len
        trailing = max(0, size - eocd_end)
        if trailing > 0:
            with open(path, "rb") as handle:
                handle.seek(eocd_end)
                extra = handle.read(min(trailing, 1024 * 1024))
            if any(extra):
                return trailing, sha256_hex(extra)
    except OSError:
        return 0, None
    return 0, None


def open_zip_inventory(
    path: Path,
    budgets: Budgets,
    *,
    fmt: str,
    strict_budgets: bool = False,
) -> tuple[zipfile.ZipFile, list[dict[str, Any]], list[str], CoverageDeclaration | None]:
    """Open a ZIP passively, catalog members under caps, flag Zip-Slip entries & non-zero trailing bytes."""
    try:
        zf = zipfile.ZipFile(path, "r")
    except zipfile.BadZipFile as exc:
        raise TargetFailure("malformed", f"corrupt ZIP container: {exc}", format=fmt, path=path) from exc

    infos = zf.infolist()
    if len(infos) > budgets.max_members and strict_budgets:
        zf.close()
        raise BudgetExceededError("max_members", budgets.max_members, len(infos), operation=fmt)

    truncated = len(infos) > budgets.max_members
    omitted = max(len(infos) - budgets.max_members, 0)
    members: list[dict[str, Any]] = []
    unsafe_paths: list[str] = []

    for info in infos[: budgets.max_members]:
        unsafe = is_unsafe_archive_path(info.filename)
        if unsafe:
            unsafe_paths.append(info.filename.replace("\\", "/"))
        members.append({
            "name": info.filename,
            "file_size": info.file_size,
            "compress_size": info.compress_size,
            "is_dir": info.is_dir(),
            "unsafe_path": unsafe,
        })

    trailing_count, _ = _trailing_bytes_after_zip_eocd(path)
    if truncated or trailing_count > 0:
        cov: CoverageDeclaration | None = CoverageDeclaration.partial(omitted, scope="container-entries", truncated=truncated)
    else:
        cov = None
    return zf, members, unsafe_paths, cov


# ------------------------------------------------------------------ OCI image layout


def inspect_oci_layout(root: Path, budgets: Budgets, *, strict_budgets: bool = False) -> dict[str, Any]:
    layout_file = root / "oci-layout"
    index_file = root / "index.json"
    if not layout_file.is_file() or not index_file.is_file():
        raise TargetFailure("unrecognized", "missing oci-layout or index.json", format="oci-layout", path=root)

    try:
        layout_doc = json.loads(bounded_read_bytes(layout_file, budgets.max_bytes, operation="oci").decode("utf-8"))
        index_doc = json.loads(bounded_read_bytes(index_file, budgets.max_bytes, operation="oci").decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"invalid OCI JSON metadata: {exc}", format="oci-layout", path=root) from exc

    if not isinstance(layout_doc, dict) or not isinstance(index_doc, dict) or not isinstance(index_doc.get("manifests"), list):
        raise TargetFailure("malformed", "invalid oci-layout or index.json structure", format="oci-layout", path=root)

    manifests_meta: list[dict[str, Any]] = []
    integrity_errors: list[str] = []
    missing_blobs: list[str] = []
    verified_blobs = 0
    checked_refs = 0

    def verify_digest_ref(digest_ref: str, role: str) -> bytes | None:
        nonlocal verified_blobs, checked_refs
        checked_refs += 1
        if checked_refs > budgets.max_members:
            if strict_budgets:
                raise BudgetExceededError("max_members", budgets.max_members, operation="oci-layout")
            return None
        algo, _, hex_val = digest_ref.partition(":")
        if algo != "sha256" or len(hex_val) != 64:
            integrity_errors.append(f"unsupported or malformed digest in {role}: {digest_ref}")
            return None
        blob_path = (root / "blobs" / "sha256" / hex_val).resolve()
        try:
            blob_path.relative_to(root.resolve())
        except ValueError:
            integrity_errors.append(f"escaped blob path for {digest_ref}")
            return None
        if not blob_path.is_file():
            missing_blobs.append(digest_ref)
            return None
        actual = sha256_file(blob_path, budgets.max_bytes, operation="oci-blob")
        if actual != hex_val.lower():
            integrity_errors.append(f"digest mismatch for {role} {digest_ref}: actual sha256:{actual}")
            return None
        verified_blobs += 1
        if blob_path.stat().st_size <= budgets.max_member_bytes:
            return bounded_read_bytes(blob_path, budgets.max_member_bytes, operation="oci-manifest")
        return None

    for m_desc in index_doc["manifests"]:
        if not isinstance(m_desc, dict) or not isinstance(m_desc.get("digest"), str):
            continue
        m_digest = m_desc["digest"]
        raw_manifest = verify_digest_ref(m_digest, "index.manifest")
        layers: list[dict[str, Any]] = []
        config_summary: dict[str, Any] | None = None
        if raw_manifest is not None:
            try:
                m_doc = json.loads(raw_manifest.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                integrity_errors.append(f"corrupt manifest JSON {m_digest}: {exc}")
                m_doc = {}
            cfg_desc = m_doc.get("config") if isinstance(m_doc.get("config"), dict) else None
            if cfg_desc and isinstance(cfg_desc.get("digest"), str):
                raw_cfg = verify_digest_ref(cfg_desc["digest"], "manifest.config")
                if raw_cfg is not None:
                    try:
                        cfg_doc = json.loads(raw_cfg.decode("utf-8"))
                        config_summary = {
                            "architecture": cfg_doc.get("architecture"),
                            "os": cfg_doc.get("os"),
                            "entrypoint": (cfg_doc.get("config") or {}).get("Entrypoint"),
                            "cmd": (cfg_doc.get("config") or {}).get("Cmd"),
                        }
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        integrity_errors.append(f"corrupt config JSON {cfg_desc['digest']}")
            for l_desc in m_doc.get("layers") or []:
                if isinstance(l_desc, dict) and isinstance(l_desc.get("digest"), str):
                    verify_digest_ref(l_desc["digest"], "manifest.layer")
                    layers.append({"digest": l_desc["digest"], "size": l_desc.get("size"), "mediaType": l_desc.get("mediaType")})
        manifests_meta.append({"digest": m_digest, "mediaType": m_desc.get("mediaType"), "config": config_summary, "layers": layers})

    truncated = checked_refs > budgets.max_members
    cov = CoverageDeclaration.partial(max(checked_refs - budgets.max_members, 0), scope="container-entries") if truncated else None
    data = {
        "image_layout_version": layout_doc.get("imageLayoutVersion"),
        "manifest_count": len(manifests_meta),
        "manifests": manifests_meta,
        "verified_blobs": verified_blobs,
        "missing_blobs": missing_blobs,
        "integrity_errors": integrity_errors,
        "integrity_valid": not missing_blobs and not integrity_errors and not truncated,
    }
    return {"kind": "oci_layout", "summary": "OCI Image Layout", "facets": {"oci_layout": make_facet("oci_layout", data, coverage=cov)}}


# ------------------------------------------------------------------ VSIX & NuGet


def inspect_vsix(path: Path, budgets: Budgets, *, strict_budgets: bool = False) -> dict[str, Any]:
    zf, members, unsafe_paths, cov = open_zip_inventory(path, budgets, fmt="vsix", strict_budgets=strict_budgets)
    with zf:
        names = {m["name"]: zf.getinfo(m["name"]) for m in members if not m["unsafe_path"]}
        manifest_info = names.get("extension.vsixmanifest")
        pkg_info = names.get("extension/package.json")
        manifest_data: dict[str, Any] = {}
        pkg_data: dict[str, Any] = {}

        if manifest_info is not None:
            root = safe_parse_xml(_read_zip_member(zf, manifest_info, budgets.max_member_bytes, fmt="vsix"), format="vsix", field="extension.vsixmanifest")
            ident = next((el for el in root.iter() if el.tag.endswith("Identity")), None)
            if ident is not None:
                manifest_data = dict(ident.attrib)

        if pkg_info is not None:
            try:
                raw_pkg = json.loads(_read_zip_member(zf, pkg_info, budgets.max_member_bytes, fmt="vsix").decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise TargetFailure("malformed", f"invalid extension/package.json: {exc}", format="vsix", path=path) from exc
            if isinstance(raw_pkg, dict):
                pkg_data = {
                    "publisher": raw_pkg.get("publisher"),
                    "name": raw_pkg.get("name"),
                    "version": raw_pkg.get("version"),
                    "engines_vscode": (raw_pkg.get("engines") or {}).get("vscode") if isinstance(raw_pkg.get("engines"), dict) else None,
                    "activation_events": list(raw_pkg.get("activationEvents") or []),
                    "contributes_keys": sorted((raw_pkg.get("contributes") or {}).keys()) if isinstance(raw_pkg.get("contributes"), dict) else [],
                }

    native_members = [m["name"] for m in members if m["name"].lower().endswith(_NATIVE_OR_WASM_EXTS)]
    data = {
        "manifest_identity": manifest_data,
        "package_json": pkg_data,
        "native_or_wasm_members": native_members,
        "member_count": len(members),
        "unsafe_paths": unsafe_paths,
        "members": members,
    }
    return {"kind": "vsix", "summary": "VS Code Extension (.vsix)", "facets": {"vsix_package": make_facet("vsix_package", data, coverage=cov)}}


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1]


def inspect_nupkg(path: Path, budgets: Budgets, *, strict_budgets: bool = False) -> dict[str, Any]:
    zf, members, unsafe_paths, cov = open_zip_inventory(path, budgets, fmt="nupkg", strict_budgets=strict_budgets)
    nuspec_data: dict[str, Any] = {}
    with zf:
        nuspec_names = [m["name"] for m in members if not m["unsafe_path"] and m["name"].lower().endswith(".nuspec") and "/" not in m["name"]]
        if not nuspec_names:
            nuspec_names = [m["name"] for m in members if not m["unsafe_path"] and m["name"].lower().endswith(".nuspec")]
        if nuspec_names:
            root = safe_parse_xml(_read_zip_member(zf, zf.getinfo(nuspec_names[0]), budgets.max_member_bytes, fmt="nupkg"), format="nupkg", field=nuspec_names[0])
            meta = next((el for el in root.iter() if _strip_ns(el.tag) == "metadata"), None)
            if meta is not None:
                for field_name in ("id", "version", "authors", "description", "licenseUrl"):
                    el = next((c for c in meta if _strip_ns(c.tag) == field_name), None)
                    if el is not None and el.text:
                        nuspec_data[field_name] = el.text.strip()
                lic = next((c for c in meta if _strip_ns(c.tag) == "license"), None)
                if lic is not None:
                    nuspec_data["license"] = {"type": lic.attrib.get("type"), "value": (lic.text or "").strip()}
                repo = next((c for c in meta if _strip_ns(c.tag) == "repository"), None)
                if repo is not None:
                    nuspec_data["repository"] = dict(repo.attrib)
                deps_el = next((c for c in meta if _strip_ns(c.tag) == "dependencies"), None)
                dep_groups: dict[str, list[dict[str, str]]] = {}
                if deps_el is not None:
                    for child in deps_el:
                        tag = _strip_ns(child.tag)
                        if tag == "group":
                            tfm = child.attrib.get("targetFramework", "any")
                            dep_groups[tfm] = [{"id": d.attrib.get("id", ""), "version": d.attrib.get("version", "")} for d in child if _strip_ns(d.tag) == "dependency"]
                        elif tag == "dependency":
                            dep_groups.setdefault("any", []).append({"id": child.attrib.get("id", ""), "version": child.attrib.get("version", "")})
                nuspec_data["dependencies"] = dep_groups

    data = {"nuspec": nuspec_data, "member_count": len(members), "unsafe_paths": unsafe_paths, "members": members}
    return {"kind": "nupkg", "summary": "NuGet Package (.nupkg)", "facets": {"nuget_package": make_facet("nuget_package", data, coverage=cov)}}


# ------------------------------------------------------------------ Unix ar & Debian .deb


def parse_ar(data: bytes, budgets: Budgets, *, strict_budgets: bool = False) -> tuple[list[dict[str, Any]], CoverageDeclaration | None]:
    if len(data) < 8 or data[:8] != b"!<arch>\n":
        raise TargetFailure("unrecognized", "missing Unix ar magic !<arch>\\n", format="ar")

    pos = 8
    long_names: bytes | None = None
    members: list[dict[str, Any]] = []
    truncated = False
    omitted = 0

    while pos < len(data):
        if pos + 60 > len(data):
            raise TargetFailure("truncated", "ar member header truncated", format="ar", offset=pos, available_bytes=len(data) - pos, required_bytes=60)
        hdr = data[pos : pos + 60]
        if hdr[58:60] != b"`\n":
            raise TargetFailure("malformed", "invalid ar header terminator", format="ar", offset=pos + 58)
        raw_name = hdr[0:16].decode("ascii", errors="replace").rstrip(" ")
        size_txt = hdr[48:58].decode("ascii", errors="replace").strip()
        try:
            size = int(size_txt)
        except ValueError as exc:
            raise TargetFailure("malformed", f"invalid ar member size {size_txt!r}", format="ar", offset=pos + 48) from exc
        if size < 0 or pos + 60 + size > len(data):
            raise TargetFailure("truncated", "ar member payload truncated", format="ar", offset=pos + 60, available_bytes=max(len(data) - (pos + 60), 0), required_bytes=size)

        payload_start = pos + 60
        payload_end = payload_start + size
        name = raw_name
        body_start = payload_start

        if raw_name == "//":
            long_names = data[payload_start:payload_end]
        elif raw_name in ("/", "/SYM64/"):
            pass  # symbol index table
        else:
            if raw_name.startswith("#1/"):
                try:
                    nlen = int(raw_name[3:])
                except ValueError as exc:
                    raise TargetFailure("malformed", f"invalid BSD ar name length {raw_name!r}", format="ar", offset=pos) from exc
                if nlen > size:
                    raise TargetFailure("malformed", "BSD long name exceeds member size", format="ar", offset=pos)
                name = data[payload_start : payload_start + nlen].rstrip(b"\x00").decode("utf-8", errors="replace")
                body_start = payload_start + nlen
            elif raw_name.startswith("/") and raw_name[1:].isdigit() and long_names is not None:
                noff = int(raw_name[1:])
                if noff >= len(long_names):
                    raise TargetFailure("malformed", "GNU/Microsoft long name offset out of range", format="ar", offset=pos)
                # GNU uses "/\n" or "\n", while Microsoft COFF ar uses NUL-terminated long names (#15453)
                cands = [i for i in (long_names.find(b"/\n", noff), long_names.find(b"\n", noff), long_names.find(b"\x00", noff)) if i >= 0]
                end_n = min(cands) if cands else -1
                name = (long_names[noff:end_n] if end_n >= 0 else long_names[noff:]).rstrip(b"/\x00").decode("utf-8", errors="replace")
            else:
                name = raw_name.rstrip("/")

            if len(members) >= budgets.max_members:
                if strict_budgets:
                    raise BudgetExceededError("max_members", budgets.max_members, operation="ar")
                truncated = True
                omitted += 1
            else:
                body = data[body_start:payload_end]
                members.append({
                    "name": name,
                    "size": len(body),
                    "sha256": hashlib.sha256(body).hexdigest(),
                    "unsafe_path": is_unsafe_archive_path(name),
                    "_body": body if len(body) <= budgets.max_member_bytes else None,
                })

        pos = payload_end + (size & 1)

    cov = CoverageDeclaration.partial(omitted, scope="container-entries", truncated=True) if truncated else None
    return members, cov


def _gzip_trailing_bytes_info(raw: bytes, max_decomp: int) -> tuple[bytes, int, str | None]:
    """Decompress a gzip stream while isolating any non-zero trailing bytes past gzip EOF (#19024)."""
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        tar_bytes = dec.decompress(raw, max_decomp + 1)
    except zlib.error as exc:
        raise TargetFailure("malformed", f"corrupt gzip stream: {exc}", format="tar") from exc
    if len(tar_bytes) > max_decomp:
        raise BudgetExceededError("max_decompress_bytes", max_decomp, len(tar_bytes), operation="tar")
    unused = dec.unused_data
    nonzero_trailing = len(unused) if (unused and any(unused)) else 0
    trailing_sha = sha256_hex(unused) if nonzero_trailing > 0 else None
    return tar_bytes, nonzero_trailing, trailing_sha


def _open_tar_bytes(raw: bytes, member_name: str, budgets: Budgets, *, strict_budgets: bool = False) -> tuple[list[dict[str, Any]], dict[str, bytes], CoverageDeclaration | None]:
    low = member_name.lower()
    if low.endswith(".zst"):
        raise TargetFailure("unsupported", "zstd tar compression (.tar.zst) is not supported in stdlib", format="deb")
    trailing_bytes = 0
    if low.endswith((".gz", ".tgz")):
        tar_buf, trailing_bytes, _ = _gzip_trailing_bytes_info(raw, budgets.max_decompress_bytes)
        mode = "r:"
    else:
        tar_buf = raw
        mode = "r:xz" if low.endswith(".xz") else "r:"
    try:
        tf = tarfile.open(fileobj=io.BytesIO(tar_buf), mode=mode)
    except tarfile.TarError as exc:
        raise TargetFailure("malformed", f"corrupt tar member {member_name}: {exc}", format="deb") from exc

    entries: list[dict[str, Any]] = []
    files_data: dict[str, bytes] = {}
    omitted = 0
    truncated = False
    with tf:
        for ti in tf:
            if len(entries) >= budgets.max_members:
                if strict_budgets:
                    raise BudgetExceededError("max_members", budgets.max_members, operation="deb")
                truncated = True
                omitted += 1
                continue
            unsafe = is_unsafe_archive_path(ti.name)
            entries.append({"name": ti.name, "size": ti.size, "is_dir": ti.isdir(), "unsafe_path": unsafe})
            if not unsafe and ti.isfile() and ti.size <= budgets.max_member_bytes:
                f = tf.extractfile(ti)
                if f is not None:
                    files_data[ti.name.lstrip("./")] = f.read(budgets.max_member_bytes + 1)[: budgets.max_member_bytes]
    cov = CoverageDeclaration.partial(omitted, scope="container-entries", truncated=truncated) if (truncated or trailing_bytes > 0) else None
    return entries, files_data, cov


def inspect_tar_archive(path: Path, budgets: Budgets, *, strict_budgets: bool = False) -> dict[str, Any]:
    """Inspect .tar / .tar.gz / .tgz preserving members even when trailing bytes follow gzip EOF (#19024)."""
    raw = bounded_read_bytes(path, budgets.max_bytes, operation="tar")
    low = path.name.lower()
    trailing_count = 0
    trailing_sha: str | None = None
    if low.endswith((".gz", ".tgz")) or raw[:2] == b"\x1f\x8b":
        tar_raw, trailing_count, trailing_sha = _gzip_trailing_bytes_info(raw, budgets.max_decompress_bytes)
        stream_name = path.name[:-3] if low.endswith(".gz") else path.stem + ".tar"
    else:
        tar_raw = raw
        stream_name = path.name
    entries, _files, cov = _open_tar_bytes(tar_raw, stream_name, budgets, strict_budgets=strict_budgets)
    if cov is None and trailing_count > 0:
        cov = CoverageDeclaration.partial(0, scope="container-entries", truncated=False)
    data = {
        "member_count": len(entries),
        "members": entries,
        "trailing_bytes_after_eof": trailing_count,
        "trailing_bytes_sha256": trailing_sha,
    }
    return {
        "kind": "tar",
        "summary": f"TAR Archive ({len(entries)} members, trailing_bytes={trailing_count})",
        "facets": {"tar_archive": make_facet("tar_archive", data, coverage=cov)},
    }


def _parse_deb_control(text: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    last_key: str | None = None
    for line in text.splitlines():
        if not line.strip():
            continue
        if line[0] in (" ", "\t") and last_key:
            fields[last_key] += "\n" + line.strip()
        elif ":" in line:
            k, _, v = line.partition(":")
            last_key = k.strip()
            fields[last_key] = v.strip()
    return fields


def inspect_ar_or_deb(path: Path, budgets: Budgets, *, strict_budgets: bool = False) -> dict[str, Any]:
    raw = bounded_read_bytes(path, budgets.max_bytes, operation="ar-deb")
    members, cov = parse_ar(raw, budgets, strict_budgets=strict_budgets)
    names = [m["name"] for m in members]
    is_deb = path.suffix.lower() == ".deb" or "debian-binary" in names

    clean_members = [{k: v for k, v in m.items() if k != "_body"} for m in members]
    if not is_deb:
        return {
            "kind": "ar",
            "summary": "Unix ar Archive",
            "facets": {"ar_archive": make_facet("ar_archive", {"member_count": len(clean_members), "members": clean_members}, coverage=cov)},
        }

    deb_ver = None
    ctrl_facet = make_facet("deb_control", availability=FacetAvailability(False, "control.tar.* member absent"))
    data_facet = make_facet("deb_data", availability=FacetAvailability(False, "data.tar.* member absent"))

    for m in members:
        body = m.get("_body")
        if m["name"] == "debian-binary" and body is not None:
            deb_ver = body.decode("utf-8", errors="replace").strip()
        elif m["name"].startswith("control.tar") and body is not None:
            try:
                c_entries, c_files, c_cov = _open_tar_bytes(body, m["name"], budgets, strict_budgets=strict_budgets)
                ctrl_fields = _parse_deb_control(c_files.get("control", b"").decode("utf-8", errors="replace")) if "control" in c_files else {}
                scripts = sorted(
                    f["name"] for f in c_entries
                    if Path(f["name"]).name in _DEB_SCRIPTS
                )
                ctrl_facet = make_facet("deb_control", {"fields": ctrl_fields, "maintainer_scripts": scripts, "entries": c_entries}, coverage=c_cov)
            except TargetFailure as exc:
                if exc.failure_kind == "unsupported":
                    ctrl_facet = make_facet("deb_control", availability=FacetAvailability(False, exc.reason))
                else:
                    raise
        elif m["name"].startswith("data.tar") and body is not None:
            try:
                d_entries, _d_files, d_cov = _open_tar_bytes(body, m["name"], budgets, strict_budgets=strict_budgets)
                data_facet = make_facet("deb_data", {"member_count": len(d_entries), "members": d_entries}, coverage=d_cov)
            except TargetFailure as exc:
                if exc.failure_kind == "unsupported":
                    data_facet = make_facet("deb_data", availability=FacetAvailability(False, exc.reason))
                else:
                    raise

    return {
        "kind": "deb",
        "summary": "Debian Package (.deb)",
        "facets": {
            "ar_archive": make_facet("ar_archive", {"debian_binary_version": deb_ver, "members": clean_members}, coverage=cov),
            "deb_control": ctrl_facet,
            "deb_data": data_facet,
        },
    }


# ------------------------------------------------------------------ Release exposure audit

_EXPOSURE_RULES: list[tuple[str, re.Pattern[bytes]]] = [
    ("aws_access_key", re.compile(rb"AKIA[0-9A-Z]{16}")),
    ("github_pat", re.compile(rb"ghp_[A-Za-z0-9]{20,}")),
    ("private_key_pem", re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("jwt_token", re.compile(rb"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("bearer_token", re.compile(rb"Bearer\s+[A-Za-z0-9._-]{16,}")),
    ("generic_secret_assign", re.compile(rb"(?i)(?:api_key|secret|token|password)\s*[:=]\s*['\"]([A-Za-z0-9_/+=-]{8,})['\"]")),
]


def _redact(raw: bytes) -> str:
    txt = raw.decode("utf-8", errors="replace")
    return f"{txt[:4]}…({len(txt)}B)"


def scan_bytes_for_exposure(blob: bytes, member_path: str, *, max_findings: int = 100) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    low = member_path.lower().replace("\\", "/")
    base = low.rsplit("/", 1)[-1]
    if low.endswith(".map"):
        findings.append({"rule_id": "source_map_shipped", "path": member_path, "offset": 0, "preview": ".map"})
    if base.startswith(".env") or "/.env" in low:
        findings.append({"rule_id": "dotenv_shipped", "path": member_path, "offset": 0, "preview": base})
    if "/.git/" in f"/{low}" or base == ".git":
        findings.append({"rule_id": "git_metadata_shipped", "path": member_path, "offset": 0, "preview": ".git"})

    for rule_id, rx in _EXPOSURE_RULES:
        for m in rx.finditer(blob):
            secret_bytes = m.group(1) if m.lastindex else m.group(0)
            findings.append({
                "rule_id": rule_id,
                "path": member_path,
                "offset": m.start(),
                "preview": _redact(secret_bytes),
            })
            if len(findings) >= max_findings:
                return findings
    return findings


# ------------------------------------------------------------------ Flash SWF (FWS / CWS / ZWS)


def _read_swf_rect(buf: bytes, offset: int) -> tuple[dict[str, int], int]:
    """Decode SWF bit-packed RECT structure (twips) and return (rect_dict, next_byte_offset)."""
    if offset >= len(buf):
        raise TargetFailure("truncated", "SWF RECT missing", format="swf", offset=offset)
    nbits = (buf[offset] >> 3) & 0x1F
    total_bits = 5 + 4 * nbits
    byte_len = (total_bits + 7) // 8
    if offset + byte_len > len(buf):
        raise TargetFailure("truncated", "SWF RECT extends past movie", format="swf", offset=offset)
    val = int.from_bytes(buf[offset : offset + byte_len], "big")
    bit_pos = byte_len * 8 - 5

    def _signed_field() -> int:
        nonlocal bit_pos
        if nbits == 0:
            return 0
        bit_pos -= nbits
        raw_v = (val >> bit_pos) & ((1 << nbits) - 1)
        sign_bit = 1 << (nbits - 1)
        return (raw_v ^ sign_bit) - sign_bit

    xmin, xmax, ymin, ymax = _signed_field(), _signed_field(), _signed_field(), _signed_field()
    return {"xmin": xmin, "xmax": xmax, "ymin": ymin, "ymax": ymax}, offset + byte_len


def inspect_swf(path: Path, budgets: Budgets, *, strict_budgets: bool = False) -> dict[str, Any]:
    """Passively inventory FWS (stored) and CWS (zlib) SWF containers without executing ActionScript."""
    raw = bounded_read_bytes(path, budgets.max_bytes, operation="swf")
    if len(raw) < 8 or raw[:3] not in (b"FWS", b"CWS", b"ZWS"):
        raise TargetFailure("unrecognized", "Expected FWS, CWS, or ZWS SWF header", format="swf", path=path)
    sig = raw[:3].decode("ascii")
    version = raw[3]
    file_len = struct.unpack_from("<I", raw, 4)[0]
    if sig == "ZWS":
        raise TargetFailure(
            "unsupported",
            "ZWS (LZMA-compressed) SWF inspection is unsupported offline; supply FWS or CWS",
            format="swf",
            path=path,
        )
    if file_len < 8:
        raise TargetFailure("malformed", f"SWF declared FileLength {file_len} < 8", format="swf", path=path, offset=4)

    if sig == "CWS":
        needed_decomp = file_len - 8
        if needed_decomp > budgets.max_decompress_bytes:
            raise BudgetExceededError("max_decompress_bytes", budgets.max_decompress_bytes, needed_decomp, operation="swf")
        try:
            decomp_obj = zlib.decompressobj()
            body = decomp_obj.decompress(raw[8:], budgets.max_decompress_bytes + 1)
            if decomp_obj.unconsumed_tail or len(body) > budgets.max_decompress_bytes:
                raise BudgetExceededError("max_decompress_bytes", budgets.max_decompress_bytes, needed_decomp, operation="swf")
            if decomp_obj.unused_data:
                raise TargetFailure("malformed", "CWS zlib stream has trailing bytes after EOF", format="swf", path=path)
        except zlib.error as exc:
            raise TargetFailure("malformed", f"corrupt CWS zlib stream: {exc}", format="swf", path=path) from exc
        if len(body) + 8 != file_len:
            raise TargetFailure("malformed", f"CWS decompressed size {len(body) + 8} != FileLength {file_len}", format="swf", path=path)
        norm_bytes = b"FWS" + raw[3:8] + body
    else:
        if len(raw) < file_len:
            raise TargetFailure(
                "truncated",
                f"FWS file length {len(raw)} < declared FileLength {file_len}",
                format="swf",
                path=path,
                available_bytes=len(raw),
                required_bytes=file_len,
            )
        norm_bytes = raw[:file_len]

    norm_sha = sha256_hex(norm_bytes)
    rect, cur = _read_swf_rect(norm_bytes, 8)
    if cur + 4 > len(norm_bytes):
        raise TargetFailure("truncated", "SWF frame rate/count truncated", format="swf", path=path, offset=cur)
    frame_rate_raw, frame_count = struct.unpack_from("<HH", norm_bytes, cur)
    frame_rate = round(frame_rate_raw / 256.0, 4)
    cur += 4

    tag_counts: dict[str, int] = {}
    as3_flag: bool | None = None
    symbols: dict[int, list[str]] = {}
    raw_binary_tags: list[tuple[int, int, bytes]] = []
    tags_walked = 0
    truncated = False

    while cur + 2 <= len(norm_bytes):
        if tags_walked >= budgets.max_records:
            if strict_budgets:
                raise BudgetExceededError("max_records", budgets.max_records, operation="swf")
            truncated = True
            break
        tag_hdr = struct.unpack_from("<H", norm_bytes, cur)[0]
        cur += 2
        tag_code = tag_hdr >> 6
        tag_len = tag_hdr & 0x3F
        if tag_len == 0x3F:
            if cur + 4 > len(norm_bytes):
                raise TargetFailure("truncated", "SWF long tag length truncated", format="swf", path=path, offset=cur)
            tag_len = struct.unpack_from("<I", norm_bytes, cur)[0]
            cur += 4
        if cur + tag_len > len(norm_bytes):
            raise TargetFailure("truncated", f"SWF tag {tag_code} truncated", format="swf", path=path, offset=cur)

        payload = norm_bytes[cur : cur + tag_len]
        cur += tag_len
        tags_walked += 1
        tag_counts[str(tag_code)] = tag_counts.get(str(tag_code), 0) + 1

        if tag_code == 69 and len(payload) >= 4:  # FileAttributes
            as3_flag = bool(struct.unpack_from("<I", payload, 0)[0] & 0x08)
        elif tag_code == 76 and len(payload) >= 2:  # SymbolClass
            num_syms = struct.unpack_from("<H", payload, 0)[0]
            spos = 2
            for _ in range(min(num_syms, budgets.max_members)):
                if spos + 2 > len(payload):
                    break
                cid = struct.unpack_from("<H", payload, spos)[0]
                spos += 2
                nul = payload.find(b"\x00", spos)
                if nul < 0:
                    break
                sname = payload[spos:nul].decode("utf-8", errors="replace")
                symbols.setdefault(cid, []).append(sname)
                spos = nul + 1
        elif tag_code == 87 and len(payload) >= 6:  # DefineBinaryData (tag_id + reserved u32)
            cid = struct.unpack_from("<H", payload, 0)[0]
            bin_data = payload[6:]
            raw_binary_tags.append((cid, cur - len(bin_data), bin_data))
        elif tag_code == 0:  # End
            break

    occurrences: list[dict[str, Any]] = []
    for cid, norm_off, bin_data in raw_binary_tags[: budgets.max_members]:
        ext = ".swf" if bin_data[:3] in (b"FWS", b"CWS", b"ZWS") else ".bin"
        occurrences.append({
            "character_id": cid,
            "logical_path": f"binary_data/{cid}{ext}",
            "normalized_offset": norm_off,
            "size_bytes": len(bin_data),
            "sha256": sha256_hex(bin_data),
            "symbol_names": symbols.get(cid, []),
        })

    cov = CoverageDeclaration.partial(scope="container-entries") if truncated else CoverageDeclaration.complete(scope="container-entries")
    data = {
        "signature": sig,
        "version": version,
        "declared_file_length": file_len,
        "normalized_sha256": norm_sha,
        "stage_twips": rect,
        "frame_rate": frame_rate,
        "frame_count": frame_count,
        "as3": as3_flag,
        "tag_counts": tag_counts,
        "binary_data_count": len(occurrences),
        "binary_data_occurrences": occurrences,
    }
    return {"kind": "swf", "summary": f"Flash SWF ({sig} v{version}, {len(occurrences)} binary payloads)", "facets": {"swf_container": make_facet("swf_container", data, coverage=cov)}}
