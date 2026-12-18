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


def _resolve_root(workspace_root: str | Path) -> Path:
    return Path(workspace_root).resolve()


def _confine(root: Path, raw_path: str | Path, *, operation: str) -> Path:
    candidate = Path(raw_path)
    resolved = (candidate if candidate.is_absolute() else (root / candidate)).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise TargetFailure(
            "access",
            f"Path escapes workspace root {root}: {raw_path}",
            operation=operation,
        ) from exc
    return resolved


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
    for entry in doc.get("connections") or []:
        if isinstance(entry, dict) and entry.get("name") == name:
            rel_path = str(entry.get("path") or "").strip()
            if not rel_path:
                raise TargetFailure("malformed", f"Connection {name!r} missing 'path'", operation="resolve_connection_ref")
            resolved = _confine(root, rel_path, operation="resolve_connection_ref")
            return {**entry, "ref": f"conn:{name}", "resolved_path": str(resolved)}
    raise TargetFailure("not_found", f"Connection not registered: conn:{name}", operation="resolve_connection_ref")


def probe_connection(workspace_root: str | Path, target_path: str | Path) -> dict[str, Any]:
    """Probe a workspace-confined file, SQLite database, or directory without mutating state."""
    root = _resolve_root(workspace_root)
    resolved = _confine(root, target_path, operation="probe")
    if not resolved.exists():
        raise TargetFailure("not_found", f"Target does not exist: {target_path}", operation="probe")
    rel = resolved.relative_to(root).as_posix()
    if resolved.is_dir():
        children = sorted(p.name for p in resolved.iterdir())[:50]
        return {
            "schema": "portal_core.probe/1",
            "path": rel,
            "kind": "directory",
            "entry_count": len(children),
            "sample_entries": children[:10],
        }
    raw = resolved.read_bytes()
    digest = sha256_hex(raw)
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
) -> dict[str, Any]:
    """Discover candidate file/SQLite/table sources under a workspace-confined directory."""
    root = _resolve_root(workspace_root)
    base = _confine(root, scan_dir, operation="discover")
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
        rel = p.relative_to(root).as_posix()
        found.append({"path": rel, "kind": kind, "size_bytes": p.stat().st_size})
        if len(found) >= max_items:
            break
    return {
        "schema": "portal_core.discover/1",
        "scan_dir": base.relative_to(root).as_posix(),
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
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Bind a named ``conn:<name>`` entry into workspace ``connections.json``."""
    root = _resolve_root(workspace_root)
    norm_name = _normalize_name(name, operation="bind")
    resolved = _confine(root, target_path, operation="bind")
    if not resolved.exists():
        raise TargetFailure("not_found", f"Target path does not exist: {target_path}", operation="bind")
    inferred_kind = kind or ("directory" if resolved.is_dir() else _SCAN_EXT_KIND.get(resolved.suffix.lower(), "file"))
    if inferred_kind not in _VALID_KINDS:
        raise TargetFailure("selection", f"Unsupported connection kind {inferred_kind!r}", operation="bind")

    rel = resolved.relative_to(root).as_posix()
    file_sha = sha256_hex(resolved.read_bytes()) if resolved.is_file() else None
    reg = _registry_file(root, registry_path)
    doc = load_connections(root, registry_path=reg)
    conns = [c for c in (doc.get("connections") or []) if isinstance(c, dict) and c.get("name") != norm_name]
    entry: dict[str, Any] = {
        "name": norm_name,
        "ref": f"conn:{norm_name}",
        "kind": inferred_kind,
        "path": rel,
        "read_only": True,
        "description": description.strip(),
        "expected_sha256": file_sha,
        "bound_at_utc": utc_now_iso(),
    }
    conns.append(entry)
    conns.sort(key=lambda item: str(item.get("name") or ""))
    updated = {
        "schema": CONNECTIONS_SCHEMA,
        "connection_count": len(conns),
        "updated_at_utc": utc_now_iso(),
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
    actual_sha = sha256_hex(resolved.read_bytes()) if resolved.is_file() else None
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


def _read_records_from_target(resolved: Path, kind: str, *, limit: int) -> list[dict[str, Any]]:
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
    records = _read_records_from_target(resolved, str(entry["kind"]), limit=limit) if resolved.is_file() else []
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
