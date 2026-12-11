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
    max_bytes: int = 8 * 1024 * 1024


class TargetFailure(RuntimeError):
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


def bounded_read_json(path: str | Path, max_bytes: int = 8 * 1024 * 1024) -> Any:
    p = Path(path)
    if p.stat().st_size > max_bytes:
        raise TargetFailure("selection", f"File exceeds {max_bytes} bytes: {p}", operation="bounded_read_json")
    return json.loads(p.read_text(encoding="utf-8"))
