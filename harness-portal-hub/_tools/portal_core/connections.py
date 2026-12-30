"""Portal-Hub 7-verb workspace connection fabric: probe, discover, bind, adapt, verify, serve, health."""

from __future__ import annotations

import csv
import json
import math
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import sys
import tempfile
from typing import Any
from urllib.parse import urlsplit

from .connectors import scrub_uri_credentials
from .io_guard import TargetFailure, bounded_read_json, canonical_json, sha256_hex, utc_now_iso
from .mcp_bridge import build_mcp_gateway_port

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "policy_compile.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.policy_compile import (  # noqa: E402
    PolicyCompileFailure,
    canonicalize_tool_name,
    is_mutating_tool_name,
    is_tool_denied_by_verbs,
    verify_compiled_policy,
)

CONNECTIONS_SCHEMA = "portal_core.connections/1"
_CONN_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_VALID_KINDS = frozenset({"sqlite", "json", "jsonl", "csv", "file", "directory", "mcp_gateway", "model_gateway"})
_VALID_MCP_TRANSPORTS = frozenset({"stdio", "streamable_http", "sse"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_VALID_MCP_MODES = frozenset({"view", "background", "operate"})
_MAX_MCP_TIMEOUT_S = 30.0
_MAX_MCP_BYTES = 16 * 1024 * 1024
_MAX_MCP_TOOLS = 128
_SHELL_WRAPPER_BINS = frozenset({
    "sh", "bash", "zsh", "dash", "cmd", "cmd.exe",
    "powershell", "powershell.exe", "pwsh", "pwsh.exe",
})
_MUTATING_MCP_TOOL_RX = re.compile(
    r"(?:^|_)(?:click|type|drag|press|hotkey|write|upload|delete|remove|drop|exec|run|shell|pty|launch|kill|install|uninstall|operate|send|patch|put|post)(?:$|_)",
    re.IGNORECASE,
)
_DEFAULT_MCP_BOUNDS: dict[str, Any] = {
    "loopback_only": True,
    "allow_remote_tls": False,
    "timeout_s": 5.0,
    "max_bytes": 1024 * 1024,
    "max_tools": 64,
    "allowed_modes": ["view"],
    "allowed_tools": [],
    "blocked_tools": [],
}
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


_SKIP_TREE_DIRS = frozenset({".git", "__pycache__", ".venv", "node_modules"})


def _dir_tree_sha256(dir_path: Path) -> str:
    """Deterministic SHA-256 over sorted relative POSIX paths and per-file SHA-256 digests."""
    entries: list[list[str]] = []
    for fp in sorted(dir_path.rglob("*")):
        if any(part in _SKIP_TREE_DIRS for part in fp.relative_to(dir_path).parts):
            continue
        if not fp.is_file():
            continue
        entries.append([fp.relative_to(dir_path).as_posix(), _file_sha256(fp)])
    entries.sort(key=lambda pair: pair[0])
    return sha256_hex(canonical_json(entries))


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
    if "connection_count" in data and (type(data["connection_count"]) is not int or data["connection_count"] != len(conns)):
        raise TargetFailure(
            "malformed",
            f"Stale connection_count={data['connection_count']!r} != len(connections)={len(conns)} in {reg}",
            operation="load_connections",
        )
    roots = data.get("roots")
    if roots is not None:
        if not isinstance(roots, list):
            raise TargetFailure("malformed", f"roots must be a list in {reg}", operation="load_connections")
        if "root_count" in data and (type(data["root_count"]) is not int or data["root_count"] != len(roots)):
            raise TargetFailure(
                "malformed",
                f"Stale root_count={data['root_count']!r} != len(roots)={len(roots)} in {reg}",
                operation="load_connections",
            )
    elif "root_count" in data and (type(data["root_count"]) is not int or data["root_count"] != 0):
        raise TargetFailure(
            "malformed",
            f"Stale root_count={data['root_count']!r} != 0 (roots absent) in {reg}",
            operation="load_connections",
        )
    return data


def _validate_mcp_endpoint(
    endpoint: str,
    *,
    loopback_only: bool,
    allow_remote_tls: bool,
    operation: str,
) -> str:
    clean = str(endpoint or "").strip()
    if not clean or "\x00" in clean:
        raise TargetFailure("malformed", "MCP gateway endpoint must be a non-empty URL", operation=operation)
    try:
        parsed = urlsplit(clean)
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").strip().lower()
        port = parsed.port if parsed.port is not None else (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise TargetFailure("malformed", f"Invalid MCP gateway endpoint {clean!r}: {exc}", operation=operation) from exc
    if scheme not in ("http", "https"):
        raise TargetFailure("policy", f"Unsupported MCP gateway scheme {scheme!r}", operation=operation)
    if not host or port <= 0 or port > 65535:
        raise TargetFailure("malformed", f"Invalid MCP gateway host/port in {clean!r}", operation=operation)
    if parsed.username is not None or parsed.password is not None:
        raise TargetFailure("policy", "MCP gateway endpoint must not embed credentials/userinfo", operation=operation)
    if parsed.fragment:
        raise TargetFailure("policy", "MCP gateway endpoint must not include a URL fragment", operation=operation)
    if loopback_only and host not in _LOOPBACK_HOSTS:
        raise TargetFailure("policy", f"Non-loopback MCP gateway host {host!r} rejected (loopback_only=true)", operation=operation)
    if host not in _LOOPBACK_HOSTS and not (allow_remote_tls and scheme == "https"):
        raise TargetFailure(
            "policy",
            f"Non-loopback MCP gateway host {host!r} rejected without allow_remote_tls=true and https",
            operation=operation,
        )
    return scrub_uri_credentials(clean)


def _validate_mcp_stdio_command(stdio_cmd: Any, *, operation: str) -> list[str]:
    if not isinstance(stdio_cmd, list) or not stdio_cmd:
        raise TargetFailure("malformed", "MCP gateway stdio_command must be a non-empty list", operation=operation)
    cleaned: list[str] = []
    for tok in stdio_cmd:
        if not isinstance(tok, str) or not tok.strip() or "\x00" in tok:
            raise TargetFailure("malformed", "MCP gateway stdio_command entries must be clean non-empty strings", operation=operation)
        cleaned.append(tok)
    exe_name = Path(cleaned[0]).name.lower()
    if exe_name in _SHELL_WRAPPER_BINS:
        raise TargetFailure("policy", f"Shell wrapper {exe_name!r} forbidden in MCP gateway stdio_command", operation=operation)
    return cleaned


def _validate_mcp_gateway_bounds(bounds: Any, *, read_only: bool, operation: str) -> dict[str, Any]:
    if not isinstance(bounds, dict):
        raise TargetFailure("malformed", "MCP gateway bounds must be a JSON object", operation=operation)
    merged = dict(_DEFAULT_MCP_BOUNDS)
    merged.update(bounds)

    for bkey in ("loopback_only", "allow_remote_tls"):
        if not isinstance(merged[bkey], bool):
            raise TargetFailure("malformed", f"MCP gateway bounds.{bkey} must be a boolean", operation=operation)

    raw_timeout = merged["timeout_s"]
    if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, (int, float)) or not math.isfinite(float(raw_timeout)):
        raise TargetFailure("malformed", "MCP gateway bounds.timeout_s must be a finite number", operation=operation)
    timeout_s = float(raw_timeout)
    if timeout_s <= 0.0 or timeout_s > _MAX_MCP_TIMEOUT_S:
        raise TargetFailure("policy", f"MCP gateway bounds.timeout_s ({timeout_s}) must be in (0, {_MAX_MCP_TIMEOUT_S}]", operation=operation)

    raw_max_bytes = merged["max_bytes"]
    if isinstance(raw_max_bytes, bool) or not isinstance(raw_max_bytes, int) or raw_max_bytes <= 0 or raw_max_bytes > _MAX_MCP_BYTES:
        raise TargetFailure("policy", f"MCP gateway bounds.max_bytes ({raw_max_bytes!r}) must be an int in [1, {_MAX_MCP_BYTES}]", operation=operation)

    raw_max_tools = merged["max_tools"]
    if isinstance(raw_max_tools, bool) or not isinstance(raw_max_tools, int) or raw_max_tools <= 0 or raw_max_tools > _MAX_MCP_TOOLS:
        raise TargetFailure("policy", f"MCP gateway bounds.max_tools ({raw_max_tools!r}) must be an int in [1, {_MAX_MCP_TOOLS}]", operation=operation)

    raw_modes = merged["allowed_modes"]
    if not isinstance(raw_modes, list) or not raw_modes or any(not isinstance(m, str) or m not in _VALID_MCP_MODES for m in raw_modes):
        raise TargetFailure("malformed", f"MCP gateway bounds.allowed_modes must be a non-empty subset of {sorted(_VALID_MCP_MODES)}", operation=operation)
    if read_only and any(m != "view" for m in raw_modes):
        raise TargetFailure("policy", "Read-only MCP gateway allows only 'view' mode (refusing background/operate)", operation=operation)

    for lkey in ("allowed_tools", "blocked_tools"):
        raw_list = merged[lkey]
        if not isinstance(raw_list, list) or any(not isinstance(t, str) or not t.strip() or "\x00" in t for t in raw_list):
            raise TargetFailure("malformed", f"MCP gateway bounds.{lkey} must be a list of clean strings", operation=operation)

    return {
        "loopback_only": merged["loopback_only"],
        "allow_remote_tls": merged["allow_remote_tls"],
        "timeout_s": timeout_s,
        "max_bytes": raw_max_bytes,
        "max_tools": raw_max_tools,
        "allowed_modes": list(dict.fromkeys(raw_modes)),
        "allowed_tools": [t.strip() for t in merged["allowed_tools"]],
        "blocked_tools": [t.strip() for t in merged["blocked_tools"]],
    }


def _normalize_mcp_tool_name(name: str) -> str:
    """Normalize camelCase, PascalCase, acronyms, and separators to lowercase snake_case.

    Delegates directly to `_compose.policy_compile.canonicalize_tool_name` so compile-time
    and enforcement-time canonicalization are guaranteed identical (rejects homoglyphs,
    zero-width, BiDi, and non-ASCII characters).
    """
    try:
        return canonicalize_tool_name(name, operation="check_mcp_gateway_tool_allowed")
    except PolicyCompileFailure as exc:
        raise TargetFailure("malformed", exc.reason, operation="check_mcp_gateway_tool_allowed") from exc


def _verify_kuku_compiled_policy(
    entry: dict[str, Any],
    *,
    compiled_policy: dict[str, Any] | None,
    policy_source: dict[str, Any] | None,
    expected_policy_hash: str | None,
    as_of_utc: str | None,
    operation: str,
) -> dict[str, Any]:
    if compiled_policy is None:
        raise TargetFailure(
            "integrity",
            "Missing compiled policy artifact for surface 'kuku_mcp_gateway' (fail closed; never falling back to defaults)",
            operation=operation,
        )
    try:
        verified = verify_compiled_policy(
            compiled_policy,
            expected_surface_id="kuku_mcp_gateway",
            policy_source=policy_source,
            expected_policy_hash=expected_policy_hash,
            as_of_utc=as_of_utc,
            operation=operation,
        )
    except PolicyCompileFailure as exc:
        fk = "integrity" if exc.failure_kind in ("integrity", "malformed", "conflict") else "policy"
        raise TargetFailure(fk, exc.reason, operation=operation) from exc

    # Refuse any surface-local override in entry/bounds that widens compiled policy bounds.
    sb = verified["surface_bounds"]
    raw_bounds = entry.get("bounds") if isinstance(entry.get("bounds"), dict) else {}
    if "read_only" in entry:
        if not isinstance(entry["read_only"], bool):
            raise TargetFailure("malformed", "entry.read_only must be a boolean", operation=operation)
        if sb["read_only"] is True and entry["read_only"] is False:
            raise TargetFailure(
                "policy",
                "Surface-local override read_only=false widens compiled policy read_only=true on 'kuku_mcp_gateway'",
                operation=operation,
            )
    if "allowed_modes" in raw_bounds:
        local_modes = raw_bounds["allowed_modes"]
        if isinstance(local_modes, list) and not set(local_modes).issubset(set(sb["allowed_modes"])):
            raise TargetFailure(
                "policy",
                f"Surface-local allowed_modes {local_modes} widens compiled allowed_modes {sb['allowed_modes']}",
                operation=operation,
            )
    if "allowed_tools" in raw_bounds and raw_bounds["allowed_tools"]:
        local_tools = raw_bounds["allowed_tools"]
        if isinstance(local_tools, list):
            compiled_tools = set(sb["allowed_tools"])
            extra = sorted({
                _normalize_mcp_tool_name(str(t))
                for t in local_tools
                if _normalize_mcp_tool_name(str(t)) not in compiled_tools
            })
            if extra:
                raise TargetFailure(
                    "policy",
                    f"Surface-local allowed_tools widens compiled policy with undeclared tool(s): {extra}",
                    operation=operation,
                )
    if "network_bounds" in sb:
        nb = sb["network_bounds"]
        if "loopback_only" in raw_bounds and nb.get("loopback_only") is True and raw_bounds["loopback_only"] is False:
            raise TargetFailure("policy", "Surface-local loopback_only=false widens compiled policy", operation=operation)
        if "max_bytes" in raw_bounds and isinstance(raw_bounds["max_bytes"], int) and not isinstance(raw_bounds["max_bytes"], bool):
            if "max_bytes" in nb and raw_bounds["max_bytes"] > int(nb["max_bytes"]):
                raise TargetFailure("policy", "Surface-local max_bytes widens compiled network_bounds.max_bytes", operation=operation)
        if "timeout_s" in raw_bounds and isinstance(raw_bounds["timeout_s"], (int, float)) and not isinstance(raw_bounds["timeout_s"], bool):
            if "timeout_s" in nb and float(raw_bounds["timeout_s"]) > float(nb["timeout_s"]):
                raise TargetFailure("policy", "Surface-local timeout_s widens compiled network_bounds.timeout_s", operation=operation)
    return verified


def check_mcp_gateway_policy_status(
    entry: dict[str, Any],
    *,
    compiled_policy: dict[str, Any] | None = None,
    policy_source: dict[str, Any] | None = None,
    expected_policy_hash: str | None = None,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Report honest compiled-policy verification status for an MCP gateway (match / drift / unknown)."""
    if not isinstance(entry, dict) or entry.get("kind") != "mcp_gateway":
        raise TargetFailure("selection", "Expected an mcp_gateway connection entry", operation="check_mcp_gateway_policy_status")
    eff_art = compiled_policy if compiled_policy is not None else entry.get("compiled_policy")
    if eff_art is None and policy_source is None and expected_policy_hash is None:
        return {
            "surface_id": "kuku_mcp_gateway",
            "policy_status": "unknown",
            "verified": False,
            "policy_hash": None,
            "policy_seal": None,
            "absence_claimable": False,
            "reasons": ["no_compiled_policy_bound"],
        }
    try:
        verified = _verify_kuku_compiled_policy(
            entry,
            compiled_policy=eff_art,
            policy_source=policy_source,
            expected_policy_hash=expected_policy_hash,
            as_of_utc=as_of_utc,
            operation="check_mcp_gateway_policy_status",
        )
    except TargetFailure as exc:
        return {
            "surface_id": "kuku_mcp_gateway",
            "policy_status": "drift",
            "verified": False,
            "policy_hash": eff_art.get("canonical_hash") if isinstance(eff_art, dict) else None,
            "policy_seal": eff_art.get("policy_seal") if isinstance(eff_art, dict) else None,
            "absence_claimable": False,
            "reasons": [exc.failure_kind],
            "error_detail": exc.reason,
        }
    return {
        "surface_id": "kuku_mcp_gateway",
        "policy_status": "match",
        "verified": True,
        "policy_hash": verified["canonical_hash"],
        "policy_seal": verified["policy_seal"],
        "absence_claimable": False,
        "reasons": [],
    }


def check_mcp_gateway_tool_allowed(
    entry: dict[str, Any],
    tool_name: str,
    *,
    mode: str = "view",
    compiled_policy: dict[str, Any] | None = None,
    policy_source: dict[str, Any] | None = None,
    expected_policy_hash: str | None = None,
    require_compiled_policy: bool = False,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Check fail-closed whether ``tool_name`` under ``mode`` is permitted by an MCP gateway's bounds and compiled policy."""
    if not isinstance(entry, dict) or entry.get("kind") != "mcp_gateway":
        raise TargetFailure("selection", "Expected an mcp_gateway connection entry", operation="check_mcp_gateway_tool_allowed")
    if entry.get("quarantined"):
        raise TargetFailure("access", f"MCP gateway {entry.get('ref') or entry.get('name')} is quarantined", operation="check_mcp_gateway_tool_allowed")

    eff_artifact = compiled_policy if compiled_policy is not None else entry.get("compiled_policy")
    policy_requested = (
        require_compiled_policy
        or compiled_policy is not None
        or "compiled_policy" in entry
        or policy_source is not None
        or expected_policy_hash is not None
    )

    verified_policy: dict[str, Any] | None = None
    if policy_requested:
        verified_policy = _verify_kuku_compiled_policy(
            entry,
            compiled_policy=eff_artifact,
            policy_source=policy_source,
            expected_policy_hash=expected_policy_hash,
            as_of_utc=as_of_utc,
            operation="check_mcp_gateway_tool_allowed",
        )

    read_only = bool(entry.get("read_only", True))
    bounds = _validate_mcp_gateway_bounds(entry.get("bounds") or {}, read_only=read_only, operation="check_mcp_gateway_tool_allowed")
    tname = str(tool_name or "").strip()
    if not tname or "\x00" in tname:
        raise TargetFailure("malformed", "Tool name must be a non-empty clean string", operation="check_mcp_gateway_tool_allowed")
    norm_tname = _normalize_mcp_tool_name(tname)
    m = str(mode or "view").strip().lower()

    if verified_policy is not None:
        sb = verified_policy["surface_bounds"]
        eff_read_only = bool(sb["read_only"]) or read_only
        eff_modes = sorted(set(sb["allowed_modes"]) & set(bounds["allowed_modes"])) if bounds["allowed_modes"] else list(sb["allowed_modes"])
        if m not in sb["allowed_modes"] or m not in eff_modes:
            raise TargetFailure("policy", f"MCP gateway mode {m!r} denied by compiled policy allowed_modes {sb['allowed_modes']}", operation="check_mcp_gateway_tool_allowed")

        # Denied verbs from compiled policy + entry blocked_tools (canonical, collapsed, and mutating-verb match).
        denied_verbs = list(sb.get("denied_tool_verbs") or [])
        if denied_verbs:
            try:
                denied_hit = is_tool_denied_by_verbs(tname, denied_verbs)
            except PolicyCompileFailure as exc:
                raise TargetFailure("malformed", exc.reason, operation="check_mcp_gateway_tool_allowed") from exc
            if denied_hit:
                raise TargetFailure("policy", f"MCP gateway tool {tname!r} denied by compiled denied_tool_verbs", operation="check_mcp_gateway_tool_allowed")

        blocked_norm = {_normalize_mcp_tool_name(b) for b in bounds["blocked_tools"]}
        if tname in bounds["blocked_tools"] or (norm_tname and norm_tname in blocked_norm):
            raise TargetFailure("policy", f"MCP gateway tool {tname!r} is explicitly blocked", operation="check_mcp_gateway_tool_allowed")

        # Empty compiled allowlist ALWAYS denies all (even when read_only=False!).
        compiled_allow = list(sb.get("allowed_tools") or [])
        if not compiled_allow:
            raise TargetFailure(
                "policy",
                f"MCP gateway tool {tname!r} denied by default (empty compiled allowed_tools deny-all)",
                operation="check_mcp_gateway_tool_allowed",
            )
        if norm_tname not in set(compiled_allow):
            raise TargetFailure("policy", f"MCP gateway tool {tname!r} ({norm_tname!r}) is not in compiled allowed_tools", operation="check_mcp_gateway_tool_allowed")

        # Mutating check is NEVER bypassed by allowlist under read_only or view mode.
        if (eff_read_only or m == "view") and is_mutating_tool_name(tname, operation="check_mcp_gateway_tool_allowed"):
            raise TargetFailure("policy", f"Mutating/operate tool {tname!r} refused under read_only/{m!r} MCP gateway bounds", operation="check_mcp_gateway_tool_allowed")
        return {
            "allowed": True,
            "tool": tname,
            "canonical_tool": norm_tname,
            "mode": m,
            "read_only": eff_read_only,
            "surface_id": "kuku_mcp_gateway",
            "policy_status": "match",
            "policy_hash": verified_policy["canonical_hash"],
            "policy_seal": verified_policy["policy_seal"],
            "absence_claimable": False,
        }

    if m not in bounds["allowed_modes"]:
        raise TargetFailure("policy", f"MCP gateway mode {m!r} not in allowed_modes {bounds['allowed_modes']}", operation="check_mcp_gateway_tool_allowed")
    blocked_norm = {_normalize_mcp_tool_name(b) for b in bounds["blocked_tools"]}
    if tname in bounds["blocked_tools"] or (norm_tname and norm_tname in blocked_norm):
        raise TargetFailure("policy", f"MCP gateway tool {tname!r} is explicitly blocked", operation="check_mcp_gateway_tool_allowed")
    if (read_only or m == "view") and not bounds["allowed_tools"]:
        raise TargetFailure(
            "policy",
            f"MCP gateway tool {tname!r} denied by default (empty allowed_tools under read_only/{m!r} bounds)",
            operation="check_mcp_gateway_tool_allowed",
        )
    allowed_norm = {_normalize_mcp_tool_name(a) for a in bounds["allowed_tools"]}
    if bounds["allowed_tools"] and tname not in bounds["allowed_tools"] and norm_tname not in allowed_norm:
        raise TargetFailure("policy", f"MCP gateway tool {tname!r} is not in allowed_tools", operation="check_mcp_gateway_tool_allowed")
    if (read_only or m == "view") and is_mutating_tool_name(tname, operation="check_mcp_gateway_tool_allowed"):
        raise TargetFailure("policy", f"Mutating/operate tool {tname!r} refused under read_only/{m!r} MCP gateway bounds", operation="check_mcp_gateway_tool_allowed")
    return {
        "allowed": True,
        "tool": tname,
        "canonical_tool": norm_tname,
        "mode": m,
        "read_only": read_only,
        "surface_id": "kuku_mcp_gateway",
        "policy_status": "unknown",
        "policy_hash": None,
        "policy_seal": None,
        "absence_claimable": False,
    }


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
            if entry.get("quarantined"):
                reason = str(entry.get("quarantine_reason") or "imported_untrusted")
                raise TargetFailure(
                    "access",
                    f"Connection conn:{name} is quarantined ({reason}); re-bind locally or call bind-root to trust.",
                    operation="resolve_connection_ref",
                )
            if entry.get("kind") == "mcp_gateway":
                transport = str(entry.get("transport") or "streamable_http").strip().lower()
                if transport not in _VALID_MCP_TRANSPORTS:
                    raise TargetFailure(
                        "malformed",
                        f"MCP gateway connection {name!r} has unsupported transport {transport!r}",
                        operation="resolve_connection_ref",
                    )
                read_only = bool(entry.get("read_only", True))
                validated_bounds = _validate_mcp_gateway_bounds(
                    entry.get("bounds") if "bounds" in entry else {},
                    read_only=read_only,
                    operation="resolve_connection_ref",
                )
                endpoint_raw = str(entry.get("endpoint") or "").strip() or None
                clean_endpoint = (
                    _validate_mcp_endpoint(
                        endpoint_raw,
                        loopback_only=validated_bounds["loopback_only"],
                        allow_remote_tls=validated_bounds["allow_remote_tls"],
                        operation="resolve_connection_ref",
                    )
                    if endpoint_raw
                    else None
                )
                stdio_cmd = entry.get("stdio_command")
                clean_cmd = (
                    _validate_mcp_stdio_command(stdio_cmd, operation="resolve_connection_ref")
                    if stdio_cmd is not None
                    else None
                )
                if not clean_endpoint and not clean_cmd:
                    raise TargetFailure(
                        "malformed",
                        f"MCP gateway connection {name!r} requires endpoint or stdio_command",
                        operation="resolve_connection_ref",
                    )
                return {
                    **entry,
                    "ref": f"conn:{name}",
                    "transport": transport,
                    "bounds": validated_bounds,
                    "stdio_command": clean_cmd,
                    "resolved_endpoint": clean_endpoint,
                }
            if entry.get("kind") == "model_gateway":
                bounds = entry.get("bounds") if isinstance(entry.get("bounds"), dict) else {}
                loopback_only = bool(bounds.get("loopback_only", True))
                endpoint_raw = str(entry.get("endpoint") or "").strip()
                if not endpoint_raw:
                    raise TargetFailure(
                        "malformed",
                        f"Model gateway connection {name!r} requires endpoint",
                        operation="resolve_connection_ref",
                    )
                clean_endpoint = _validate_mcp_endpoint(
                    endpoint_raw,
                    loopback_only=loopback_only,
                    allow_remote_tls=bool(bounds.get("allow_remote_tls", False)),
                    operation="resolve_connection_ref",
                )
                return {
                    **entry,
                    "ref": f"conn:{name}",
                    "bounds": bounds,
                    "resolved_endpoint": clean_endpoint,
                }
            rel_path = str(entry.get("path") or "").strip()
            if not rel_path:
                raise TargetFailure("malformed", f"Connection {name!r} missing 'path'", operation="resolve_connection_ref")
            rid = str(entry["root_id"]) if entry.get("root_id") else None
            if rid and rid in roots_map and roots_map[rid].get("quarantined"):
                raise TargetFailure(
                    "access",
                    f"Declared root {rid!r} for conn:{name} is quarantined; call bind-root locally to trust it.",
                    operation="resolve_connection_ref",
                )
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
        "trust_state": "local_trusted",
        "quarantined": False,
        "bound_at_utc": utc_now_iso(),
    }
    roots.append(root_entry)
    roots.sort(key=lambda item: str(item.get("root_id") or ""))
    # Un-quarantine imported connections bound to this root ONLY if they confine inside target
    conns: list[dict[str, Any]] = []
    for c in doc.get("connections") or []:
        if isinstance(c, dict) and c.get("root_id") == norm_rid and c.get("quarantined"):
            rel_p = str(c.get("path") or "").strip()
            cand = Path(rel_p)
            try:
                resolved = _real_path(cand if cand.is_absolute() else (target / cand))
                if resolved.is_relative_to(target):
                    c = {k: v for k, v in c.items() if k not in ("quarantined", "quarantine_reason")}
                    c["trust_state"] = "local_trusted"
            except OSError:
                pass
        conns.append(c)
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
    file_sha = (
        _file_sha256(resolved)
        if resolved.is_file()
        else (_dir_tree_sha256(resolved) if resolved.is_dir() else None)
    )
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


def bind_external_mcp(
    workspace_root: str | Path,
    *,
    name: str,
    transport: str = "streamable_http",
    endpoint: str | None = None,
    stdio_command: list[str] | None = None,
    source_url: str = "",
    read_only: bool = True,
    bounds: dict[str, Any] | None = None,
    description: str = "",
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Declare an external MCP gateway connection in place (never forked or vendored)."""
    root = _resolve_root(workspace_root)
    norm_name = _normalize_name(name, operation="bind_external_mcp")
    tr = str(transport or "streamable_http").strip().lower()
    if tr not in _VALID_MCP_TRANSPORTS:
        raise TargetFailure("selection", f"Unsupported MCP transport {transport!r}", operation="bind_external_mcp")
    if not isinstance(read_only, bool):
        raise TargetFailure("malformed", "read_only must be a boolean", operation="bind_external_mcp")
    merged_bounds = _validate_mcp_gateway_bounds(
        bounds if bounds is not None else {},
        read_only=read_only,
        operation="bind_external_mcp",
    )
    clean_endpoint = (
        _validate_mcp_endpoint(
            endpoint,
            loopback_only=merged_bounds["loopback_only"],
            allow_remote_tls=merged_bounds["allow_remote_tls"],
            operation="bind_external_mcp",
        )
        if endpoint
        else None
    )
    clean_cmd = (
        _validate_mcp_stdio_command(stdio_command, operation="bind_external_mcp")
        if stdio_command is not None
        else None
    )
    if not clean_endpoint and not clean_cmd:
        raise TargetFailure(
            "selection",
            "External MCP gateway requires endpoint or stdio_command",
            operation="bind_external_mcp",
        )
    reg = _registry_file(root, registry_path)
    doc = load_connections(root, registry_path=reg)
    conns = [c for c in (doc.get("connections") or []) if isinstance(c, dict) and c.get("name") != norm_name]
    entry: dict[str, Any] = {
        "name": norm_name,
        "ref": f"conn:{norm_name}",
        "kind": "mcp_gateway",
        "external": True,
        "in_place": True,
        "vendored": False,
        "source_url": scrub_uri_credentials(source_url.strip()) if source_url else None,
        "transport": tr,
        "endpoint": clean_endpoint,
        "stdio_command": clean_cmd,
        "read_only": bool(read_only),
        "trust_state": "local_declared",
        "bounds": merged_bounds,
        "expected_sha256": None,
        "description": scrub_uri_credentials(description.strip()),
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
    return {"schema": "portal_core.bind_external_mcp/1", "bound": True, "connection": entry, "registry_path": str(reg)}


def _probe_mcp_gateway(entry: dict[str, Any], *, timeout_s: float | None = None) -> dict[str, Any]:
    """Perform a non-mutating reachability check for an external ``mcp_gateway`` entry."""
    transport = str(entry.get("transport") or "streamable_http").strip().lower()
    bounds = entry.get("bounds") if isinstance(entry.get("bounds"), dict) else {}
    raw_timeout = timeout_s if timeout_s is not None else bounds.get("timeout_s", 2.0)
    try:
        t_val = float(raw_timeout)
    except (TypeError, ValueError):
        t_val = 2.0
    probe_timeout = max(0.1, min(t_val, 5.0))

    if transport == "stdio":
        cmd = entry.get("stdio_command")
        if not isinstance(cmd, list) or not cmd or not isinstance(cmd[0], str) or not cmd[0].strip():
            return {"reachable": False, "probe_kind": "stdio_which", "error": "missing stdio_command executable"}
        exe = cmd[0].strip()
        resolved_exe = shutil.which(exe)
        if resolved_exe:
            return {"reachable": True, "probe_kind": "stdio_which", "executable": exe}
        return {"reachable": False, "probe_kind": "stdio_which", "executable": exe, "error": f"executable not found on PATH: {exe}"}

    endpoint = str(entry.get("endpoint") or "").strip()
    if not endpoint:
        return {"reachable": False, "probe_kind": "tcp_connect", "error": "missing endpoint URL"}
    try:
        parsed = urlsplit(endpoint)
        scheme = parsed.scheme.lower()
        host = parsed.hostname
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise TargetFailure("malformed", f"Invalid MCP gateway endpoint {endpoint!r}: {exc}", operation="verify") from exc
    if scheme not in ("http", "https") or not host or port <= 0 or port > 65535:
        raise TargetFailure("malformed", f"Invalid MCP gateway endpoint {endpoint!r}", operation="verify")
    try:
        with socket.create_connection((host, port), timeout=probe_timeout):
            return {"reachable": True, "probe_kind": "tcp_connect", "host": host, "port": port}
    except OSError as exc:
        return {"reachable": False, "probe_kind": "tcp_connect", "host": host, "port": port, "error": str(exc)}


def _probe_model_gateway(entry: dict[str, Any], *, timeout_s: float | None = None) -> dict[str, Any]:
    """Perform a non-mutating loopback TCP reachability check for a declared ``model_gateway`` entry."""
    bounds = entry.get("bounds") if isinstance(entry.get("bounds"), dict) else {}
    raw_timeout = timeout_s if timeout_s is not None else bounds.get("timeout_s", 2.0)
    try:
        t_val = float(raw_timeout)
    except (TypeError, ValueError):
        t_val = 2.0
    probe_timeout = max(0.1, min(t_val, 5.0))
    endpoint = str(entry.get("endpoint") or "").strip()
    if not endpoint:
        return {"reachable": False, "probe_kind": "tcp_connect", "error": "missing endpoint URL"}
    try:
        parsed = urlsplit(endpoint)
        scheme = parsed.scheme.lower()
        host = parsed.hostname
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise TargetFailure("malformed", f"Invalid model gateway endpoint {endpoint!r}: {exc}", operation="verify") from exc
    if scheme not in ("http", "https") or not host or port <= 0 or port > 65535:
        raise TargetFailure("malformed", f"Invalid model gateway endpoint {endpoint!r}", operation="verify")
    try:
        with socket.create_connection((host, port), timeout=probe_timeout):
            return {"reachable": True, "probe_kind": "tcp_connect", "host": host, "port": port}
    except OSError as exc:
        return {"reachable": False, "probe_kind": "tcp_connect", "host": host, "port": port, "error": str(exc)}


def verify_connection(
    workspace_root: str | Path,
    name_or_ref: str,
    *,
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Verify existence, workspace confinement, and SHA-256 digest (or live reachability) of a bound connection."""
    root = _resolve_root(workspace_root)
    entry = resolve_connection_ref(root, name_or_ref, registry_path=registry_path)
    if entry.get("kind") == "mcp_gateway":
        probe = _probe_mcp_gateway(entry)
        if not probe.get("reachable"):
            raise TargetFailure(
                "io",
                f"External MCP gateway {entry['ref']} unreachable: {probe.get('error')}",
                operation="verify",
            )
        return {
            "schema": "portal_core.verify/1",
            "verified": True,
            "integrity_level": "external_reachable",
            "ref": entry["ref"],
            "kind": "mcp_gateway",
            "transport": entry.get("transport"),
            "endpoint": entry.get("endpoint"),
            "probe": probe,
            "sha256": None,
        }
    if entry.get("kind") == "model_gateway":
        probe = _probe_model_gateway(entry)
        if not probe.get("reachable"):
            raise TargetFailure(
                "io",
                f"External model gateway {entry['ref']} unreachable: {probe.get('error')}",
                operation="verify",
            )
        return {
            "schema": "portal_core.verify/1",
            "verified": True,
            "integrity_level": "external_reachable",
            "ref": entry["ref"],
            "kind": "model_gateway",
            "transport": entry.get("transport"),
            "endpoint": entry.get("endpoint"),
            "probe": probe,
            "sha256": None,
        }
    resolved = Path(entry["resolved_path"])
    if not resolved.exists():
        raise TargetFailure("not_found", f"Bound target missing on disk: {entry['path']}", operation="verify")
    actual_sha = (
        _file_sha256(resolved)
        if resolved.is_file()
        else (_dir_tree_sha256(resolved) if resolved.is_dir() else None)
    )
    expected_sha = entry.get("expected_sha256")
    if expected_sha and actual_sha != expected_sha:
        raise TargetFailure(
            "integrity",
            f"SHA-256 mismatch for {entry['ref']}: expected {expected_sha}, got {actual_sha}",
            operation="verify",
        )
    integrity_level = "hash-verified" if expected_sha else "existence-only"
    return {
        "schema": "portal_core.verify/1",
        "verified": True,
        "integrity_level": integrity_level,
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
    max_files: int | None = None,
    max_total_bytes: int | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    bounds_meta: dict[str, Any] = {
        "max_files": max_files,
        "max_bytes": max_total_bytes,
        "truncated": False,
        "bytes_read": 0,
    }
    if kind == "directory" or resolved.is_dir():
        skip_dirs = {".git", "__pycache__", ".venv", "node_modules"}
        effective_limit = max(1, limit)
        if max_files is not None:
            effective_limit = min(effective_limit, max(1, int(max_files)))
        out: list[dict[str, Any]] = []
        total_bytes = 0
        for fp in sorted(resolved.rglob("*")):
            if any(part in skip_dirs for part in fp.parts) or not fp.is_file():
                continue
            if len(out) >= effective_limit:
                bounds_meta["truncated"] = True
                break
            rel = fp.relative_to(resolved).as_posix()
            raw = fp.read_bytes()
            if max_total_bytes is not None and total_bytes + len(raw) > int(max_total_bytes):
                bounds_meta["truncated"] = True
                bounds_meta.setdefault("skipped_oversize_files", []).append(rel)
                continue
            total_bytes += len(raw)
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
        bounds_meta["bytes_read"] = total_bytes
        return out, bounds_meta

    if max_total_bytes is not None and resolved.is_file():
        fsize = resolved.stat().st_size
        if fsize > int(max_total_bytes):
            raise TargetFailure(
                "selection",
                f"Source file exceeds declared root max_bytes ({fsize} > {int(max_total_bytes)})",
                operation="adapt",
            )
        bounds_meta["bytes_read"] = fsize

    if kind == "sqlite":
        conn = sqlite3.connect(f"file:{resolved}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()]
            if not tables:
                return [], bounds_meta
            tbl = tables[0]
            rows = conn.execute(f'SELECT * FROM "{tbl}" LIMIT ?', (max(1, limit) + 1,)).fetchall()
            if len(rows) > max(1, limit):
                bounds_meta["truncated"] = True
                rows = rows[: max(1, limit)]
            return [dict(r) for r in rows], bounds_meta
        finally:
            conn.close()
    if kind == "csv":
        with resolved.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            out = []
            for idx, row in enumerate(reader):
                if idx >= limit:
                    bounds_meta["truncated"] = True
                    break
                out.append(dict(row))
            return out, bounds_meta
    if kind == "jsonl":
        out = []
        for idx, line in enumerate(resolved.read_text(encoding="utf-8").splitlines()):
            if idx >= limit:
                bounds_meta["truncated"] = True
                break
            if line.strip():
                obj = json.loads(line)
                out.append(obj if isinstance(obj, dict) else {"value": obj})
        return out, bounds_meta
    if kind == "json":
        parsed = bounded_read_json(resolved)
        if isinstance(parsed, list):
            if len(parsed) > limit:
                bounds_meta["truncated"] = True
                bounds_meta["total_available"] = len(parsed)
            return [x if isinstance(x, dict) else {"value": x} for x in parsed[:limit]], bounds_meta
        if isinstance(parsed, dict):
            if isinstance(parsed.get("records"), list):
                recs = parsed["records"]
                if len(recs) > limit:
                    bounds_meta["truncated"] = True
                    bounds_meta["total_available"] = len(recs)
                return [x if isinstance(x, dict) else {"value": x} for x in recs[:limit]], bounds_meta
            return [parsed], bounds_meta
    return [{"path": resolved.name, "size_bytes": resolved.stat().st_size if resolved.is_file() else 0}], bounds_meta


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
    doc = load_connections(root, registry_path=registry_path)
    roots_map = _roots_from_doc(doc)
    entry = resolve_connection_ref(root, name_or_ref, registry_path=registry_path)
    if entry.get("kind") == "mcp_gateway":
        if output_port != "mcp_gateway/1":
            raise TargetFailure(
                "policy",
                f"External MCP gateway {entry['ref']} cannot be adapted as {output_port!r}; use output_port='mcp_gateway/1'",
                operation="adapt",
            )
        probe = _probe_mcp_gateway(entry)
        gw_status = "reachable" if probe.get("reachable") else "unreachable"
        return build_mcp_gateway_port(
            entry,
            status=gw_status,
            probe=probe,
            error=probe.get("error") if not probe.get("reachable") else None,
        )
    if entry.get("kind") == "model_gateway":
        if output_port != "model_gateway/1":
            raise TargetFailure(
                "policy",
                f"External model gateway {entry['ref']} cannot be adapted as {output_port!r}; use output_port='model_gateway/1'",
                operation="adapt",
            )
        probe = _probe_model_gateway(entry)
        return {
            "schema": "portal_core.model_gateway/1",
            "ref": entry["ref"],
            "status": "reachable" if probe.get("reachable") else "unreachable",
            "in_place": True,
            "vendored": False,
            "live_inference_path": False,
            "absence_claimable": False,
            "endpoint": entry.get("endpoint"),
            "bounds": entry.get("bounds") or {},
            "probe": probe,
        }
    ver = verify_connection(root, name_or_ref, registry_path=registry_path)
    resolved = Path(entry["resolved_path"])
    if output_port not in {"records/1", "json/any", "kg_triples/1"}:
        raise TargetFailure("selection", f"Unsupported output_port {output_port!r}", operation="adapt")
    rid = entry.get("root_id")
    rmeta = roots_map.get(str(rid)) if rid else None
    max_files = int(rmeta["max_files"]) if (rmeta and rmeta.get("max_files") is not None) else None
    max_total_bytes = int(rmeta["max_bytes"]) if (rmeta and rmeta.get("max_bytes") is not None) else None
    records, bounds_meta = _read_records_from_target(
        resolved,
        str(entry["kind"]),
        limit=limit,
        root_label=str(rid or "workspace"),
        max_files=max_files,
        max_total_bytes=max_total_bytes,
    )
    if output_port == "kg_triples/1":
        prov_sha = f"sha256:{ver['sha256'] or 'dir'}"
        triples: list[dict[str, Any]] = [
            {
                "subject": entry["ref"],
                "predicate": "bound_to_path",
                "object": entry["path"],
                "provenance": prov_sha,
                "inferred": False,
                "confidence": 0.9,
            }
        ]
        max_triples = max(1, min(int(limit) * 20, 2000))
        for idx, rec in enumerate(records):
            if len(triples) >= max_triples:
                break
            if not isinstance(rec, dict):
                continue
            safe_rec = _strip_secret_fields(rec)
            rec_id = scrub_uri_credentials(
                str(safe_rec.get("id") or safe_rec.get("record_id") or safe_rec.get("doc_id") or f"{idx + 1:04d}").strip()
            )
            rec_subj = f"record:{entry['name']}:{rec_id}"
            triples.append(
                {
                    "subject": entry["ref"],
                    "predicate": "has_record",
                    "object": rec_subj,
                    "provenance": f"{prov_sha}#row={idx}",
                    "inferred": False,
                    "confidence": 0.9,
                }
            )
            for key, val in sorted(safe_rec.items()):
                if len(triples) >= max_triples:
                    break
                if val is None or isinstance(val, (dict, list)):
                    continue
                val_s = scrub_uri_credentials(str(val).strip())
                if not val_s:
                    continue
                pred = re.sub(r"[^a-z0-9_]+", "_", str(key).lower()).strip("_") or "field"
                if len(val_s) > 256:
                    val_s = val_s[:256]
                triples.append(
                    {
                        "subject": rec_subj,
                        "predicate": pred,
                        "object": val_s,
                        "provenance": f"{prov_sha}#row={idx}",
                        "inferred": False,
                        "confidence": 0.85,
                    }
                )
        return {
            "schema": "portal_core.kg_triples/1",
            "ref": entry["ref"],
            "triple_count": len(triples),
            "record_count": len(records),
            "root_bounds": bounds_meta,
            "triples": triples,
        }
    safe_records = [_strip_secret_fields(r) for r in records]
    return {
        "schema": "portal_core.records/1" if output_port == "records/1" else "portal_core.json/1",
        "ref": entry["ref"],
        "kind": entry["kind"],
        "path": entry["path"],
        "sha256": ver["sha256"],
        "record_count": len(safe_records),
        "root_bounds": bounds_meta,
        "records": safe_records,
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
    entry = resolve_connection_ref(root, name_or_ref, registry_path=registry_path)
    if entry.get("kind") in ("mcp_gateway", "model_gateway"):
        raise TargetFailure(
            "policy",
            f"External gateway {entry['ref']} ({entry.get('kind')}) cannot be served via file/SQLite serve",
            operation="serve",
        )
    ver = verify_connection(root, name_or_ref, registry_path=registry_path)
    resolved = Path(entry["resolved_path"])
    if query and entry["kind"] == "sqlite":
        sql = query.strip()
        head = sql.split(None, 1)[0].upper() if sql else ""
        if head not in {"SELECT", "WITH", "PRAGMA"}:
            raise TargetFailure("access", "Only read-only SELECT/WITH/PRAGMA SQL queries are allowed", operation="serve")
        conn = sqlite3.connect(f"file:{resolved}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            lim = max(1, limit)
            rows = [dict(r) for r in conn.execute(sql).fetchmany(lim + 1)]
        finally:
            conn.close()
        truncated = len(rows) > lim
        rows = rows[:lim]
        return {
            "schema": "portal_core.serve/1",
            "ref": entry["ref"],
            "sha256": ver["sha256"],
            "row_count": len(rows),
            "truncated": truncated,
            "rows": rows,
        }
    adapted = adapt_connection(root, name_or_ref, output_port="records/1", registry_path=registry_path, limit=limit)
    return {
        "schema": "portal_core.serve/1",
        "ref": entry["ref"],
        "sha256": ver["sha256"],
        "row_count": adapted["record_count"],
        "truncated": bool((adapted.get("root_bounds") or {}).get("truncated", False)),
        "root_bounds": adapted.get("root_bounds"),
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
    roots_map = _roots_from_doc(doc)
    results: list[dict[str, Any]] = []
    hash_verified_count = 0
    existence_only_count = 0
    reachable_count = 0
    unreachable_count = 0
    quarantined_count = 0
    failed_count = 0
    for entry in doc.get("connections") or []:
        name = str(entry.get("name") or "")
        kind = str(entry.get("kind") or "")
        rid = str(entry["root_id"]) if entry.get("root_id") else None
        if entry.get("quarantined") or (rid and rid in roots_map and roots_map[rid].get("quarantined")):
            quarantined_count += 1
            reason = str(entry.get("quarantine_reason") or "imported_root_requires_local_bind_root")
            results.append({
                "ref": f"conn:{name}",
                "healthy": False,
                "status": "quarantined",
                "integrity_level": "quarantined",
                "error": f"Quarantined ({reason})",
                "failure_kind": "access",
            })
            continue
        try:
            res = verify_connection(root, name, registry_path=registry_path)
            il = str(res.get("integrity_level") or ("hash-verified" if entry.get("expected_sha256") else "existence-only"))
            is_hashed = il == "hash-verified"
            if il == "external_reachable":
                reachable_count += 1
                row_status = "reachable"
            elif is_hashed:
                hash_verified_count += 1
                row_status = "hash-verified"
            else:
                existence_only_count += 1
                row_status = "existence-only"
            results.append({
                "ref": res["ref"],
                "healthy": True,
                "verified_by_hash": is_hashed,
                "status": row_status,
                "integrity_level": il,
                "path": res.get("path"),
                "endpoint": res.get("endpoint"),
                "sha256": res.get("sha256"),
            })
        except TargetFailure as exc:
            is_ext_unreachable = kind in ("mcp_gateway", "model_gateway") and exc.failure_kind == "io"
            if is_ext_unreachable:
                unreachable_count += 1
                row_status = "unreachable"
                row_il = "external_unreachable"
            else:
                failed_count += 1
                row_status = "degraded"
                row_il = "failed"
            results.append({
                "ref": f"conn:{name}",
                "healthy": False,
                "verified_by_hash": False,
                "status": row_status,
                "integrity_level": row_il,
                "error": str(exc),
                "failure_kind": exc.failure_kind,
            })
    is_empty = len(results) == 0
    degraded_count = quarantined_count + failed_count + unreachable_count
    overall_healthy = (not is_empty) and degraded_count == 0
    all_hash_verified = (not is_empty) and hash_verified_count == len(results)
    if is_empty:
        overall_status = "empty"
    elif degraded_count > 0:
        overall_status = "degraded"
    elif existence_only_count > 0:
        overall_status = "healthy_with_existence_only"
    elif reachable_count > 0:
        overall_status = "healthy_with_external"
    else:
        overall_status = "healthy"
    return {
        "schema": "portal_core.connections_health/1",
        "healthy": overall_healthy,
        "all_hash_verified": all_hash_verified,
        "status": overall_status,
        "connection_count": len(results),
        "healthy_verified_count": hash_verified_count,
        "hash_verified_count": hash_verified_count,
        "existence_only_count": existence_only_count,
        "reachable_count": reachable_count,
        "unreachable_count": unreachable_count,
        "quarantined_count": quarantined_count,
        "failed_count": failed_count,
        "degraded_count": degraded_count,
        "digest": sha256_hex(canonical_json(results)),
        "results": results,
    }


_SECRET_KEY_SUBSTRINGS = (
    "token",
    "secret",
    "password",
    "passwd",
    "passphrase",
    "pwd",
    "api_key",
    "apikey",
    "private_key",
    "privatekey",
    "signing_key",
    "encryption_key",
    "ssh_key",
    "master_key",
    "authkey",
    "auth_key",
    "xauth",
    "x_auth",
    "session_id",
    "cookie",
    "otp",
    "dsn",
    "connection_string",
    "database_url",
    "cert_pem",
    "credential",
    "authorization",
    "access_key",
    "bearer",
)
_BARE_AUTH_KEY_RE = re.compile(r"(?:^|[_-])(?:auth|session|jwt)(?:$|[_-])")


_SECRET_KEY_COMPACT = tuple(
    dict.fromkeys(re.sub(r"[^a-z0-9]+", "", s.lower()) for s in _SECRET_KEY_SUBSTRINGS)
)


def _is_secret_key(key: Any) -> bool:
    low = str(key).lower()
    if any(s in low for s in _SECRET_KEY_SUBSTRINGS):
        return True
    compact = re.sub(r"[^a-z0-9]+", "", low)
    if any(s in compact for s in _SECRET_KEY_COMPACT):
        return True
    return bool(_BARE_AUTH_KEY_RE.search(low))


def _strip_secret_fields(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: _strip_secret_fields(v)
            for k, v in obj.items()
            if not _is_secret_key(k)
        }
    if isinstance(obj, list):
        return [_strip_secret_fields(item) for item in obj]
    if isinstance(obj, tuple):
        return tuple(_strip_secret_fields(item) for item in obj)
    if isinstance(obj, str):
        return scrub_uri_credentials(obj)
    return obj


def list_connections(
    workspace_root: str | Path,
    *,
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """List declared external roots and bound connections from ``connections.json``."""
    root = _resolve_root(workspace_root)
    doc = load_connections(root, registry_path=registry_path)
    roots = list(doc.get("roots") or [])
    conns = list(doc.get("connections") or [])
    return {
        "schema": "portal_core.connections_list/1",
        "root_count": len(roots),
        "connection_count": len(conns),
        "roots": [r.get("root_id") for r in roots if isinstance(r, dict)],
        "connections": [
            {
                "ref": c.get("ref") or f"conn:{c.get('name')}",
                "kind": c.get("kind"),
                "root_id": c.get("root_id"),
                "path": c.get("path"),
                "endpoint": c.get("endpoint"),
                "external": bool(c.get("external", False)),
                "in_place": bool(c.get("in_place", False)),
                "read_only": bool(c.get("read_only", True)),
            }
            for c in conns
            if isinstance(c, dict)
        ],
    }


def show_connection(
    workspace_root: str | Path,
    name_or_ref: str,
    *,
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Return full metadata for a bound connection plus live verification status and integrity level."""
    root = _resolve_root(workspace_root)
    norm_name = _normalize_name(name_or_ref, operation="show")
    doc = load_connections(root, registry_path=registry_path)
    roots_map = _roots_from_doc(doc)
    raw_entry = next(
        (c for c in (doc.get("connections") or []) if isinstance(c, dict) and c.get("name") == norm_name),
        None,
    )
    if raw_entry is None:
        raise TargetFailure("not_found", f"Connection not registered: conn:{norm_name}", operation="show")
    rid = str(raw_entry["root_id"]) if raw_entry.get("root_id") else None
    if raw_entry.get("quarantined") or (rid and rid in roots_map and roots_map[rid].get("quarantined")):
        return {
            "schema": "portal_core.connections_show/1",
            "connection": _strip_secret_fields({**raw_entry, "ref": f"conn:{norm_name}"}),
            "health_status": "quarantined",
            "integrity_level": "quarantined",
            "actual_sha256": None,
            "error": str(raw_entry.get("quarantine_reason") or "imported_root_requires_local_bind_root"),
        }
    entry = resolve_connection_ref(root, name_or_ref, registry_path=registry_path)
    try:
        ver = verify_connection(root, name_or_ref, registry_path=registry_path)
        integrity_level = str(ver.get("integrity_level") or ("hash-verified" if entry.get("expected_sha256") else "existence-only"))
        if integrity_level == "external_reachable":
            health_status = "reachable"
        elif integrity_level == "hash-verified":
            health_status = "hash-verified"
        else:
            health_status = "existence-only"
        verify_error = None
        actual_sha = ver.get("sha256")
    except TargetFailure as exc:
        if entry.get("kind") == "mcp_gateway" and exc.failure_kind == "io":
            health_status = "unreachable"
            integrity_level = "external_unreachable"
        else:
            health_status = "degraded"
            integrity_level = "failed"
        verify_error = str(exc)
        actual_sha = None
    return {
        "schema": "portal_core.connections_show/1",
        "connection": _strip_secret_fields(entry),
        "health_status": health_status,
        "integrity_level": integrity_level,
        "actual_sha256": actual_sha,
        "error": verify_error,
    }


def remove_connection(
    workspace_root: str | Path,
    name_or_ref: str,
    *,
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Remove a bound connection entry from ``connections.json`` without modifying underlying data."""
    root = _resolve_root(workspace_root)
    norm_name = _normalize_name(name_or_ref, operation="remove")
    reg = _registry_file(root, registry_path)
    doc = load_connections(root, registry_path=reg)
    conns = list(doc.get("connections") or [])
    kept = [c for c in conns if not (isinstance(c, dict) and c.get("name") == norm_name)]
    if len(kept) == len(conns):
        raise TargetFailure("not_found", f"Connection not registered: conn:{norm_name}", operation="remove")
    roots = list(doc.get("roots") or [])
    updated = {
        "schema": CONNECTIONS_SCHEMA,
        "root_count": len(roots),
        "connection_count": len(kept),
        "updated_at_utc": utc_now_iso(),
        "roots": roots,
        "connections": kept,
    }
    _atomic_write_json(reg, updated)
    return {"schema": "portal_core.connections_remove/1", "removed": True, "ref": f"conn:{norm_name}", "connection_count": len(kept)}


def export_connections(
    workspace_root: str | Path,
    *,
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Export declared roots and bindings as pure data with secret-shaped keys stripped."""
    root = _resolve_root(workspace_root)
    doc = load_connections(root, registry_path=registry_path)
    roots = [_strip_secret_fields(r) for r in (doc.get("roots") or []) if isinstance(r, dict)]
    conns = [_strip_secret_fields(c) for c in (doc.get("connections") or []) if isinstance(c, dict)]
    return {
        "schema": CONNECTIONS_SCHEMA,
        "exported_at_utc": utc_now_iso(),
        "root_count": len(roots),
        "connection_count": len(conns),
        "roots": roots,
        "connections": conns,
    }


def import_connections(
    workspace_root: str | Path,
    payload: dict[str, Any],
    *,
    registry_path: str | Path | None = None,
    merge: bool = True,
) -> dict[str, Any]:
    """Import connection bindings fail-closed (secret-shaped keys stripped recursively).

    Imported external roots and out-of-workspace targets are quarantined and cannot be
    read via ``adapt``/``serve``/``verify`` until explicitly trusted locally via
    ``bind_root`` or re-bound via ``bind_connection``. ``read_only`` is forced ``True``.
    """
    if not isinstance(payload, dict) or payload.get("schema") != CONNECTIONS_SCHEMA:
        raise TargetFailure("malformed", f"Expected schema {CONNECTIONS_SCHEMA}", operation="import")
    in_roots = payload.get("roots") or []
    in_conns = payload.get("connections") or []
    if not isinstance(in_roots, list) or not isinstance(in_conns, list):
        raise TargetFailure("malformed", "roots and connections must be lists", operation="import")

    root = _resolve_root(workspace_root)
    real_ws = _real_path(root)
    reg = _registry_file(root, registry_path)
    cur = load_connections(root, registry_path=reg) if merge else {"roots": [], "connections": []}
    existing_local_roots = {
        str(r["root_id"]): _strip_secret_fields(r)
        for r in (cur.get("roots") or [])
        if isinstance(r, dict) and r.get("root_id") and not r.get("quarantined")
    }
    roots_by_id = {
        str(r["root_id"]): _strip_secret_fields(r)
        for r in (cur.get("roots") or [])
        if isinstance(r, dict) and r.get("root_id")
    }
    conns_by_name = {
        str(c["name"]): _strip_secret_fields(c)
        for c in (cur.get("connections") or [])
        if isinstance(c, dict) and c.get("name")
    }

    quarantined_roots: list[str] = []
    quarantined_conns: list[str] = []
    skipped_roots: list[dict[str, str]] = []
    skipped_conns: list[dict[str, str]] = []

    for r in in_roots:
        if not isinstance(r, dict) or not r.get("root_id") or not r.get("path"):
            raise TargetFailure("malformed", "Each imported root must include root_id and path", operation="import")
        rid = _normalize_name(str(r["root_id"]), operation="import")
        if merge and rid in roots_by_id:
            existing_real = _real_path(Path(str(roots_by_id[rid]["path"])))
            incoming_real = _real_path(Path(str(r["path"])))
            skipped_roots.append({
                "root_id": rid,
                "reason": "local_root_matches" if existing_real == incoming_real else "local_root_exists_collision",
            })
            continue
        cleaned = _strip_secret_fields(r)
        cleaned["root_id"] = rid
        cleaned["read_only"] = True
        in_real = _real_path(Path(str(cleaned["path"])))
        local_match = existing_local_roots.get(rid)
        if local_match and _real_path(Path(str(local_match["path"]))) == in_real:
            cleaned["trust_state"] = "local_trusted"
            cleaned["quarantined"] = False
        else:
            cleaned["trust_state"] = "quarantined_external_root"
            cleaned["quarantined"] = True
            cleaned["quarantine_reason"] = "imported_root_requires_local_bind_root"
            quarantined_roots.append(rid)
        roots_by_id[rid] = cleaned

    for c in in_conns:
        if not isinstance(c, dict) or not c.get("name"):
            raise TargetFailure("malformed", "Each imported connection must include name", operation="import")
        cname = _normalize_name(str(c["name"]), operation="import")
        if merge and cname in conns_by_name:
            skipped_conns.append({
                "ref": f"conn:{cname}",
                "reason": "local_connection_exists_collision",
            })
            continue
        if c.get("kind") == "mcp_gateway":
            cleaned = _strip_secret_fields(c)
            cleaned["name"] = cname
            cleaned["ref"] = f"conn:{cname}"
            cleaned["read_only"] = True
            cleaned["quarantined"] = True
            cleaned["trust_state"] = "quarantined_external_mcp"
            cleaned["quarantine_reason"] = "imported_external_mcp_requires_local_bind"
            quarantined_conns.append(f"conn:{cname}")
            conns_by_name[cname] = cleaned
            continue
        if c.get("kind") == "model_gateway":
            cleaned = _strip_secret_fields(c)
            cleaned["name"] = cname
            cleaned["ref"] = f"conn:{cname}"
            cleaned["read_only"] = True
            cleaned["quarantined"] = True
            cleaned["trust_state"] = "quarantined_external_model_gateway"
            cleaned["quarantine_reason"] = "imported_external_model_gateway_requires_local_bind"
            quarantined_conns.append(f"conn:{cname}")
            conns_by_name[cname] = cleaned
            continue
        if not c.get("path"):
            raise TargetFailure("malformed", "Each imported connection must include name and path", operation="import")
        cleaned = _strip_secret_fields(c)
        cleaned["name"] = cname
        cleaned["ref"] = f"conn:{cname}"
        cleaned["read_only"] = True
        rid = str(cleaned["root_id"]) if cleaned.get("root_id") else None
        rel_p = str(cleaned["path"]).strip()
        is_trusted = False
        reason = "imported_target_outside_trusted_roots"
        if rid is not None:
            rmeta = roots_by_id.get(rid)
            if rmeta and not rmeta.get("quarantined"):
                base = _real_path(Path(str(rmeta["path"])))
                cand = Path(rel_p)
                resolved = _real_path(cand if cand.is_absolute() else (base / cand))
                is_trusted = resolved.is_relative_to(base)
            else:
                reason = "imported_root_requires_local_bind_root"
        else:
            cand = Path(rel_p)
            resolved = _real_path(cand if cand.is_absolute() else (real_ws / cand))
            is_trusted = resolved.is_relative_to(real_ws)
        if is_trusted:
            cleaned.pop("quarantined", None)
            cleaned.pop("quarantine_reason", None)
            cleaned["trust_state"] = "workspace_or_trusted_root"
        else:
            cleaned["quarantined"] = True
            cleaned["trust_state"] = "quarantined_untrusted_target"
            cleaned["quarantine_reason"] = reason
            quarantined_conns.append(f"conn:{cname}")
        conns_by_name[cname] = cleaned

    roots = sorted(roots_by_id.values(), key=lambda x: str(x["root_id"]))
    conns = sorted(conns_by_name.values(), key=lambda x: str(x["name"]))
    updated = {
        "schema": CONNECTIONS_SCHEMA,
        "root_count": len(roots),
        "connection_count": len(conns),
        "updated_at_utc": utc_now_iso(),
        "roots": roots,
        "connections": conns,
    }
    _atomic_write_json(reg, updated)
    return {
        "schema": "portal_core.connections_import/1",
        "imported": True,
        "root_count": len(roots),
        "connection_count": len(conns),
        "quarantined_roots": sorted(set(quarantined_roots)),
        "quarantined_connections": sorted(set(quarantined_conns)),
        "skipped_roots": skipped_roots,
        "skipped_connections": skipped_conns,
        "registry_path": str(reg),
    }


def build_wiring_map(
    workspace_root: str | Path,
    *,
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Derive a live ``portal_core.kg_triples/1`` wiring map from the registry and health checks."""
    root = _resolve_root(workspace_root)
    doc = load_connections(root, registry_path=registry_path)
    health = connections_health(root, registry_path=registry_path)
    health_by_ref = {r["ref"]: r for r in health.get("results") or []}

    triples: list[dict[str, Any]] = []
    nodes: dict[str, dict[str, Any]] = {}
    degraded_refs: list[str] = []
    existence_only_refs: list[str] = []

    for r in doc.get("roots") or []:
        if not isinstance(r, dict) or not r.get("root_id"):
            continue
        rid = str(r["root_id"])
        node_id = f"root:{rid}"
        nodes[node_id] = {
            "id": node_id,
            "layer": "physical",
            "node_type": "declared_root",
            "read_only": bool(r.get("read_only", True)),
            "quarantined": bool(r.get("quarantined", False)),
            "max_files": r.get("max_files"),
            "max_bytes": r.get("max_bytes"),
        }
        triples.append({
            "subject": node_id,
            "predicate": "root_policy",
            "object": "quarantined" if r.get("quarantined") else ("read_only" if r.get("read_only", True) else "read_write"),
            "provenance": f"registry:{CONNECTIONS_SCHEMA}",
            "confidence": 1.0,
            "inferred": False,
        })

    for c in doc.get("connections") or []:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        ref = f"conn:{c['name']}"
        h = health_by_ref.get(ref) or {"healthy": False, "status": "degraded", "integrity_level": "failed"}
        status = str(h.get("status") or ("hash-verified" if h.get("healthy") else "degraded"))
        integrity_level = str(h.get("integrity_level") or ("hash-verified" if c.get("expected_sha256") else "existence-only"))
        if not h.get("healthy"):
            degraded_refs.append(ref)
        elif integrity_level == "existence-only":
            existence_only_refs.append(ref)
        nodes[ref] = {
            "id": ref,
            "layer": "digital",
            "node_type": (
                "external_mcp_gateway"
                if c.get("kind") == "mcp_gateway"
                else ("external_model_gateway" if c.get("kind") == "model_gateway" else "connection")
            ),
            "kind": str(c.get("kind") or "file"),
            "root_id": c.get("root_id"),
            "endpoint": c.get("endpoint"),
            "external": bool(c.get("external", False)),
            "status": status,
            "integrity_level": integrity_level,
        }
        if c.get("kind") == "mcp_gateway":
            prov = f"external:{c.get('name')}"
            triples.append({
                "subject": ref,
                "predicate": "bound_to_endpoint",
                "object": str(c.get("endpoint") or c.get("transport") or ""),
                "provenance": prov,
                "confidence": 1.0,
                "inferred": False,
            })
        else:
            prov = f"sha256:{h.get('sha256') or c.get('expected_sha256') or 'dir'}"
            triples.append({
                "subject": ref,
                "predicate": "bound_to_path",
                "object": str(c.get("path") or ""),
                "provenance": prov,
                "confidence": 1.0,
                "inferred": False,
            })
        triples.append({
            "subject": ref,
            "predicate": "connection_kind",
            "object": str(c.get("kind") or "file"),
            "provenance": prov,
            "confidence": 1.0,
            "inferred": False,
        })
        triples.append({
            "subject": ref,
            "predicate": "health_status",
            "object": status,
            "provenance": f"health:{health['digest'][:16]}",
            "confidence": 1.0,
            "inferred": False,
        })
        triples.append({
            "subject": ref,
            "predicate": "integrity_level",
            "object": integrity_level,
            "provenance": f"health:{health['digest'][:16]}",
            "confidence": 1.0,
            "inferred": False,
        })
        if c.get("root_id"):
            root_node = f"root:{c['root_id']}"
            triples.append({
                "subject": ref,
                "predicate": "mounted_in_root",
                "object": root_node,
                "provenance": prov,
                "confidence": 1.0,
                "inferred": False,
            })

    return {
        "schema": "portal_core.kg_triples/1",
        "map_schema": "portal_core.wiring_map/1",
        "healthy": health["healthy"],
        "all_hash_verified": health["all_hash_verified"],
        "status": health["status"],
        "node_count": len(nodes),
        "degraded_count": len(degraded_refs),
        "degraded_refs": degraded_refs,
        "existence_only_refs": existence_only_refs,
        "healthy_verified_count": health["healthy_verified_count"],
        "hash_verified_count": health["hash_verified_count"],
        "existence_only_count": health["existence_only_count"],
        "reachable_count": health["reachable_count"],
        "unreachable_count": health["unreachable_count"],
        "quarantined_count": health["quarantined_count"],
        "triple_count": len(triples),
        "nodes": sorted(nodes.values(), key=lambda x: x["id"]),
        "triples": triples,
    }
