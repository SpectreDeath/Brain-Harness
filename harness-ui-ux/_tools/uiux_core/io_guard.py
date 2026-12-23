"""Layer 0: Bounds, path confinement, structured failures, canonical JSON & SHA-256 helpers (pure stdlib)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Any


DEFAULT_MAX_BYTES = 4 * 1024 * 1024
DEFAULT_MAX_FILES = 500
DEFAULT_MAX_DEPTH = 12


@dataclass(slots=True, frozen=True)
class Budgets:
    max_bytes: int = DEFAULT_MAX_BYTES
    max_files: int = DEFAULT_MAX_FILES
    max_depth: int = DEFAULT_MAX_DEPTH


class TargetFailure(RuntimeError):
    """Structured domain failure with failure_kind matching harness conventions."""

    def __init__(self, failure_kind: str, reason: str, *, operation: str = "") -> None:
        super().__init__(reason)
        self.failure_kind = failure_kind
        self.reason = reason
        self.operation = operation


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def normalized_text_sha256(path: Path) -> str:
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    return sha256_hex(raw)


def real_path(path: str | Path) -> Path:
    return Path(os.path.realpath(str(path)))


def confine_path(root: str | Path, raw_path: str | Path, *, operation: str = "confine_path") -> Path:
    """Resolve raw_path relative to root (or absolute) and reject escapes or symlink escapes."""
    root_real = real_path(root)
    candidate = Path(raw_path)
    joined = candidate if candidate.is_absolute() else (root_real / candidate)
    resolved = real_path(joined)
    if not resolved.is_relative_to(root_real):
        raise TargetFailure(
            "access",
            f"Path escapes confined root {root_real}: {raw_path}",
            operation=operation,
        )
    return resolved


def bounded_read_bytes(path: str | Path, max_bytes: int = DEFAULT_MAX_BYTES) -> bytes:
    p = Path(path)
    if not p.is_file():
        raise TargetFailure("selection", f"File not found: {p}", operation="bounded_read_bytes")
    size = p.stat().st_size
    if size > max_bytes:
        raise TargetFailure("selection", f"File exceeds {max_bytes} bytes: {p}", operation="bounded_read_bytes")
    return p.read_bytes()


def bounded_read_text(path: str | Path, max_bytes: int = DEFAULT_MAX_BYTES) -> str:
    raw = bounded_read_bytes(path, max_bytes=max_bytes)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TargetFailure("malformed", f"File is not valid UTF-8: {path}", operation="bounded_read_text") from exc


def bounded_read_json(path: str | Path, max_bytes: int = DEFAULT_MAX_BYTES) -> Any:
    text = bounded_read_text(path, max_bytes=max_bytes)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise TargetFailure("malformed", f"Invalid JSON in {path}: {exc}", operation="bounded_read_json") from exc
