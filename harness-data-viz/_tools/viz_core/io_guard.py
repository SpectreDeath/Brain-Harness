"""Layer 0: Bounds, structured failures, canonical JSON & SHA-256 helpers (100% pure stdlib)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any


@dataclass(slots=True, frozen=True)
class Budgets:
    """Hard ceilings that keep every analysis bounded regardless of input size."""

    max_bytes: int = 8 * 1024 * 1024
    max_rows: int = 100_000
    max_columns: int = 128
    max_charts: int = 12
    max_scatter_points: int = 500
    max_categories: int = 12


class TargetFailure(RuntimeError):
    """Structured refusal explaining why a dataset or spec cannot be analyzed."""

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


DEFAULT_MAX_BYTES = 8 * 1024 * 1024


def bounded_read_text(path: str | Path, max_bytes: int = DEFAULT_MAX_BYTES, *, operation: str = "bounded_read_text") -> str:
    p = Path(path)
    if not p.is_file():
        raise TargetFailure("selection", f"File not found: {p.name}", operation=operation)
    if p.stat().st_size > max_bytes:
        raise TargetFailure("selection", f"File exceeds {max_bytes} bytes: {p.name}", operation=operation)
    return p.read_text(encoding="utf-8-sig")


def bounded_read_json(path: str | Path, max_bytes: int = DEFAULT_MAX_BYTES) -> Any:
    text = bounded_read_text(path, max_bytes, operation="bounded_read_json")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise TargetFailure("malformed", f"Invalid JSON in {Path(path).name}: {exc.msg}", operation="bounded_read_json") from exc
