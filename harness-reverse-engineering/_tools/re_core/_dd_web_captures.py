"""Passive offline web capture parsers: Fiddler .saz, Playwright traces (.zip), and aioquic qlog."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit
import zipfile

from ._pkg_archives import _EXPOSURE_RULES, _redact, is_unsafe_archive_path, open_zip_inventory
from .envelope import CoverageDeclaration, make_facet, make_signature
from .io_guard import Budgets, TargetFailure

_SENSITIVE_HEADERS = frozenset({
    "authorization",
    "proxy-authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "x-auth-token",
    "x-access-token",
})
_SAZ_PAIR_RE = re.compile(r"^raw/([^/]+)_(c|s)\.txt$", re.IGNORECASE)


def _scrub_url_userinfo(url: str) -> str:
    try:
        parts = urlsplit(url)
        if parts.username is not None or parts.password is not None:
            host = parts.hostname or ""
            netloc = f"[REDACTED]@{host}" + (f":{parts.port}" if parts.port else "")
            return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    except ValueError:
        pass
    return url


def _scrub_text(text: str) -> str:
    raw = text.encode("utf-8", errors="replace")
    for rule_id, rx in _EXPOSURE_RULES:
        raw = rx.sub(lambda m: f"[REDACTED:{rule_id}:{_redact(m.group(0))}]".encode("utf-8"), raw)
    return raw.decode("utf-8", errors="replace")


def _parse_http_head(raw_bytes: bytes, *, is_response: bool) -> dict[str, Any]:
    text = raw_bytes[:65536].decode("latin-1", errors="replace")
    head, _sep, _body = text.partition("\r\n\r\n")
    if "\r\n\r\n" not in text:
        head, _sep, _body = text.partition("\n\n")
    lines = head.splitlines()
    first = lines[0].strip() if lines else ""
    headers: list[dict[str, str]] = []
    redacted_count = 0
    for ln in lines[1:65]:
        if ":" not in ln:
            continue
        k, _, v = ln.partition(":")
        k_clean = k.strip()
        if k_clean.lower() in _SENSITIVE_HEADERS:
            redacted_count += 1
            headers.append({"name": k_clean, "value": "[REDACTED]"})
        else:
            headers.append({"name": k_clean, "value": _scrub_text(v.strip())})

    if is_response:
        parts = first.split(" ", 2)
        status: int | None = None
        if len(parts) >= 2:
            try:
                status = int(parts[1])
            except ValueError:
                status = None
        return {"status": status, "reason": parts[2] if len(parts) >= 3 else None, "headers": headers, "redacted_headers": redacted_count}

    parts = first.split(" ", 2)
    method = parts[0].upper() if parts else "GET"
    target = _scrub_url_userinfo(parts[1]) if len(parts) >= 2 else "/"
    return {"method": method, "url": target, "headers": headers, "redacted_headers": redacted_count}


def _read_saz_sessions(path: Path, budgets: Budgets) -> tuple[list[dict[str, Any]], list[str], CoverageDeclaration | None]:
    zf, members, unsafe_paths, cov = open_zip_inventory(path, budgets, fmt="saz")
    grouped: dict[str, dict[str, str]] = {}
    for m in members:
        if m["unsafe_path"] or m["is_dir"]:
            continue
        match = _SAZ_PAIR_RE.match(m["name"])
        if match:
            sid, role = match.group(1), match.group(2).lower()
            grouped.setdefault(sid, {})[role] = m["name"]

    if not grouped:
        zf.close()
        raise TargetFailure("unrecognized", "Archive does not contain Fiddler SAZ raw/<id>_c.txt sessions", format="saz", path=path)

    sessions: list[dict[str, Any]] = []
    with zf:
        for sid in sorted(grouped):
            pair = grouped[sid]
            req_info: dict[str, Any] = {"method": "UNKNOWN", "url": "/", "headers": [], "redacted_headers": 0}
            resp_info: dict[str, Any] = {"status": None, "reason": None, "headers": [], "redacted_headers": 0}
            if "c" in pair:
                c_info = zf.getinfo(pair["c"])
                if c_info.file_size <= budgets.max_member_bytes:
                    with zf.open(c_info, "r") as fh:
                        req_info = _parse_http_head(fh.read(budgets.max_member_bytes), is_response=False)
            if "s" in pair:
                s_info = zf.getinfo(pair["s"])
                if s_info.file_size <= budgets.max_member_bytes:
                    with zf.open(s_info, "r") as fh:
                        resp_info = _parse_http_head(fh.read(budgets.max_member_bytes), is_response=True)
            sessions.append({
                "session_id": sid,
                "method": req_info["method"],
                "url": req_info["url"],
                "status": resp_info["status"],
                "request_headers": req_info["headers"],
                "response_headers": resp_info["headers"],
                "redacted_headers": req_info["redacted_headers"] + resp_info["redacted_headers"],
            })
    return sessions, unsafe_paths, cov


def saz_to_har_requests(path: Path, budgets: Budgets) -> dict[str, Any]:
    """Convert a Fiddler .saz archive into a HAR-like dictionary for api-diff reuse."""
    sessions, _unsafe, _cov = _read_saz_sessions(path, budgets)
    return {
        "log": {
            "version": "1.2",
            "entries": [
                {
                    "request": {"method": s["method"], "url": s["url"], "headers": s["request_headers"]},
                    "response": {"status": s["status"]},
                }
                for s in sessions
            ],
        }
    }


def _inspect_playwright_zip(path: Path, budgets: Budgets, *, offset: int, limit: int) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    zf, members, unsafe_paths, zip_cov = open_zip_inventory(path, budgets, fmt="playwright-trace")
    trace_members = [m["name"] for m in members if not m["unsafe_path"] and m["name"].endswith((".trace", ".network"))]
    if not trace_members:
        zf.close()
        raise TargetFailure("unrecognized", "ZIP does not contain Playwright .trace or .network NDJSON streams", format="playwright-trace", path=path)

    events: list[dict[str, Any]] = []
    diagnostics: list[str] = []
    streams: list[dict[str, Any]] = []
    total_events = 0
    malformed_lines = 0

    with zf:
        for mname in sorted(trace_members):
            info = zf.getinfo(mname)
            if info.file_size > budgets.max_member_bytes:
                diagnostics.append(f"Skipped oversized trace member {mname} ({info.file_size}B > {budgets.max_member_bytes}B)")
                continue
            with zf.open(info, "r") as fh:
                blob = fh.read(budgets.max_member_bytes + 1)
            if len(blob) > budgets.max_member_bytes:
                diagnostics.append(f"Trace member {mname} exceeded max_member_bytes")
                continue

            stream_version: int | None = None
            stream_events = 0
            for line_no, raw_ln in enumerate(blob.splitlines(), start=1):
                txt = raw_ln.strip()
                if not txt:
                    continue
                try:
                    obj = json.loads(txt.decode("utf-8", errors="strict"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    malformed_lines += 1
                    if len(diagnostics) < 16:
                        diagnostics.append(f"{mname}:{line_no}: malformed JSON record")
                    continue
                if not isinstance(obj, dict):
                    malformed_lines += 1
                    continue
                if obj.get("type") == "context-options":
                    ver = obj.get("version")
                    if isinstance(ver, int):
                        stream_version = ver
                stream_events += 1
                if offset <= total_events < offset + limit:
                    ev_rec: dict[str, Any] = {
                        "member": mname,
                        "line": line_no,
                        "type": obj.get("type"),
                        "method": obj.get("method"),
                        "class": obj.get("class"),
                        "title": obj.get("title"),
                    }
                    if isinstance(obj.get("url"), str):
                        ev_rec["url"] = _scrub_url_userinfo(obj["url"])
                    if isinstance(obj.get("text"), str):
                        ev_rec["text"] = _scrub_text(obj["text"][:256])
                    events.append({k: v for k, v in ev_rec.items() if v is not None})
                total_events += 1
            streams.append({"member": mname, "version": stream_version, "event_count": stream_events})

    next_off = (offset + len(events)) if (offset + len(events)) < total_events else None
    page = {"offset": offset, "limit": limit, "returned": len(events), "total": total_events, "next_offset": next_off}
    cov = CoverageDeclaration.partial(scope="container-entries") if (malformed_lines > 0 or zip_cov is not None or diagnostics) else CoverageDeclaration(scope="container-entries", status="unknown", truncated=False, omitted_count=0)
    summary = {
        "stream_count": len(streams),
        "total_events": total_events,
        "malformed_lines": malformed_lines,
        "unsafe_paths": unsafe_paths,
        "diagnostics": diagnostics,
        "page": page,
    }
    facets = [
        make_facet("playwright_summary", summary, coverage=cov),
        make_facet("playwright_streams", streams, item_count=len(streams)),
        make_facet("playwright_events", events, coverage=cov, item_count=len(events)),
    ]
    return "playwright-trace", f"Playwright trace ({len(streams)} streams, {total_events} events)", facets, [make_signature("format", "playwright_trace", {"events": total_events})]


def _inspect_qlog_bytes(raw: bytes, *, offset: int, limit: int) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    text = raw.decode("utf-8", errors="replace").strip()
    events: list[dict[str, Any]] = []
    qlog_ver: str | None = None
    qlog_fmt: str | None = None
    trace_count = 0
    total_events = 0
    malformed = 0

    if text.startswith("{"):
        try:
            doc = json.loads(text)
        except json.JSONDecodeError:
            doc = None
        if isinstance(doc, dict) and ("qlog_version" in doc or "traces" in doc):
            qlog_ver = doc.get("qlog_version")
            qlog_fmt = doc.get("qlog_format")
            traces = doc.get("traces") or []
            if isinstance(traces, list):
                trace_count = len(traces)
                for tr in traces:
                    if not isinstance(tr, dict):
                        continue
                    for ev in tr.get("events") or []:
                        if offset <= total_events < offset + limit:
                            events.append({"trace": tr.get("title"), "event": ev})
                        total_events += 1

    if qlog_ver is None and not events:
        for ln in text.splitlines():
            s = ln.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
            except json.JSONDecodeError:
                malformed += 1
                continue
            if not isinstance(obj, dict):
                continue
            if "qlog_version" in obj or "qlog_format" in obj:
                qlog_ver = obj.get("qlog_version") or qlog_ver
                qlog_fmt = obj.get("qlog_format") or qlog_fmt
                if "trace" in obj:
                    trace_count += 1
            elif "name" in obj or "time" in obj:
                if offset <= total_events < offset + limit:
                    events.append(obj)
                total_events += 1

    if qlog_ver is None and total_events == 0:
        raise TargetFailure("unrecognized", "File does not match aioquic qlog JSON or JSON-SEQ format", format="qlog")

    next_off = (offset + len(events)) if (offset + len(events)) < total_events else None
    page = {"offset": offset, "limit": limit, "returned": len(events), "total": total_events, "next_offset": next_off}
    cov = CoverageDeclaration.partial(scope="container-entries") if malformed > 0 else CoverageDeclaration(scope="container-entries", status="unknown", truncated=False, omitted_count=0)
    summary = {"qlog_version": qlog_ver, "qlog_format": qlog_fmt, "trace_count": trace_count, "total_events": total_events, "malformed_lines": malformed, "page": page}
    facets = [
        make_facet("qlog_summary", summary, coverage=cov),
        make_facet("qlog_events", events, coverage=cov, item_count=len(events)),
    ]
    return "qlog-capture", f"qlog ({qlog_ver or '?'}, {total_events} events)", facets, [make_signature("format", "qlog", {"events": total_events})]


def has_qlog_header(raw: bytes) -> bool:
    head = raw[:4096].lstrip()
    return head.startswith(b"{") and (b'"qlog_version"' in head or b'"qlog_format"' in head)


def inspect_web_capture_bytes(
    path: Path,
    raw: bytes,
    *,
    fmt: str = "auto",
    offset: int = 0,
    limit: int = 200,
    budgets: Budgets,
) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Inspect Fiddler .saz, Playwright trace .zip, or aioquic qlog offline with secret redaction."""
    if offset < 0 or limit <= 0:
        raise TargetFailure("selection", "offset must be >= 0 and limit > 0", format="web-capture")

    eff_fmt = fmt
    if eff_fmt == "auto":
        ext = path.suffix.lower()
        if ext == ".saz":
            eff_fmt = "saz"
        elif ext in (".qlog", ".sqlog") or has_qlog_header(raw):
            eff_fmt = "qlog"
        elif raw.startswith(b"PK\x03\x04"):
            with zipfile.ZipFile(path, "r") as zf:
                names = zf.namelist()[:200]
            if any(_SAZ_PAIR_RE.match(n) for n in names):
                eff_fmt = "saz"
            elif any(n.endswith((".trace", ".network")) for n in names):
                eff_fmt = "playwright"
            else:
                raise TargetFailure("unrecognized", "ZIP does not contain SAZ or Playwright trace entries", format="web-capture", path=path)
        else:
            raise TargetFailure("unrecognized", "Expected Fiddler .saz, Playwright trace .zip, or qlog file", format="web-capture", path=path)

    if eff_fmt == "saz":
        sessions, unsafe_paths, zip_cov = _read_saz_sessions(path, budgets)
        paged = sessions[offset : offset + limit]
        next_off = (offset + len(paged)) if (offset + len(paged)) < len(sessions) else None
        page = {"offset": offset, "limit": limit, "returned": len(paged), "total": len(sessions), "next_offset": next_off}
        cov = zip_cov or CoverageDeclaration(scope="container-entries", status="unknown", truncated=False, omitted_count=0)
        summary = {"session_count": len(sessions), "unsafe_paths": unsafe_paths, "page": page}
        facets = [
            make_facet("saz_summary", summary, coverage=cov),
            make_facet("saz_sessions", paged, coverage=cov, item_count=len(paged)),
        ]
        return "saz-capture", f"Fiddler SAZ ({len(sessions)} sessions)", facets, [make_signature("format", "saz", {"sessions": len(sessions)})]

    if eff_fmt == "playwright":
        return _inspect_playwright_zip(path, budgets, offset=offset, limit=limit)

    if eff_fmt == "qlog":
        return _inspect_qlog_bytes(raw, offset=offset, limit=limit)

    raise TargetFailure("selection", f"Unsupported capture format {fmt!r}; expected auto, saz, playwright, or qlog", format="web-capture")
