"""Portal-Hub 7-verb workspace connection fabric: probe, discover, bind, adapt, verify, serve, health."""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from typing import Any

from .io_guard import TargetFailure, bounded_read_json, canonical_json, sha256_hex, utc_now_iso

CONNECTIONS_SCHEMA = "portal_core.connections/1"
_CONN_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_VALID_KINDS = frozenset({"sqlite", "json", "jsonl", "csv", "file", "directory"})
_SCAN_EXT_KIND = {
    ".db": "sqlite",
    ".sqlite": "sqlite",
    ".sqlite3": "sqlite",
    ".json": "json",
    ".jsonl": "jsonl",
    ".csv": "csv",
}


_TEXT_EXTS = frozenset({".json", ".jsonl", ".csv", ".tsv", ".txt", ".md", ".py", ".yaml", ".yml", ".har", ".dialog"})


def _file_sha256(path: Path) -> str:
    raw = path.read_bytes()
    if path.suffix.lower() in _TEXT_EXTS:
        raw = raw.replace(b"\r\n", b"\n")
    return sha256_hex(raw)


def _resolve_root(workspace_root: str | Path) -> Path:
    return Path(os.path.realpath(str(workspace_root)))


def _real_path(path: Path) -> Path:
    return Path(os.path.realpath(str(path)))


def _confine(root: Path, raw_path: str | Path, *, operation: str) -> Path:
    candidate = Path(raw_path)
    joined = candidate if candidate.is_absolute() else (root / candidate)
    resolved = _real_path(joined)
    real_root = _real_path(root)
    if not resolved.is_relative_to(real_root):
        raise TargetFailure(
            "access",
            f"Path escapes workspace root {real_root}: {raw_path}",
            operation=operation,
        )
    return resolved


