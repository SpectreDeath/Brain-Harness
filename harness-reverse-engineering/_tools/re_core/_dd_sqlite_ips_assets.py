"""Passive SQLite schema, Apple .ips crash report, OpenAPI/GraphQL-vs-HAR diff & GPU/Audio asset header parsers."""

from __future__ import annotations

import json
import re
import sqlite3
import struct
import uuid
from pathlib import Path
from typing import Any

from ._pkg_archives import _redact
from .envelope import CoverageDeclaration, FacetAvailability, make_facet, make_signature
from .io_guard import TargetFailure

SQLITE_MAGIC = b"SQLite format 3\x00"
_SENSITIVE_HEADERS = frozenset({
    "authorization",
    "proxy-authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "x-auth-token",
    "x-access-token",
})

_TEMPLATE_SEG_RE = re.compile(r"^(\{[^{}]+\}|:[A-Za-z0-9_]+)$")
_UUID_LIKE_SEG_RE = re.compile(r"^(?:[0-9]+|[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}|[0-9a-fA-F]{24,64})$")
_GRAPHQL_OP_BLOCK_RE = re.compile(r"\btype\s+(Query|Mutation|Subscription)\s*\{([^}]*)\}", re.IGNORECASE | re.DOTALL)
_GRAPHQL_FIELD_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(|:)", re.MULTILINE)


