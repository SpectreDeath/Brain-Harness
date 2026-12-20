"""Passive historical web archive, GDELT/RSS feed, and pure-Python EXIF/XMP/PNG/PDF metadata collectors."""

from __future__ import annotations

import json
from pathlib import Path
import re
import struct
from typing import Any
from urllib.parse import quote, urlparse
import xml.etree.ElementTree as ET
from xml.parsers import expat
import zipfile
import zlib

from .envelope import (
    CoverageDeclaration,
    build_envelope,
    make_artifact,
    make_facet,
    make_signature,
    make_source_provenance,
    sha256_hex,
)
from .io_guard import (
    BudgetExceededError,
    Budgets,
    TargetFailure,
    bounded_http_get,
    bounded_read_bytes,
)

PLUGIN = "osint_core.archive_media"

_UNSAFE_XML_RX = re.compile(r"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


def _has_forbidden_xml_decl(raw: bytes) -> bool:
    for enc in ("utf-8", "utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le", "utf-32-be", "latin-1"):
        try:
            decoded = raw.decode(enc, errors="ignore")
        except LookupError:
            continue
        if _UNSAFE_XML_RX.search(decoded) or _UNSAFE_XML_RX.search(decoded.replace("\x00", "")):
            return True
    return False


def _safe_parse_xml(raw: bytes, *, operation: str) -> ET.Element:
    if _has_forbidden_xml_decl(raw):
        raise TargetFailure("malformed", "rejected XML containing <!DOCTYPE or <!ENTITY (XXE guard)", operation=operation, format="xml")

    def _forbid(*_args: Any, **_kwargs: Any) -> None:
        raise TargetFailure("malformed", "rejected XML containing <!DOCTYPE or <!ENTITY (XXE guard)", operation=operation, format="xml")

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
        raise TargetFailure("malformed", f"invalid XML feed: {exc}", operation=operation, format="xml") from exc


def _load_or_fetch(target_or_path: str | Path, *, live: bool, live_url: str, operation: str, budgets: Budgets) -> tuple[bytes, dict[str, Any]]:
    p = Path(target_or_path)
    if not live:
        if p.exists() and p.is_file():
            return bounded_read_bytes(p, budgets.max_bytes, operation=operation), make_source_provenance(source_mode="offline_capture")
        raise TargetFailure("selection", f"Offline file {target_or_path!r} does not exist (pass --live to query {live_url})", operation=operation, path=p)
    resp = bounded_http_get(live_url, budgets=budgets, operation=operation)
    prov = make_source_provenance(
        source_mode="cached" if resp.get("cached") else "live",
        source_url=resp["url"],
        fetched_at_utc=resp["fetched_at_utc"],
        ttl_seconds=budgets.cache_ttl_seconds,
        fallback_reason="response truncated at max_fetch_bytes" if resp["truncated"] else None,
    )
    return resp["body"], prov


# ------------------------------------------------------------------ Wayback Machine CDX


def inspect_wayback_cdx(
    target_or_path: str | Path,
    *,
    live: bool = False,
    limit: int = 200,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse Wayback CDX JSON/TSV timeline snapshots (or query ``web.archive.org`` when ``live=True``)."""
    b = budgets or Budgets()
    t_str = str(target_or_path).strip()
    live_url = f"https://web.archive.org/cdx/search/cdx?url={quote(t_str)}&output=json&limit={min(limit, b.max_records)}"
    raw, prov = _load_or_fetch(target_or_path, live=live, live_url=live_url, operation="wayback", budgets=b)
    text = raw.decode("utf-8", errors="replace").strip()

    rows: list[dict[str, Any]] = []
    truncated = False
    omitted = 0

    if text.startswith("["):
        try:
            arr = json.loads(text)
        except json.JSONDecodeError as exc:
            raise TargetFailure("malformed", f"invalid Wayback CDX JSON: {exc}", operation="wayback", format="cdx-json") from exc
        if not isinstance(arr, list):
            raise TargetFailure("malformed", "CDX JSON root must be a list", operation="wayback", format="cdx-json")
        header = [str(c) for c in arr[0]] if arr and isinstance(arr[0], list) and "timestamp" in str(arr[0]).lower() else ["urlkey", "timestamp", "original", "mimetype", "statuscode", "digest", "length"]
        data_rows = arr[1:] if (arr and arr[0] == header) else arr
        cap = min(limit, b.max_records)
        if len(data_rows) > cap:
            truncated = True
            omitted = len(data_rows) - cap
        for r in data_rows[:cap]:
            if isinstance(r, list):
                rec = {header[i]: r[i] for i in range(min(len(header), len(r)))}
                rows.append(rec)
    else:
        lines = [ln for ln in text.splitlines() if ln.strip()]
        cap = min(limit, b.max_records)
        if len(lines) > cap:
            truncated = True
            omitted = len(lines) - cap
        cols = ["urlkey", "timestamp", "original", "mimetype", "statuscode", "digest", "length"]
        for ln in lines[:cap]:
            parts = ln.split()
            rows.append({cols[i]: parts[i] for i in range(min(len(cols), len(parts)))})

    timestamps = sorted(str(r.get("timestamp") or "") for r in rows if r.get("timestamp"))
    digests = sorted({str(r.get("digest") or "") for r in rows if r.get("digest")})
    statuses: dict[str, int] = {}
    for r in rows:
        sc = str(r.get("statuscode") or "unknown")
        statuses[sc] = statuses.get(sc, 0) + 1

    data = {
        "capture_count": len(rows),
        "first_timestamp": timestamps[0] if timestamps else None,
        "last_timestamp": timestamps[-1] if timestamps else None,
        "unique_digests": len(digests),
        "status_counts": statuses,
        "snapshots": rows,
    }
    cov = CoverageDeclaration.partial(omitted_count=omitted, scope="timeline", truncated=truncated) if (truncated or prov.get("fallback_reason")) else CoverageDeclaration.complete(scope="timeline")
    facets = {"wayback_timeline": make_facet("wayback_timeline", data, coverage=cov, item_count=len(rows))}
    sigs = [make_signature("wayback_digest", d, {}) for d in digests[:24]]
    artifact = make_artifact(str(target_or_path), sha256_hex(raw), len(raw), "osint_wayback", f"Wayback CDX ({len(rows)} snapshots)")
    return build_envelope(artifact=artifact, facets=facets, signatures=sigs, tool="archive_wayback", plugin=PLUGIN, source_provenance=prov, budgets=b)


# ------------------------------------------------------------------ GDELT / RSS / Atom feeds


def inspect_news_feed(
    target_or_path: str | Path,
    *,
    live: bool = False,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse GDELT DOC 2.0 JSON, JSON Feed, or XXE-safe RSS/Atom XML into normalized mentions."""
    b = budgets or Budgets()
    t_str = str(target_or_path).strip()
    if t_str.startswith(("http://", "https://")):
        live_url = t_str
    else:
        live_url = f"https://api.gdeltproject.org/api/v2/doc/doc?query={quote(t_str)}&mode=ArtList&maxrecords=50&format=json"
    raw, prov = _load_or_fetch(target_or_path, live=live, live_url=live_url, operation="news-feed", budgets=b)
    text = raw.decode("utf-8", errors="replace").lstrip()

    articles: list[dict[str, Any]] = []
    feed_kind = "unknown"
    if text.startswith("{"):
        try:
            doc = json.loads(text)
        except json.JSONDecodeError as exc:
            raise TargetFailure("malformed", f"invalid JSON news feed: {exc}", operation="news-feed", format="json") from exc
        if isinstance(doc, dict) and isinstance(doc.get("articles"), list):
            feed_kind = "gdelt_doc2"
            for art in doc["articles"][: b.max_records]:
                if isinstance(art, dict):
                    articles.append({
                        "title": art.get("title"),
                        "url": art.get("url"),
                        "domain": art.get("domain") or urlparse(str(art.get("url") or "")).netloc,
                        "published": art.get("seendate"),
                        "language": art.get("language"),
                        "source_country": art.get("sourcecountry"),
                    })
        elif isinstance(doc, dict) and isinstance(doc.get("items"), list):
            feed_kind = "json_feed"
            for item in doc["items"][: b.max_records]:
                if isinstance(item, dict):
                    articles.append({
                        "title": item.get("title"),
                        "url": item.get("url"),
                        "domain": urlparse(str(item.get("url") or "")).netloc,
                        "published": item.get("date_published"),
                    })
        else:
            raise TargetFailure("malformed", "unrecognized JSON feed object (expected 'articles' or 'items')", operation="news-feed")
    elif text.startswith("<"):
        root = _safe_parse_xml(raw, operation="news-feed")
        tag = root.tag.lower().rsplit("}", 1)[-1]
        if tag == "rss" or root.find("./channel") is not None:
            feed_kind = "rss"
            for item in root.findall("./channel/item")[: b.max_records]:
                link = (item.findtext("link") or "").strip()
                articles.append({
                    "title": (item.findtext("title") or "").strip(),
                    "url": link,
                    "domain": urlparse(link).netloc,
                    "published": (item.findtext("pubDate") or "").strip(),
                })
        elif tag == "feed":
            feed_kind = "atom"
            ns = "{http://www.w3.org/2005/Atom}" if root.tag.startswith("{") else ""
            for entry in root.findall(f"./{ns}entry")[: b.max_records]:
                link_el = entry.find(f"{ns}link")
                link = (link_el.attrib.get("href") if link_el is not None else "") or ""
                articles.append({
                    "title": (entry.findtext(f"{ns}title") or "").strip(),
                    "url": link,
                    "domain": urlparse(link).netloc,
                    "published": (entry.findtext(f"{ns}updated") or entry.findtext(f"{ns}published") or "").strip(),
                })
        else:
            raise TargetFailure("malformed", f"unsupported XML root <{tag}> (expected rss or feed)", operation="news-feed")
    else:
        raise TargetFailure("unrecognized", "input is neither JSON feed nor RSS/Atom XML", operation="news-feed")

    domains = sorted({str(a["domain"]).lower() for a in articles if a.get("domain")})
    cov = CoverageDeclaration.partial(truncated=True, scope="records") if prov.get("fallback_reason") else CoverageDeclaration.complete(scope="records")
    facets = {
        "news_mentions": make_facet(
            "news_mentions",
            {"feed_kind": feed_kind, "article_count": len(articles), "source_domains": domains, "articles": articles},
            coverage=cov,
            item_count=len(articles),
        )
    }
    sigs = [make_signature("news_domain", d, {}) for d in domains[:32]]
    artifact = make_artifact(str(target_or_path), sha256_hex(raw), len(raw), f"osint_feed_{feed_kind}", f"{feed_kind} feed ({len(articles)} items)")
    return build_envelope(artifact=artifact, facets=facets, signatures=sigs, tool="archive_news_feed", plugin=PLUGIN, source_provenance=prov, budgets=b)


# ------------------------------------------------------------------ Pure-stdlib Offline EXIF / PNG / PDF Metadata

_EXIF_TAGS: dict[int, str] = {
    0x010F: "Make",
    0x0110: "Model",
    0x0112: "Orientation",
    0x0131: "Software",
    0x0132: "DateTime",
    0x013B: "Artist",
    0x8298: "Copyright",
    0x8769: "ExifIFDPointer",
    0x8825: "GPSInfoIFDPointer",
    0x9003: "DateTimeOriginal",
    0x9004: "DateTimeDigitized",
    0x9010: "OffsetTime",
    0x9011: "OffsetTimeOriginal",
    0xA430: "CameraOwnerName",
    0xA431: "BodySerialNumber",
    0xA434: "LensModel",
}


def _read_ifd(tiff: bytes, offset: int, endian: str, max_records: int) -> dict[int, Any]:
    if offset < 0 or offset + 2 > len(tiff):
        return {}
    count = struct.unpack_from(endian + "H", tiff, offset)[0]
    count = min(count, max_records, 256)
    pos = offset + 2
    out: dict[int, Any] = {}
    type_sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}
    for _ in range(count):
        if pos + 12 > len(tiff):
            break
        tag, ftype, val_count, val_raw = struct.unpack_from(endian + "HHII", tiff, pos)
        pos += 12
        unit = type_sizes.get(ftype)
        if unit is None:
            continue
        total_bytes = unit * val_count
        if total_bytes <= 4:
            raw_slice = tiff[pos - 4 : pos - 4 + total_bytes]
        else:
            if val_raw + total_bytes > len(tiff):
                continue
            raw_slice = tiff[val_raw : val_raw + total_bytes]
        if ftype in (2, 7):  # ASCII / UNDEFINED
            out[tag] = raw_slice.rstrip(b"\x00").decode("utf-8", errors="replace")
        elif ftype == 3:  # SHORT
            out[tag] = [struct.unpack_from(endian + "H", raw_slice, i * 2)[0] for i in range(min(val_count, 8))]
            if len(out[tag]) == 1:
                out[tag] = out[tag][0]
        elif ftype == 4:  # LONG
            out[tag] = [struct.unpack_from(endian + "I", raw_slice, i * 4)[0] for i in range(min(val_count, 8))]
            if len(out[tag]) == 1:
                out[tag] = out[tag][0]
        elif ftype in (5, 10):  # RATIONAL / SRATIONAL
            fmt = "II" if ftype == 5 else "ii"
            rats = []
            for i in range(min(val_count, 4)):
                num, den = struct.unpack_from(endian + fmt, raw_slice, i * 8)
                rats.append((num / den) if den else 0.0)
            out[tag] = rats[0] if len(rats) == 1 else rats
    return out


def _dms_to_deg(dms: Any, ref: str) -> float | None:
    if not isinstance(dms, list) or len(dms) < 3:
        return None
    val = float(dms[0]) + float(dms[1]) / 60.0 + float(dms[2]) / 3600.0
    if ref.upper() in ("S", "W"):
        val = -abs(val)
    return round(val, 6)


def _parse_jpeg_metadata(data: bytes, max_records: int) -> tuple[dict[str, Any], dict[str, Any] | None]:
    pos = 2
    exif_fields: dict[str, Any] = {}
    xmp_snippet: str | None = None
    gps: dict[str, Any] | None = None

    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            break
        marker = data[pos + 1]
        pos += 2
        if marker in (0xD8, 0xD9, 0xDA):  # SOI, EOI, SOS
            break
        if marker == 0x00 or (0xD0 <= marker <= 0xD7):
            continue
        seg_len = struct.unpack_from(">H", data, pos)[0]
        if seg_len < 2 or pos + seg_len > len(data):
            break
        seg = data[pos + 2 : pos + seg_len]
        pos += seg_len

        if marker == 0xE1 and seg.startswith(b"Exif\x00\x00"):
            tiff = seg[6:]
            if len(tiff) >= 8 and tiff[:2] in (b"II", b"MM"):
                endian = "<" if tiff[:2] == b"II" else ">"
                ifd0_off = struct.unpack_from(endian + "I", tiff, 4)[0]
                ifd0 = _read_ifd(tiff, ifd0_off, endian, max_records)
                for tid, val in ifd0.items():
                    if tid in _EXIF_TAGS and tid not in (0x8769, 0x8825):
                        exif_fields[_EXIF_TAGS[tid]] = val
                if isinstance(ifd0.get(0x8769), int):
                    sub = _read_ifd(tiff, ifd0[0x8769], endian, max_records)
                    for tid, val in sub.items():
                        if tid in _EXIF_TAGS:
                            exif_fields[_EXIF_TAGS[tid]] = val
                if isinstance(ifd0.get(0x8825), int):
                    g = _read_ifd(tiff, ifd0[0x8825], endian, max_records)
                    lat = _dms_to_deg(g.get(2), str(g.get(1) or "N"))
                    lon = _dms_to_deg(g.get(4), str(g.get(3) or "E"))
                    if lat is not None and lon is not None:
                        gps = {
                            "latitude": lat,
                            "longitude": lon,
                            "altitude_m": g.get(6),
                            "gps_datestamp": g.get(0x001D),
                            "gps_timestamp": g.get(0x0007),
                        }
        elif marker == 0xE1 and b"http://ns.adobe.com/xap/1.0/" in seg[:64]:
            xmp_snippet = seg.split(b"\x00", 1)[-1][:4096].decode("utf-8", errors="replace")

    if xmp_snippet:
        exif_fields["xmp_present"] = True
        exif_fields["xmp_preview"] = xmp_snippet[:512]
    return exif_fields, gps


def _parse_png_metadata(data: bytes, b: Budgets) -> dict[str, Any]:
    pos = 8
    text_chunks: dict[str, str] = {}
    while pos + 12 <= len(data):
        length = struct.unpack_from(">I", data, pos)[0]
        ctype = data[pos + 4 : pos + 8]
        if pos + 12 + length > len(data):
            break
        payload = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IEND":
            break
        if ctype == b"tEXt" and b"\x00" in payload:
            k, v = payload.split(b"\x00", 1)
            text_chunks[k.decode("latin-1", errors="replace")] = v.decode("utf-8", errors="replace")[:1024]
        elif ctype == b"zTXt" and b"\x00" in payload:
            k, rest = payload.split(b"\x00", 1)
            if len(rest) >= 2 and rest[0] == 0:
                decomp = zlib.decompressobj()
                try:
                    out = decomp.decompress(rest[1:], b.max_decompress_bytes)
                    if not decomp.eof or decomp.unconsumed_tail:
                        raise BudgetExceededError("max_decompress_bytes", b.max_decompress_bytes, operation="png-ztxt")
                    text_chunks[k.decode("latin-1", errors="replace")] = out.decode("utf-8", errors="replace")[:1024]
                except zlib.error as exc:
                    raise TargetFailure("malformed", f"corrupt PNG zTXt stream: {exc}", operation="metadata", format="png") from exc
        elif ctype == b"iTXt" and b"\x00" in payload:
            k = payload.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
            text_chunks[k] = payload.split(b"\x00")[-1].decode("utf-8", errors="replace")[:1024]
    return text_chunks


def _parse_pdf_metadata(data: bytes) -> dict[str, Any]:
    text = data.decode("latin-1", errors="replace")
    fields: dict[str, str] = {}
    for key in ("Title", "Author", "Subject", "Keywords", "Creator", "Producer", "CreationDate", "ModDate"):
        m = re.search(rf"/{key}\s*(?:\(([^()]{{0,256}})\)|<([0-9A-Fa-f]{{4,512}})>)", text)
        if not m:
            continue
        if m.group(1) is not None:
            fields[key] = m.group(1)
        elif m.group(2) is not None:
            hex_s = m.group(2)
            if len(hex_s) % 2 == 1:
                hex_s += "0"
            raw_b = bytes.fromhex(hex_s)
            if raw_b.startswith(b"\xfe\xff"):
                fields[key] = raw_b[2:].decode("utf-16-be", errors="replace")
            else:
                fields[key] = raw_b.decode("utf-8", errors="replace")

    xmp_fields: dict[str, str] = {}
    m_xmp = re.search(r"(<x:xmpmeta[\s\S]{1,16384}?</x:xmpmeta>)", text)
    if m_xmp:
        try:
            xroot = _safe_parse_xml(m_xmp.group(1).encode("utf-8"), operation="pdf-xmp")
            for el in xroot.iter():
                local = el.tag.rsplit("}", 1)[-1]
                val = (el.text or "").strip()
                if local in ("CreatorTool", "Producer", "CreateDate", "ModifyDate", "li") and val:
                    if local == "li":
                        xmp_fields.setdefault("creator_or_item", val)
                    else:
                        xmp_fields[local] = val
        except TargetFailure:
            pass

    suspicious = sorted({
        tok for tok in ("/JavaScript", "/JS", "/OpenAction", "/AA", "/Launch", "/URI") if tok in text
    })
    return {"info_fields": fields, "xmp_fields": xmp_fields, "suspicious_actions": suspicious, "xmp_present": "<x:xmpmeta" in text}


def _is_unsafe_zip_path(name: str) -> bool:
    norm = name.replace("\\", "/")
    return norm.startswith("/") or ".." in norm.split("/") or (len(norm) >= 2 and norm[1] == ":")


def _parse_office_zip_metadata(path: Path, b: Budgets) -> tuple[str, dict[str, Any]]:
    try:
        zf = zipfile.ZipFile(path, "r")
    except zipfile.BadZipFile as exc:
        raise TargetFailure("malformed", f"corrupt Office ZIP container: {exc}", operation="metadata", path=path, format="zip") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > b.max_members:
            raise BudgetExceededError("max_members", b.max_members, len(infos), operation="metadata-office")
        unsafe = [i.filename for i in infos if _is_unsafe_zip_path(i.filename)]
        if unsafe:
            raise TargetFailure("malformed", f"unsafe Zip-Slip member path in Office container: {unsafe[0]}", operation="metadata", path=path, format="zip")

        names = {i.filename: i for i in infos}
        meta_targets = [n for n in ("docProps/core.xml", "docProps/app.xml", "meta.xml") if n in names]
        if not meta_targets:
            raise TargetFailure("unsupported", "ZIP archive contains neither OOXML docProps nor ODF meta.xml", operation="metadata", path=path, format="zip")

        kind = "doc_odf" if "meta.xml" in meta_targets else "doc_ooxml"
        props: dict[str, str] = {}
        for mname in meta_targets:
            info = names[mname]
            if info.file_size > b.max_decompress_bytes:
                raise BudgetExceededError("max_decompress_bytes", b.max_decompress_bytes, info.file_size, operation="metadata-office")
            try:
                with zf.open(info, "r") as handle:
                    xml_bytes = handle.read(b.max_decompress_bytes + 1)
            except (zipfile.BadZipFile, zlib.error, RuntimeError, NotImplementedError, EOFError, ValueError) as exc:
                raise TargetFailure("malformed", f"corrupt or encrypted Office member {mname}: {exc}", operation="metadata", path=path, format="zip") from exc
            if len(xml_bytes) > b.max_decompress_bytes:
                raise BudgetExceededError("max_decompress_bytes", b.max_decompress_bytes, len(xml_bytes), operation="metadata-office")
            root = _safe_parse_xml(xml_bytes, operation="metadata-office")
            for el in root.iter():
                tag = el.tag.rsplit("}", 1)[-1]
                val = (el.text or "").strip()
                if val and tag in ("creator", "lastModifiedBy", "title", "subject", "description", "keywords", "created", "modified", "revision", "Application", "AppVersion", "Company", "Manager", "generator", "initial-creator", "creation-date", "date"):
                    props[tag] = val[:512]
        return kind, {"properties": props, "metadata_files": meta_targets}


def inspect_media_or_doc_metadata(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Passively inspect JPEG, PNG, PDF, or OOXML/ODF document metadata without execution."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="metadata")
    gps: dict[str, Any] | None = None
    meta: dict[str, Any] = {}

    if raw.startswith(b"\xff\xd8\xff"):
        kind, summary, mime = "media_jpeg", "JPEG EXIF/XMP Metadata", "image/jpeg"
        meta, gps = _parse_jpeg_metadata(raw, b.max_records)
    elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
        kind, summary, mime = "media_png", "PNG Text/XMP Metadata", "image/png"
        meta = _parse_png_metadata(raw, b)
    elif raw.startswith(b"%PDF-"):
        kind, summary, mime = "doc_pdf", "PDF Document Info/XMP Metadata", "application/pdf"
        meta = _parse_pdf_metadata(raw)
    elif raw.startswith(b"PK\x03\x04"):
        kind, meta = _parse_office_zip_metadata(p, b)
        summary = "ODF Document Metadata" if kind == "doc_odf" else "OOXML Office Document Metadata"
        mime = "application/zip"
    else:
        raise TargetFailure("unrecognized", "expected JPEG, PNG, PDF, OOXML, or ODF header", operation="metadata", path=p)

    facets: dict[str, dict[str, Any]] = {
        "document_metadata": make_facet("document_metadata", meta, coverage=CoverageDeclaration.complete(scope="metadata"), item_count=len(meta))
    }
    sigs: list[dict[str, Any]] = [make_signature("metadata_kind", kind, {})]
    if gps is not None:
        facets["gps_coordinates"] = make_facet("gps_coordinates", gps, coverage=CoverageDeclaration.complete(scope="metadata"), item_count=1)
        sigs.append(make_signature("gps_fix", f"{gps['latitude']},{gps['longitude']}", gps))
    elif kind == "media_jpeg":
        facets["gps_coordinates"] = make_facet("gps_coordinates", {}, coverage=CoverageDeclaration.complete(scope="metadata"), item_count=0)

    artifact = make_artifact(str(p), sha256_hex(raw), len(raw), kind, summary, mime_type=mime)
    return build_envelope(
        artifact=artifact,
        facets=facets,
        signatures=sigs,
        tool="media_doc_metadata",
        plugin=PLUGIN,
        source_provenance=make_source_provenance(source_mode="offline_capture"),
        budgets=b,
    )
