"""Passive offline Linux/Kubernetes audit & system log readers (K8s audit JSONL, auditd, systemd journal, utmp/wtmp)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import re
import struct
from typing import Any
import uuid

from ._pkg_archives import _EXPOSURE_RULES, _redact
from .envelope import CoverageDeclaration, make_facet, make_signature
from .io_guard import TargetFailure

_K8S_STAGES = frozenset({"RequestReceived", "ResponseStarted", "ResponseComplete", "Panic"})
_AUDITD_LINE_RE = re.compile(r"^type=(\S+)\s+msg=audit\(([^:)]+):(\d+)\):\s*(.*)$")
_AUDITD_PROCTITLE_RE = re.compile(r"\bproctitle=([0-9A-Fa-f]+)\b")
_JOURNAL_MAGIC = b"LPKSHHRH"
_JOURNAL_OBJ_TYPES = {
    0: "unused",
    1: "data",
    2: "field",
    3: "entry",
    4: "data-hash-table",
    5: "field-hash-table",
    6: "entry-array",
    7: "tag",
}
_UTMP_TYPES = {
    0: "EMPTY",
    1: "RUN_LVL",
    2: "BOOT_TIME",
    3: "NEW_TIME",
    4: "OLD_TIME",
    5: "INIT_PROCESS",
    6: "LOGIN_PROCESS",
    7: "USER_PROCESS",
    8: "DEAD_PROCESS",
    9: "ACCOUNTING",
}


def _scrub(text: str) -> str:
    raw = text.encode("utf-8", errors="replace")
    for rule_id, rx in _EXPOSURE_RULES:
        raw = rx.sub(lambda m: f"[REDACTED:{rule_id}:{_redact(m.group(0))}]".encode("utf-8"), raw)
    return raw.decode("utf-8", errors="replace")


def has_systemd_journal_magic(data: bytes) -> bool:
    return len(data) >= 208 and data[:8] == _JOURNAL_MAGIC


def has_k8s_audit_header(data: bytes) -> bool:
    head = data[:65536].lstrip(b"\xef\xbb\xbf \t\r\n")
    if not head.startswith(b"{"):
        return False
    first_nl = head.find(b"\n")
    first_line = head[:first_nl] if first_nl >= 0 else head
    try:
        obj = json.loads(first_line.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    return isinstance(obj, dict) and isinstance(obj.get("auditID"), str) and obj.get("stage") in _K8S_STAGES


def has_auditd_header(data: bytes) -> bool:
    head = data[:8192].lstrip()
    if not head.startswith(b"type="):
        return False
    first_ln = head.splitlines()[0].decode("utf-8", errors="replace")
    return _AUDITD_LINE_RE.match(first_ln) is not None


def _inspect_k8s_audit(data: bytes, *, offset: int, limit: int, max_line_bytes: int) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    text = data.lstrip(b"\xef\xbb\xbf")
    lines = text.splitlines()
    stage_counts: dict[str, int] = {}
    verb_counts: dict[str, int] = {}
    grouped: dict[str, dict[str, Any]] = {}
    malformed = 0
    oversized = 0
    event_count = 0

    for idx, raw_ln in enumerate(lines, start=1):
        if not raw_ln.strip():
            continue
        if len(raw_ln) > max_line_bytes:
            oversized += 1
            continue
        try:
            obj = json.loads(raw_ln.decode("utf-8", errors="strict"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            malformed += 1
            continue
        if not isinstance(obj, dict) or not isinstance(obj.get("auditID"), str):
            malformed += 1
            continue
        event_count += 1
        stage = str(obj.get("stage") or "unknown")
        verb = str(obj.get("verb") or "unknown")
        stage_counts[stage] = stage_counts.get(stage, 0) + 1
        verb_counts[verb] = verb_counts.get(verb, 0) + 1

        aid = obj["auditID"]
        rec = grouped.get(aid)
        if rec is None:
            user_obj = obj.get("user") if isinstance(obj.get("user"), dict) else {}
            ref_obj = obj.get("objectRef") if isinstance(obj.get("objectRef"), dict) else {}
            resp_obj = obj.get("responseStatus") if isinstance(obj.get("responseStatus"), dict) else {}
            rec = {
                "audit_id": aid,
                "verb": verb,
                "request_uri": _scrub(str(obj.get("requestURI") or "")),
                "username": user_obj.get("username"),
                "resource": ref_obj.get("resource"),
                "namespace": ref_obj.get("namespace"),
                "response_code": resp_obj.get("code"),
                "stages": [],
            }
            grouped[aid] = rec
        rec["stages"].append({"stage": stage, "line": idx, "timestamp": obj.get("stageTimestamp")})

    if event_count == 0:
        raise TargetFailure("unrecognized", "No valid Kubernetes auditID JSONL records found", format="k8s-audit")

    all_requests = list(grouped.values())
    paged = all_requests[offset : offset + limit]
    next_off = (offset + len(paged)) if (offset + len(paged)) < len(all_requests) else None
    page = {"offset": offset, "limit": limit, "returned": len(paged), "total": len(all_requests), "next_offset": next_off}
    cov = CoverageDeclaration(scope="container-entries", status="unknown", truncated=False, omitted_count=0)
    summary = {
        "line_count": len(lines),
        "event_count": event_count,
        "unique_audit_ids": len(all_requests),
        "malformed_line_count": malformed,
        "oversized_line_count": oversized,
        "stage_counts": stage_counts,
        "verb_counts": verb_counts,
        "page": page,
    }
    facets = [
        make_facet("k8s_audit_summary", summary, coverage=cov),
        make_facet("k8s_audit_requests", paged, coverage=cov, item_count=len(paged)),
    ]
    return "kubernetes-audit-log", f"K8s audit log ({event_count} events, {len(all_requests)} auditIDs)", facets, [make_signature("format", "k8s_audit", {"events": event_count})]


def _inspect_systemd_journal(data: bytes, *, offset: int, limit: int) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    if len(data) < 208 or data[:8] != _JOURNAL_MAGIC:
        raise TargetFailure("unrecognized", "Missing systemd journal LPKSHHRH header", format="systemd-journal")
    compat_flags, incompat_flags = struct.unpack_from("<II", data, 8)
    state = data[16]
    file_id = str(uuid.UUID(bytes=data[24:40]))
    machine_id = str(uuid.UUID(bytes=data[40:56]))
    header_sz, arena_sz = struct.unpack_from("<QQ", data, 88)
    tail_obj_off = struct.unpack_from("<Q", data, 136)[0]
    if header_sz < 208 or header_sz > len(data):
        raise TargetFailure("malformed", f"Invalid systemd journal header_size {header_sz}", format="systemd-journal", offset=88)

    arena_end = min(len(data), header_sz + arena_sz) if arena_sz > 0 else len(data)
    pos = header_sz
    type_counts: dict[str, int] = {}
    objects: list[dict[str, Any]] = []
    total_objs = 0
    truncated_obj = False

    while pos + 16 <= arena_end:
        otype = data[pos]
        oflags = data[pos + 1]
        osize = struct.unpack_from("<Q", data, pos + 8)[0]
        if osize < 16 or pos + osize > arena_end:
            truncated_obj = True
            break
        tname = _JOURNAL_OBJ_TYPES.get(otype, f"type_{otype}")
        type_counts[tname] = type_counts.get(tname, 0) + 1
        if offset <= total_objs < offset + limit:
            objects.append({"offset": pos, "type": tname, "flags": f"0x{oflags:02x}", "size": osize})
        total_objs += 1
        pos = (pos + osize + 7) & ~7

    next_off = (offset + len(objects)) if (offset + len(objects)) < total_objs else None
    page = {"offset": offset, "limit": limit, "returned": len(objects), "total": total_objs, "next_offset": next_off}
    cov = CoverageDeclaration.partial(scope="container-entries") if truncated_obj else CoverageDeclaration.complete(scope="container-entries")
    summary = {
        "state": {0: "offline", 1: "online", 2: "archived"}.get(state, f"state_{state}"),
        "compatible_flags": f"0x{compat_flags:08x}",
        "incompatible_flags": f"0x{incompat_flags:08x}",
        "file_id": file_id,
        "machine_id": machine_id,
        "header_size": header_sz,
        "arena_size": arena_sz,
        "tail_object_offset": tail_obj_off,
        "object_type_counts": type_counts,
        "total_objects": total_objs,
        "page": page,
    }
    facets = [
        make_facet("systemd_journal_header", summary, coverage=cov),
        make_facet("systemd_journal_objects", objects, coverage=cov, item_count=len(objects)),
    ]
    return "systemd-journal", f"systemd journal ({total_objs} objects)", facets, [make_signature("format", "systemd_journal", {"objects": total_objs})]


def _inspect_auditd(data: bytes, *, offset: int, limit: int) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    lines = data.decode("utf-8", errors="replace").splitlines()
    records: list[dict[str, Any]] = []
    type_counts: dict[str, int] = {}
    malformed = 0

    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        m = _AUDITD_LINE_RE.match(s)
        if not m:
            malformed += 1
            continue
        rtype, ts_str, serial, rest = m.group(1), m.group(2), int(m.group(3)), m.group(4)
        type_counts[rtype] = type_counts.get(rtype, 0) + 1
        proctitle: str | None = None
        pm = _AUDITD_PROCTITLE_RE.search(rest)
        if pm:
            try:
                raw_pt = bytes.fromhex(pm.group(1))
                proctitle = _scrub(raw_pt.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip())
            except ValueError:
                proctitle = None
        records.append({
            "type": rtype,
            "timestamp": ts_str,
            "serial": serial,
            "proctitle": proctitle,
            "body": _scrub(rest[:256]),
        })

    if not records:
        raise TargetFailure("unrecognized", "No Linux auditd lines matched type=... msg=audit(...)", format="auditd")

    paged = records[offset : offset + limit]
    next_off = (offset + len(paged)) if (offset + len(paged)) < len(records) else None
    page = {"offset": offset, "limit": limit, "returned": len(paged), "total": len(records), "next_offset": next_off}
    cov = CoverageDeclaration.partial(scope="container-entries") if malformed > 0 else CoverageDeclaration.complete(scope="container-entries")
    summary = {"total_records": len(records), "malformed_lines": malformed, "type_counts": type_counts, "page": page}
    facets = [
        make_facet("auditd_summary", summary, coverage=cov),
        make_facet("auditd_records", paged, coverage=cov, item_count=len(paged)),
    ]
    return "auditd-log", f"Linux auditd ({len(records)} records)", facets, [make_signature("format", "auditd", {"records": len(records)})]


def _inspect_utmp(data: bytes, *, offset: int, limit: int, profile: str) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    if profile not in ("glibc-time32", "glibc-time64"):
        raise TargetFailure("selection", f"Unsupported utmp profile {profile!r}; use glibc-time32 or glibc-time64", format="utmp")
    rec_size = 384 if profile == "glibc-time32" else 400
    if len(data) < rec_size:
        raise TargetFailure("truncated", f"utmp file shorter than one {rec_size}-byte {profile} record", format="utmp")

    trailing = len(data) % rec_size
    total_recs = len(data) // rec_size
    records: list[dict[str, Any]] = []
    for idx in range(offset, min(total_recs, offset + limit)):
        base = idx * rec_size
        rec = data[base : base + rec_size]
        ut_type, ut_pid = struct.unpack_from("<hi", rec, 0)[0], struct.unpack_from("<i", rec, 4)[0]
        ut_line = rec[8:40].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        ut_id = rec[40:44].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        ut_user = rec[44:76].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        ut_host = rec[76:332].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        e_term, e_exit = struct.unpack_from("<hh", rec, 332)
        if profile == "glibc-time32":
            ut_session, tv_sec, tv_usec = struct.unpack_from("<iii", rec, 336)
        else:
            ut_session, tv_sec, tv_usec = struct.unpack_from("<qqq", rec, 336)
        try:
            ts_iso = datetime.fromtimestamp(tv_sec, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if tv_sec > 0 else None
        except (OverflowError, OSError, ValueError):
            ts_iso = None
        records.append({
            "index": idx,
            "type": ut_type,
            "type_name": _UTMP_TYPES.get(ut_type, f"type_{ut_type}"),
            "pid": ut_pid,
            "line": ut_line,
            "id": ut_id,
            "user": ut_user,
            "host": ut_host,
            "exit": {"termination": e_term, "code": e_exit},
            "session": ut_session,
            "timestamp": ts_iso,
            "tv_usec": tv_usec,
        })

    next_off = (offset + len(records)) if (offset + len(records)) < total_recs else None
    page = {"offset": offset, "limit": limit, "returned": len(records), "total": total_recs, "next_offset": next_off}
    cov = CoverageDeclaration.partial(scope="container-entries") if trailing > 0 else CoverageDeclaration.complete(scope="container-entries")
    summary = {"profile": profile, "record_bytes": rec_size, "total_records": total_recs, "trailing_truncated_bytes": trailing, "page": page}
    facets = [
        make_facet("utmp_summary", summary, coverage=cov),
        make_facet("utmp_records", records, coverage=cov, item_count=len(records)),
    ]
    return "utmp-records", f"Linux {profile} utmp/wtmp ({total_recs} records)", facets, [make_signature("format", "utmp", {"records": total_recs})]


def inspect_audit_log_bytes(
    data: bytes,
    *,
    fmt: str = "auto",
    offset: int = 0,
    limit: int = 200,
    profile: str = "glibc-time32",
    max_line_bytes: int = 4 * 1024 * 1024,
) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Auto-detect or parse K8s audit JSONL, systemd journal, auditd logs, or utmp/wtmp/btmp records."""
    if offset < 0 or limit <= 0:
        raise TargetFailure("selection", "offset must be >= 0 and limit > 0", format="audit-log")
    eff_fmt = fmt
    if eff_fmt == "auto":
        if has_systemd_journal_magic(data):
            eff_fmt = "journal"
        elif has_k8s_audit_header(data):
            eff_fmt = "k8s"
        elif has_auditd_header(data):
            eff_fmt = "auditd"
        else:
            raise TargetFailure("unrecognized", "Expected K8s audit JSONL, auditd log, systemd journal, or specify --format utmp", format="audit-log")

    if eff_fmt == "k8s":
        return _inspect_k8s_audit(data, offset=offset, limit=limit, max_line_bytes=max_line_bytes)
    if eff_fmt == "journal":
        return _inspect_systemd_journal(data, offset=offset, limit=limit)
    if eff_fmt == "auditd":
        return _inspect_auditd(data, offset=offset, limit=limit)
    if eff_fmt == "utmp":
        return _inspect_utmp(data, offset=offset, limit=limit, profile=profile)
    raise TargetFailure("selection", f"Unsupported audit-log format {fmt!r}", format="audit-log")
