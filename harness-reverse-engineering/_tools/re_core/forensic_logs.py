"""Passive Phase 11 forensic log, packet capture & NTFS metadata orchestrator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ._log_audit_unix import inspect_audit_log_bytes
from ._log_evtx import inspect_evtx_bytes
from ._log_ntfs import inspect_ntfs_bytes
from ._log_pcap import inspect_pcap_bytes
from .envelope import build_envelope, make_artifact
from .io_guard import Budgets, bounded_read_bytes, sanitize_path, sha256_file


def _wrap(path: Path, raw: bytes, kind: str, summary: str, facets: list[dict[str, Any]], sigs: list[dict[str, Any]], tool: str, budgets: Budgets) -> dict[str, Any]:
    digest = sha256_file(path, max_bytes=budgets.max_bytes, operation=tool)
    art = make_artifact(sanitize_path(path), digest, len(raw), kind, summary)
    return build_envelope(artifact=art, facets={f["name"]: f for f in facets}, signatures=sigs, tool=tool, budgets=budgets)


def inspect_evtx(
    path: str | Path,
    *,
    offset: int = 0,
    limit: int | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="evtx")
    kind, summary, facets, sigs = inspect_evtx_bytes(raw, max_records=b.max_records, offset=offset, limit=limit)
    return _wrap(p, raw, kind, summary, facets, sigs, "forensic_logs.evtx", b)


def inspect_pcap(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="pcap")
    kind, summary, facets, sigs = inspect_pcap_bytes(raw, max_records=b.max_records)
    return _wrap(p, raw, kind, summary, facets, sigs, "forensic_logs.pcap", b)


def inspect_ntfs_metadata(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="ntfs")
    kind, summary, facets, sigs = inspect_ntfs_bytes(raw, max_records=b.max_records)
    return _wrap(p, raw, kind, summary, facets, sigs, "forensic_logs.ntfs", b)


def inspect_audit_log(
    path: str | Path,
    *,
    fmt: str = "auto",
    offset: int = 0,
    limit: int = 200,
    profile: str = "glibc-time32",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Inspect Kubernetes audit JSONL, systemd journal, Linux auditd, or utmp/wtmp/btmp logs."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="audit_log")
    kind, summary, facets, sigs = inspect_audit_log_bytes(
        raw,
        fmt=fmt,
        offset=offset,
        limit=min(limit, b.max_records),
        profile=profile,
        max_line_bytes=b.max_member_bytes,
    )
    return _wrap(p, raw, kind, summary, facets, sigs, "forensic_logs.audit_log", b)