def inspect_sqlite_file(path: Path, raw_head: bytes, size_bytes: int, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Read SQLite 3 header and schema via strictly read-only immutable URI mode (zero WAL/SHM creation)."""
    if len(raw_head) < 100 or raw_head[:16] != SQLITE_MAGIC:
        raise TargetFailure("unrecognized", "Not a SQLite 3 database (bad 16-byte header magic)", format="sqlite")

    page_size = struct.unpack_from(">H", raw_head, 16)[0]
    if page_size == 1:
        page_size = 65536
    write_ver, read_ver = raw_head[18], raw_head[19]
    schema_cookie, schema_format = struct.unpack_from(">II", raw_head, 40)
    text_enc = {1: "UTF-8", 2: "UTF-16le", 3: "UTF-16be"}.get(struct.unpack_from(">I", raw_head, 56)[0], "unknown")
    user_version, _, app_id = struct.unpack_from(">III", raw_head, 60)

    wal_path = Path(f"{path}-wal")
    shm_path = Path(f"{path}-shm")
    companion_wal = wal_path.exists()
    companion_shm = shm_path.exists()

    uri = f"{path.resolve().as_uri()}?mode=ro&immutable=1"
    objects: list[dict[str, Any]] = []
    truncated = False
    try:
        conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        try:
            cur = conn.cursor()
            rows = cur.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' ORDER BY rowid"
            ).fetchall()
            for rtype, name, tbl_name, sql_ddl in rows[:max_records]:
                entry: dict[str, Any] = {
                    "type": rtype,
                    "name": name,
                    "table": tbl_name,
                    "sql": sql_ddl,
                }
                if rtype == "table":
                    safe_qname = '"' + str(name).replace('"', '""') + '"'
                    cols = cur.execute(f"PRAGMA table_info({safe_qname})").fetchall()
                    entry["columns"] = [
                        {"cid": c[0], "name": c[1], "type": c[2], "notnull": bool(c[3]), "pk": bool(c[5])}
                        for c in cols
                    ]
                objects.append(entry)
            if len(rows) > max_records:
                truncated = True
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        raise TargetFailure("malformed", f"SQLite schema inspection failed: {exc}", format="sqlite") from exc

    hdr_info = {
        "page_size": page_size,
        "write_version": write_ver,
        "read_version": read_ver,
        "text_encoding": text_enc,
        "schema_cookie": schema_cookie,
        "schema_format": schema_format,
        "user_version": user_version,
        "application_id": f"0x{app_id:08x}",
        "companion_wal_present": companion_wal,
        "companion_shm_present": companion_shm,
        "immutable_readonly_open": True,
    }
    cov = CoverageDeclaration.partial(scope="container-entries") if truncated else CoverageDeclaration.complete(scope="container-entries")
    facets = [
        make_facet("sqlite_header", hdr_info),
        make_facet("schema_objects", objects, coverage=cov, item_count=len(objects)),
    ]
    if companion_wal:
        facets.append(make_facet("limitations", ["Companion -wal file exists; immutable=1 mode skipped uncheckpointed WAL frames."], item_count=1))
    sigs = [make_signature("format", "sqlite3", {"tables": sum(1 for o in objects if o["type"] == "table"), "text_encoding": text_enc})]
    return "sqlite3", f"SQLite 3 ({len(objects)} schema objects, {text_enc})", facets, sigs


def _strict_json_loads(text: str, *, fmt: str) -> Any:
    def _no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise TargetFailure("malformed", f"Duplicate JSON key {k!r}", format=fmt)
            out[k] = v
        return out

    try:
        return json.loads(text, object_pairs_hook=_no_dups)
    except TargetFailure:
        raise
    except json.JSONDecodeError as exc:
        raise TargetFailure("malformed", f"Invalid JSON in {fmt}: {exc}", format=fmt) from exc


def _normalize_uuid(val: str | None) -> str | None:
    if not val:
        return None
    cleaned = val.strip().replace("-", "").lower()
    if len(cleaned) == 32:
        try:
            return str(uuid.UUID(cleaned))
        except ValueError:
            return val.lower()
    return val.lower()


def _classify_ips_crash(body: dict[str, Any]) -> str:
    exc = body.get("exception") or {}
    term = body.get("termination") or {}
    exc_type = str(exc.get("type") or "").upper()
    codes = str(exc.get("codes") or "") + " " + str(exc.get("subtype") or "")
    term_code = term.get("code")
    term_code_str = hex(term_code).lower() if isinstance(term_code, int) else str(term_code or "").lower()
    reasons_text = " ".join(str(r) for r in (term.get("reasons") or []))

    if "0x8badf00d" in term_code_str or "8badf00d" in reasons_text.lower():
        return "watchdog_timeout"
    if "0xdead10cc" in term_code_str or "jetsam" in reasons_text.lower():
        return "jetsam_oom"
    if "KERN_INVALID_ADDRESS" in codes and ("0x0000000000000000" in codes or "0x0 " in codes):
        return "exc_bad_access_null"
    if "EXC_BAD_ACCESS" in exc_type:
        return "exc_bad_access_kern_invalid" if "KERN_INVALID_ADDRESS" in codes else "exc_bad_access"
    if "PAC" in exc_type or "POINTER_AUTH" in reasons_text.upper():
        return "pac_auth_failure"
    if "dyld" in reasons_text.lower() or "Library not loaded" in reasons_text:
        return "dyld_missing_library"
    if "EXC_CRASH" in exc_type and "SIGABRT" in str(exc.get("signal") or ""):
        return "abort"
    return "unclassified"


def inspect_apple_ips_bytes(data: bytes, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse Apple JSON .ips crash report (line-1 metadata + JSON crash body)."""
    if b"\x00" in data:
        raise TargetFailure("malformed", "NUL byte encountered in .ips crash report", format="apple-ips")
    try:
        text = data.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise TargetFailure("malformed", f"Invalid UTF-8 in .ips crash report: {exc}", format="apple-ips") from exc

    nl = text.find("\n")
    if nl < 0:
        raise TargetFailure("truncated", "Apple .ips requires metadata line followed by crash body", format="apple-ips")
    meta = _strict_json_loads(text[:nl].strip(), fmt="apple-ips")
    body_text = text[nl + 1 :].strip()
    if not body_text:
        raise TargetFailure("truncated", "Empty crash body in .ips report", format="apple-ips")
    body = _strict_json_loads(body_text, fmt="apple-ips")
    if not isinstance(meta, dict) or not isinstance(body, dict):
        raise TargetFailure("malformed", "Apple .ips header and body must be JSON objects", format="apple-ips")

    bug_type = str(meta.get("bug_type") or body.get("bug_type") or "")
    threads = body.get("threads") or []
    used_images = body.get("usedImages") or []
    fault_idx = body.get("faultingThread")
    norm_images = [
        {
            "index": idx,
            "name": img.get("name"),
            "arch": img.get("arch"),
            "source": img.get("source"),
            "base": img.get("base"),
            "uuid": _normalize_uuid(img.get("uuid")),
        }
        for idx, img in enumerate(used_images[:max_records])
        if isinstance(img, dict)
    ]

    crash_class = _classify_ips_crash(body)
    rosetta = any(bool(t.get("translated")) for t in threads if isinstance(t, dict)) or bool(body.get("translated"))
    thread_summaries: list[dict[str, Any]] = []
    for tidx, th in enumerate(threads[:max_records]):
        if not isinstance(th, dict):
            continue
        frames = th.get("frames") or []
        thread_summaries.append({
            "index": tidx,
            "triggered": bool(th.get("triggered")) or tidx == fault_idx,
            "translated": bool(th.get("translated")),
            "frame_count": len(frames),
            "top_frames": [
                {
                    "imageIndex": fr.get("imageIndex"),
                    "imageOffset": fr.get("imageOffset"),
                    "symbol": fr.get("symbol"),
                }
                for fr in frames[:16]
                if isinstance(fr, dict)
            ],
        })

    cov = (
        CoverageDeclaration.partial(scope="container-entries")
        if len(threads) > max_records or len(used_images) > max_records
        else CoverageDeclaration.complete(scope="container-entries")
    )
    facets = [
        make_facet("ips_header", {
            "app_name": meta.get("app_name"),
            "app_version": meta.get("app_version"),
            "bug_type": bug_type,
            "os_version": meta.get("os_version"),
            "incident_id": meta.get("incident_id"),
            "crash_classification": crash_class,
            "rosetta_translated": rosetta,
            "faulting_thread": fault_idx,
        }),
        make_facet("threads", thread_summaries, coverage=cov, item_count=len(thread_summaries)),
        make_facet("used_images", norm_images, coverage=cov, item_count=len(norm_images)),
    ]
    sigs = [make_signature("crash", crash_class, {"bug_type": bug_type, "rosetta": rosetta})]
    return "apple-ips", f"Apple IPS bug_type={bug_type or '?'} ({crash_class})", facets, sigs


def _path_matches_template(tmpl: str, actual: str) -> bool:
    tp = [p for p in tmpl.strip("/").split("/") if p]
    ap = [p for p in actual.strip("/").split("/") if p]
    if len(tp) != len(ap):
        return False
    return all(t == a or _TEMPLATE_SEG_RE.match(t) is not None for t, a in zip(tp, ap))


def _canonical_actual_path(url: str) -> str:
    # Strip scheme/host and query string cleanly
    rest = url.split("://", 1)[-1]
    slash = rest.find("/")
    path_only = rest[slash:] if slash >= 0 else "/"
    path_only = path_only.split("?", 1)[0]
    segs = [("{param}" if _UUID_LIKE_SEG_RE.match(s) else s) for s in path_only.split("/") if s]
    return "/" + "/".join(segs)


def diff_api_spec_and_har(spec_raw: bytes, har_raw: bytes, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Compare offline OpenAPI JSON or GraphQL SDL spec against HAR traffic with secret redaction."""
    spec_text = spec_raw.decode("utf-8", errors="replace").strip()
    har_obj = _strict_json_loads(har_raw.decode("utf-8", errors="replace"), fmt="har")
    entries = ((har_obj.get("log") or {}).get("entries") or [])[:max_records]
    if not isinstance(entries, list):
        raise TargetFailure("malformed", "HAR log.entries must be a JSON array", format="har")

    spec_kind = "openapi"
    declared_rest: list[tuple[str, str]] = []
    declared_gql: dict[str, set[str]] = {"Query": set(), "Mutation": set(), "Subscription": set()}

    if spec_text.startswith("{"):
        spec_json = _strict_json_loads(spec_text, fmt="openapi")
        paths = spec_json.get("paths") or {}
        if not isinstance(paths, dict):
            raise TargetFailure("malformed", "OpenAPI paths must be a JSON object", format="openapi")
        for p, methods_obj in paths.items():
            if isinstance(methods_obj, dict):
                for m in methods_obj:
                    ml = str(m).upper()
                    if ml in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}:
                        declared_rest.append((ml, str(p)))
    else:
        spec_kind = "graphql-sdl"
        matches = _GRAPHQL_OP_BLOCK_RE.findall(spec_text)
        if not matches:
            raise TargetFailure("unrecognized", "API spec must be OpenAPI JSON or GraphQL SDL", format="api-spec")
        for op_kind, block in matches:
            norm_kind = op_kind.capitalize()
            for field in _GRAPHQL_FIELD_RE.findall(block):
                declared_gql.setdefault(norm_kind, set()).add(field)

    observed_reqs: list[dict[str, Any]] = []
    covered_rest: set[tuple[str, str]] = set()
    undocumented_rest: list[str] = []
    observed_gql_ops: set[str] = set()
    redacted_header_count = 0

    for ent in entries:
        if not isinstance(ent, dict):
            continue
        req = ent.get("request") or {}
        resp = ent.get("response") or {}
        method = str(req.get("method") or "GET").upper()
        url = str(req.get("url") or "/")
        path_only = ("/" + url.split("://", 1)[-1].split("/", 1)[-1] if "://" in url else url).split("?", 1)[0]
        if not path_only.startswith("/"):
            path_only = "/" + path_only

        clean_headers = []
        for h in req.get("headers") or []:
            if not isinstance(h, dict):
                continue
            hname = str(h.get("name") or "")
            hval = str(h.get("value") or "")
            if hname.lower() in _SENSITIVE_HEADERS:
                redacted_header_count += 1
                clean_headers.append({"name": hname, "value": "[REDACTED]"})
            else:
                clean_headers.append({"name": hname, "value": _redact(hval.encode("utf-8", errors="replace"))})

        post_text = ((req.get("postData") or {}).get("text") or "") if isinstance(req.get("postData"), dict) else ""
        if spec_kind == "graphql-sdl" and post_text:
            try:
                gql_body = json.loads(post_text)
                qtxt = str(gql_body.get("query") or "")
                for fn in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(|\{)", qtxt):
                    if fn not in {"query", "mutation", "subscription"}:
                        observed_gql_ops.add(fn)
            except (json.JSONDecodeError, AttributeError):
                pass

        if spec_kind == "openapi":
            matched = False
            for dm, dp in declared_rest:
                if dm == method and _path_matches_template(dp, path_only):
                    covered_rest.add((dm, dp))
                    matched = True
                    break
            if not matched:
                sig_str = f"{method} {_canonical_actual_path(url)}"
                if sig_str not in undocumented_rest:
                    undocumented_rest.append(sig_str)

        observed_reqs.append({
            "method": method,
            "path": path_only,
            "status": resp.get("status"),
            "headers": clean_headers,
        })

    if spec_kind == "openapi":
        missing_rest = [f"{m} {p}" for m, p in declared_rest if (m, p) not in covered_rest]
        diff_summary = {
            "spec_kind": spec_kind,
            "declared_endpoint_count": len(declared_rest),
            "covered_endpoints": sorted(f"{m} {p}" for m, p in covered_rest),
            "missing_from_har": sorted(missing_rest),
            "undocumented_in_spec": sorted(undocumented_rest),
            "redacted_headers": redacted_header_count,
        }
    else:
        all_gql = {fn for s in declared_gql.values() for fn in s}
        diff_summary = {
            "spec_kind": spec_kind,
            "declared_operations": {k: sorted(v) for k, v in declared_gql.items()},
            "covered_operations": sorted(all_gql & observed_gql_ops),
            "missing_from_har": sorted(all_gql - observed_gql_ops),
            "undocumented_in_spec": sorted(observed_gql_ops - all_gql),
            "redacted_headers": redacted_header_count,
        }

    facets = [
        make_facet("api_diff", diff_summary),
        make_facet("har_requests", observed_reqs, item_count=len(observed_reqs)),
    ]
    sigs = [make_signature("format", f"api_har_diff_{spec_kind}", {"har_entries": len(observed_reqs)})]
    return f"api-har-{spec_kind}", f"{spec_kind} vs HAR ({len(observed_reqs)} requests)", facets, sigs


def inspect_asset_header_bytes(data: bytes) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Read header-only metadata from DDS, GLB (glTF2), KTX1/KTX2, Ogg Opus, or Vulkan pipeline cache."""
    if len(data) >= 128 and data[:4] == b"DDS " and struct.unpack_from("<I", data, 4)[0] == 124:
        flags, height, width, pitch, depth, mipmaps = struct.unpack_from("<6I", data, 8)
        fourcc = data[84:88].decode("ascii", errors="replace").rstrip("\x00")
        dxgi_format = struct.unpack_from("<I", data, 128)[0] if fourcc == "DX10" and len(data) >= 148 else None
        hdr_bytes = 148 if fourcc == "DX10" else 128
        payload_bytes = len(data) - hdr_bytes
        if payload_bytes <= 0:
            raise TargetFailure(
                "truncated",
                "DDS header has no pixel payload bytes",
                format="dds",
                offset=hdr_bytes,
                available_bytes=max(0, payload_bytes),
                required_bytes=1,
            )
        meta = {
            "format": "dds",
            "width": width,
            "height": height,
            "depth": depth,
            "mipmaps": mipmaps,
            "fourcc": fourcc,
            "dxgi_format": dxgi_format,
            "payload_bytes": payload_bytes,
        }
        return "asset-dds", f"DDS {width}x{height} ({fourcc or 'RGB'})", [make_facet("asset_header", meta)], [make_signature("format", "dds", meta)]

    if len(data) >= 20 and data[:4] == b"glTF":
        version, total_len, chunk0_len = struct.unpack_from("<III", data, 4)
        chunk0_type = data[16:20]
        gltf_counts: dict[str, int] = {}
        embedded_data_uri_images = 0
        if chunk0_type == b"JSON" and 20 + chunk0_len <= len(data):
            gjson = json.loads(data[20 : 20 + chunk0_len].decode("utf-8", errors="replace"))
            for key in ("scenes", "nodes", "meshes", "materials", "textures", "images"):
                if isinstance(gjson.get(key), list):
                    gltf_counts[key] = len(gjson[key])
            for img in gjson.get("images") or []:
                if isinstance(img, dict) and isinstance(img.get("uri"), str) and img["uri"].startswith("data:"):
                    embedded_data_uri_images += 1
        meta = {
            "format": "glb",
            "version": version,
            "total_length": total_len,
            "counts": gltf_counts,
            "embedded_data_uri_images": embedded_data_uri_images,
        }
        return "asset-glb", f"glTF2 GLB v{version}", [make_facet("asset_header", meta)], [make_signature("format", "glb", meta)]

    if len(data) >= 80 and data[:12] == b"\xabKTX 20\xbb\r\n\x1a\n":
        vk_fmt, type_sz, px_w, px_h, px_d, layers, faces, levels, supercomp = struct.unpack_from("<9I", data, 12)
        meta = {"format": "ktx2", "vk_format": vk_fmt, "type_size": type_sz, "width": px_w, "height": px_h, "depth": px_d, "layers": layers, "faces": faces, "levels": levels, "supercompression": supercomp}
        return "asset-ktx2", f"KTX2 {px_w}x{px_h}", [make_facet("asset_header", meta)], [make_signature("format", "ktx2", meta)]

    if len(data) >= 64 and data[:12] == b"\xabKTX 11\xbb\r\n\x1a\n":
        endian_sig = struct.unpack_from("<I", data, 12)[0]
        e = "<" if endian_sig == 0x04030201 else ">"
        gl_type, gl_fmt, gl_int, px_w, px_h, px_d, array_elems, faces, mipmaps = struct.unpack_from(f"{e}9I", data, 16 + 4)
        meta = {"format": "ktx1", "width": px_w, "height": px_h, "depth": px_d, "faces": faces, "mipmaps": mipmaps}
        return "asset-ktx1", f"KTX1 {px_w}x{px_h}", [make_facet("asset_header", meta)], [make_signature("format", "ktx1", meta)]

    if len(data) >= 47 and data[:4] == b"OggS":
        opus_idx = data[:96].find(b"OpusHead")
        if opus_idx >= 0 and opus_idx + 19 <= len(data):
            ver, ch, pre_skip, sr, gain, map_fam = struct.unpack_from("<BBHIhB", data, opus_idx + 8)
            meta = {"format": "ogg-opus", "version": ver, "channels": ch, "pre_skip": pre_skip, "sample_rate": sr, "output_gain": gain, "channel_mapping_family": map_fam}
            return "asset-ogg-opus", f"OggOpus ({ch}ch, {sr}Hz)", [make_facet("asset_header", meta)], [make_signature("format", "ogg_opus", meta)]

    if len(data) >= 32:
        hdr_sz, hdr_ver, vendor_id, device_id = struct.unpack_from("<IIII", data, 0)
        if hdr_sz == 32 and hdr_ver == 1:
            cache_uuid = str(uuid.UUID(bytes=data[16:32]))
            meta = {"format": "vulkan-pipeline-cache", "header_version": hdr_ver, "vendor_id": f"0x{vendor_id:04x}", "device_id": f"0x{device_id:04x}", "pipeline_cache_uuid": cache_uuid}
            return "asset-vulkan-cache", f"Vulkan Pipeline Cache (vendor 0x{vendor_id:04x})", [make_facet("asset_header", meta)], [make_signature("format", "vulkan_pipeline_cache", meta)]

    raise TargetFailure("unrecognized", "Unrecognized DDS, GLB, KTX1/KTX2, OggOpus, or Vulkan pipeline cache header", format="asset")