def _roots_from_doc(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for item in doc.get("roots") or []:
        if isinstance(item, dict) and item.get("root_id") and item.get("path"):
            out[str(item["root_id"])] = item
    return out


def _confine_with_roots(
    root: Path,
    raw_path: str | Path,
    *,
    roots_map: dict[str, dict[str, Any]] | None = None,
    root_id: str | None = None,
    operation: str,
) -> tuple[Path, str | None, Path]:
    if root_id is not None:
        if not roots_map or root_id not in roots_map:
            raise TargetFailure("not_found", f"Declared external root not found: {root_id}", operation=operation)
        ext_base = _real_path(Path(str(roots_map[root_id]["path"])))
        cand = Path(raw_path)
        resolved = _real_path(cand if cand.is_absolute() else (ext_base / cand))
        if not resolved.is_relative_to(ext_base):
            raise TargetFailure("access", f"Path escapes declared root {root_id!r}: {raw_path}", operation=operation)
        return resolved, root_id, ext_base

    cand = Path(raw_path)
    resolved = _real_path(cand if cand.is_absolute() else (root / cand))
    real_root = _real_path(root)
    if resolved.is_relative_to(real_root):
        return resolved, None, real_root
    if roots_map:
        for rid, rmeta in sorted(roots_map.items()):
            ext_base = _real_path(Path(str(rmeta["path"])))
            if resolved.is_relative_to(ext_base):
                return resolved, rid, ext_base
    raise TargetFailure(
        "access",
        f"Path escapes workspace root {real_root} and declared external roots: {raw_path}",
        operation=operation,
    )


def _registry_file(root: Path, registry_path: str | Path | None) -> Path:
    if registry_path is None:
        return root / "connections.json"
    return _confine(root, registry_path, operation="connections_registry")


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".conn_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_name, str(path))
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _normalize_name(name_or_ref: str, *, operation: str) -> str:
    raw = str(name_or_ref or "").strip()
    if raw.startswith("conn:"):
        raw = raw[len("conn:") :]
    if not _CONN_NAME_RE.fullmatch(raw):
        raise TargetFailure(
            "selection",
            f"Invalid connection name {name_or_ref!r}; expected conn:<slug> or [a-z0-9_-]+",
            operation=operation,
        )
    return raw


def load_connections(
    workspace_root: str | Path,
    *,
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Load workspace ``connections.json`` (or return empty structure if absent)."""
    root = _resolve_root(workspace_root)
    reg = _registry_file(root, registry_path)
    if not reg.is_file():
        return {"schema": CONNECTIONS_SCHEMA, "connection_count": 0, "connections": []}
    data = bounded_read_json(reg)
    if not isinstance(data, dict) or data.get("schema") != CONNECTIONS_SCHEMA:
        raise TargetFailure("malformed", f"Invalid connections schema in {reg}", operation="load_connections")
    conns = data.get("connections")
    if not isinstance(conns, list):
        raise TargetFailure("malformed", f"connections must be a list in {reg}", operation="load_connections")
    return data


def resolve_connection_ref(
    workspace_root: str | Path,
    name_or_ref: str,
    *,
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Resolve ``conn:<name>`` (or ``<name>``) to its confined connection record and resolved path."""
    root = _resolve_root(workspace_root)
    name = _normalize_name(name_or_ref, operation="resolve_connection_ref")
    doc = load_connections(root, registry_path=registry_path)
    roots_map = _roots_from_doc(doc)
    for entry in doc.get("connections") or []:
        if isinstance(entry, dict) and entry.get("name") == name:
            rel_path = str(entry.get("path") or "").strip()
            if not rel_path:
                raise TargetFailure("malformed", f"Connection {name!r} missing 'path'", operation="resolve_connection_ref")
            rid = str(entry["root_id"]) if entry.get("root_id") else None
            resolved, matched_rid, _ = _confine_with_roots(
                root,
                rel_path,
                roots_map=roots_map,
                root_id=rid,
                operation="resolve_connection_ref",
            )
            return {**entry, "ref": f"conn:{name}", "root_id": matched_rid, "resolved_path": str(resolved)}
    raise TargetFailure("not_found", f"Connection not registered: conn:{name}", operation="resolve_connection_ref")


def bind_root(
    workspace_root: str | Path,
    *,
    root_id: str,
    root_path: str | Path,
    read_only: bool = True,
    max_files: int = 500,
    max_bytes: int = 10 * 1024 * 1024,
    description: str = "",
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Declare a bounded external root directory under ``connections.json`` for in-place reads."""
    ws_root = _resolve_root(workspace_root)
    norm_rid = _normalize_name(root_id, operation="bind_root")
    target = _real_path(Path(root_path))
    if not target.is_dir():
        raise TargetFailure("not_found", f"External root directory does not exist: {root_path}", operation="bind_root")
    if max_files <= 0 or max_bytes <= 0:
        raise TargetFailure("selection", "max_files and max_bytes must be positive", operation="bind_root")

    reg = _registry_file(ws_root, registry_path)
    doc = load_connections(ws_root, registry_path=reg)
    roots = [r for r in (doc.get("roots") or []) if isinstance(r, dict) and r.get("root_id") != norm_rid]
    root_entry = {
        "root_id": norm_rid,
        "path": str(target),
        "read_only": bool(read_only),
        "max_files": int(max_files),
        "max_bytes": int(max_bytes),
        "description": description.strip(),
        "bound_at_utc": utc_now_iso(),
    }
    roots.append(root_entry)
    roots.sort(key=lambda item: str(item.get("root_id") or ""))
    conns = list(doc.get("connections") or [])
    updated = {
        "schema": CONNECTIONS_SCHEMA,
        "root_count": len(roots),
        "connection_count": len(conns),
        "updated_at_utc": utc_now_iso(),
        "roots": roots,
        "connections": conns,
    }
    _atomic_write_json(reg, updated)
    return {"schema": "portal_core.bind_root/1", "bound": True, "root": root_entry, "registry_path": str(reg)}


def probe_connection(
    workspace_root: str | Path,
    target_path: str | Path,
    *,
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Probe a workspace or declared-root file, SQLite database, or directory without mutating state."""
    root = _resolve_root(workspace_root)
    doc = load_connections(root, registry_path=registry_path)
    resolved, matched_rid, base_dir = _confine_with_roots(
        root,
        target_path,
        roots_map=_roots_from_doc(doc),
        operation="probe",
    )
    if not resolved.exists():
        raise TargetFailure("not_found", f"Target does not exist: {target_path}", operation="probe")
    rel = resolved.relative_to(base_dir).as_posix() if resolved != base_dir else "."
    if resolved.is_dir():
        children = sorted(p.name for p in resolved.iterdir())[:50]
        return {
            "schema": "portal_core.probe/1",
            "root_id": matched_rid,
            "path": rel,
            "kind": "directory",
            "entry_count": len(children),
            "sample_entries": children[:10],
        }
    raw = resolved.read_bytes()
    digest = _file_sha256(resolved)
    kind = _SCAN_EXT_KIND.get(resolved.suffix.lower(), "file")
    meta: dict[str, Any] = {}
    if kind == "sqlite":
        conn = sqlite3.connect(f"file:{resolved}?mode=ro", uri=True)
        try:
            tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()]
            meta["tables"] = tables
        finally:
            conn.close()
    elif kind == "json":
        parsed = json.loads(raw.decode("utf-8"))
        if isinstance(parsed, dict):
            meta["top_keys"] = sorted(parsed.keys())[:20]
        elif isinstance(parsed, list):
            meta["row_count"] = len(parsed)
    elif kind == "csv":
        with resolved.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader, [])
            meta["columns"] = header
    return {
        "schema": "portal_core.probe/1",
        "root_id": matched_rid,
        "path": rel,
        "kind": kind,
        "size_bytes": len(raw),
        "sha256": digest,
        "metadata": meta,
    }


def discover_connections(
    workspace_root: str | Path,
    *,
    scan_dir: str | Path = ".",
    max_items: int = 50,
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Discover candidate file/SQLite/table sources under a workspace or declared-root directory."""
    root = _resolve_root(workspace_root)
    doc = load_connections(root, registry_path=registry_path)
    base, matched_rid, base_dir = _confine_with_roots(
        root,
        scan_dir,
        roots_map=_roots_from_doc(doc),
        operation="discover",
    )
    if not base.is_dir():
        raise TargetFailure("not_found", f"Scan directory not found: {scan_dir}", operation="discover")
    found: list[dict[str, Any]] = []
    skip_dirs = {".git", "__pycache__", ".venv", "node_modules", ".compose_runs", ".compose_state"}
    for p in sorted(base.rglob("*")):
        if any(part in skip_dirs for part in p.parts):
            continue
        if not p.is_file():
            continue
        kind = _SCAN_EXT_KIND.get(p.suffix.lower())
        if kind is None:
            continue
        rel = p.relative_to(base_dir).as_posix()
        found.append({"root_id": matched_rid, "path": rel, "kind": kind, "size_bytes": p.stat().st_size})
        if len(found) >= max_items:
            break
    return {
        "schema": "portal_core.discover/1",
        "root_id": matched_rid,
        "scan_dir": base.relative_to(base_dir).as_posix() if base != base_dir else ".",
        "discovered_count": len(found),
        "candidates": found,
    }


def bind_connection(
    workspace_root: str | Path,
    *,
    name: str,
    target_path: str | Path,
    kind: str | None = None,
    description: str = "",
    root_id: str | None = None,
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Bind a named ``conn:<name>`` entry into workspace ``connections.json``."""
    root = _resolve_root(workspace_root)
    norm_name = _normalize_name(name, operation="bind")
    reg = _registry_file(root, registry_path)
    doc = load_connections(root, registry_path=reg)
    roots_map = _roots_from_doc(doc)
    resolved, matched_rid, base_dir = _confine_with_roots(
        root,
        target_path,
        roots_map=roots_map,
        root_id=root_id,
        operation="bind",
    )
    if not resolved.exists():
        raise TargetFailure("not_found", f"Target path does not exist: {target_path}", operation="bind")
    inferred_kind = kind or ("directory" if resolved.is_dir() else _SCAN_EXT_KIND.get(resolved.suffix.lower(), "file"))
    if inferred_kind not in _VALID_KINDS:
        raise TargetFailure("selection", f"Unsupported connection kind {inferred_kind!r}", operation="bind")

    rel = resolved.relative_to(base_dir).as_posix() if resolved != base_dir else "."
    file_sha = _file_sha256(resolved) if resolved.is_file() else None
    conns = [c for c in (doc.get("connections") or []) if isinstance(c, dict) and c.get("name") != norm_name]
    entry: dict[str, Any] = {
        "name": norm_name,
        "ref": f"conn:{norm_name}",
        "kind": inferred_kind,
        "root_id": matched_rid,
        "path": rel,
        "read_only": True,
        "description": description.strip(),
        "expected_sha256": file_sha,
        "bound_at_utc": utc_now_iso(),
    }
    conns.append(entry)
    conns.sort(key=lambda item: str(item.get("name") or ""))
    roots = list(doc.get("roots") or [])
    updated = {
        "schema": CONNECTIONS_SCHEMA,
        "root_count": len(roots),
        "connection_count": len(conns),
        "updated_at_utc": utc_now_iso(),
        "roots": roots,
        "connections": conns,
    }
    _atomic_write_json(reg, updated)
    return {"schema": "portal_core.bind/1", "bound": True, "connection": entry, "registry_path": str(reg)}


def verify_connection(
    workspace_root: str | Path,
    name_or_ref: str,
    *,
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Verify existence, workspace confinement, and SHA-256 digest of a bound connection."""
    root = _resolve_root(workspace_root)
    entry = resolve_connection_ref(root, name_or_ref, registry_path=registry_path)
    resolved = Path(entry["resolved_path"])
    if not resolved.exists():
        raise TargetFailure("not_found", f"Bound target missing on disk: {entry['path']}", operation="verify")
    actual_sha = _file_sha256(resolved) if resolved.is_file() else None
    expected_sha = entry.get("expected_sha256")
    if expected_sha and actual_sha != expected_sha:
        raise TargetFailure(
            "integrity",
            f"SHA-256 mismatch for {entry['ref']}: expected {expected_sha}, got {actual_sha}",
            operation="verify",
        )
    return {
        "schema": "portal_core.verify/1",
        "verified": True,
        "ref": entry["ref"],
        "kind": entry["kind"],
        "path": entry["path"],
        "sha256": actual_sha,
    }


def _read_records_from_target(
    resolved: Path,
    kind: str,
    *,
    limit: int,
    root_label: str = "workspace",
    max_file_bytes: int = 256 * 1024,
) -> list[dict[str, Any]]:
    if kind == "directory" or resolved.is_dir():
        skip_dirs = {".git", "__pycache__", ".venv", "node_modules"}
        out: list[dict[str, Any]] = []
        for fp in sorted(resolved.rglob("*")):
            if any(part in skip_dirs for part in fp.parts) or not fp.is_file():
                continue
            rel = fp.relative_to(resolved).as_posix()
            raw = fp.read_bytes()
            digest = _file_sha256(fp)
            if len(raw) <= max_file_bytes and fp.suffix.lower() in _TEXT_EXTS:
                content: str | None = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
                enc = "utf-8"
            else:
                content = None
                enc = "binary_sha256_only"
            out.append({
                "root": root_label,
                "rel_path": rel,
                "size_bytes": len(raw),
                "sha256": digest,
                "content_encoding": enc,
                "content": content,
            })
            if len(out) >= max(1, limit):
                break
        return out
    if kind == "sqlite":
        conn = sqlite3.connect(f"file:{resolved}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()]
            if not tables:
                return []
            tbl = tables[0]
            rows = conn.execute(f'SELECT * FROM "{tbl}" LIMIT ?', (max(1, limit),)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
    if kind == "csv":
        with resolved.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            out: list[dict[str, Any]] = []
            for idx, row in enumerate(reader):
                if idx >= limit:
                    break
                out.append(dict(row))
            return out
    if kind == "jsonl":
        out = []
        for idx, line in enumerate(resolved.read_text(encoding="utf-8").splitlines()):
            if idx >= limit:
                break
            if line.strip():
                obj = json.loads(line)
                out.append(obj if isinstance(obj, dict) else {"value": obj})
        return out
    if kind == "json":
        parsed = bounded_read_json(resolved)
        if isinstance(parsed, list):
            return [x if isinstance(x, dict) else {"value": x} for x in parsed[:limit]]
        if isinstance(parsed, dict):
            if isinstance(parsed.get("records"), list):
                return [x if isinstance(x, dict) else {"value": x} for x in parsed["records"][:limit]]
            return [parsed]
    return [{"path": resolved.name, "size_bytes": resolved.stat().st_size if resolved.is_file() else 0}]


def adapt_connection(
    workspace_root: str | Path,
    name_or_ref: str,
    *,
    output_port: str = "records/1",
    registry_path: str | Path | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Adapt a verified bound connection into ``records/1``, ``json/any``, or ``kg_triples/1``."""
    root = _resolve_root(workspace_root)
    ver = verify_connection(root, name_or_ref, registry_path=registry_path)
    entry = resolve_connection_ref(root, name_or_ref, registry_path=registry_path)
    resolved = Path(entry["resolved_path"])
    if output_port not in {"records/1", "json/any", "kg_triples/1"}:
        raise TargetFailure("selection", f"Unsupported output_port {output_port!r}", operation="adapt")
    records = _read_records_from_target(
        resolved,
        str(entry["kind"]),
        limit=limit,
        root_label=str(entry.get("root_id") or "workspace"),
    )
    if output_port == "kg_triples/1":
        triples = [
            {
                "subject": entry["ref"],
                "predicate": "bound_to_path",
                "object": entry["path"],
                "provenance": f"sha256:{ver['sha256'] or 'dir'}",
                "confidence": 0.9,
            }
        ]
        return {
            "schema": "portal_core.kg_triples/1",
            "ref": entry["ref"],
            "triple_count": len(triples),
            "triples": triples,
        }
    return {
        "schema": "portal_core.records/1" if output_port == "records/1" else "portal_core.json/1",
        "ref": entry["ref"],
        "kind": entry["kind"],
        "path": entry["path"],
        "sha256": ver["sha256"],
        "record_count": len(records),
        "records": records,
    }


def serve_connection(
    workspace_root: str | Path,
    name_or_ref: str,
    *,
    query: str | None = None,
    registry_path: str | Path | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Serve bounded read-only data from a verified workspace connection."""
    root = _resolve_root(workspace_root)
    ver = verify_connection(root, name_or_ref, registry_path=registry_path)
    entry = resolve_connection_ref(root, name_or_ref, registry_path=registry_path)
    resolved = Path(entry["resolved_path"])
    if query and entry["kind"] == "sqlite":
        sql = query.strip()
        head = sql.split(None, 1)[0].upper() if sql else ""
        if head not in {"SELECT", "WITH", "PRAGMA"}:
            raise TargetFailure("access", "Only read-only SELECT/WITH/PRAGMA SQL queries are allowed", operation="serve")
        conn = sqlite3.connect(f"file:{resolved}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            rows = [dict(r) for r in conn.execute(sql).fetchmany(max(1, limit))]
        finally:
            conn.close()
        return {
            "schema": "portal_core.serve/1",
            "ref": entry["ref"],
            "sha256": ver["sha256"],
            "row_count": len(rows),
            "rows": rows,
        }
    adapted = adapt_connection(root, name_or_ref, output_port="records/1", registry_path=registry_path, limit=limit)
    return {
        "schema": "portal_core.serve/1",
        "ref": entry["ref"],
        "sha256": ver["sha256"],
        "row_count": adapted["record_count"],
        "rows": adapted["records"],
    }


def connections_health(
    workspace_root: str | Path,
    *,
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Verify every registered connection in ``connections.json`` and report aggregate health."""
    root = _resolve_root(workspace_root)
    doc = load_connections(root, registry_path=registry_path)
    results: list[dict[str, Any]] = []
    all_ok = True
    for entry in doc.get("connections") or []:
        name = str(entry.get("name") or "")
        try:
            res = verify_connection(root, name, registry_path=registry_path)
            results.append({"ref": res["ref"], "healthy": True, "path": res["path"], "sha256": res["sha256"]})
        except TargetFailure as exc:
            all_ok = False
            results.append({"ref": f"conn:{name}", "healthy": False, "error": str(exc), "failure_kind": exc.failure_kind})
    return {
        "schema": "portal_core.connections_health/1",
        "healthy": all_ok,
        "connection_count": len(results),
        "digest": sha256_hex(canonical_json(results)),
        "results": results,
    }
