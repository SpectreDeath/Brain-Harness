"""Pure-stdlib bounded I/O, structured refusals, secret redaction, and CLI helpers for ``elec_core``."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Callable, TypeVar

F = TypeVar("F", bound=Callable[..., Any])

FAILURE_KINDS: dict[str, tuple[str, str, bool, str]] = {
    "selection": ("invalid_request", "invalid_input", False, "change_first"),
    "conflict": ("input_conflict", "invalid_input", False, "change_first"),
    "access": ("access_denied", "unavailable", False, "change_first"),
    "unrecognized": ("unsupported_target", "unsupported_target", False, "never"),
    "unsupported": ("unsupported_target", "unsupported_target", False, "never"),
    "malformed": ("unsupported_target", "unsupported_target", False, "never"),
    "truncated": ("unsupported_target", "unsupported_target", False, "never"),
    "integrity": ("target_integrity_mismatch", "integrity_mismatch", False, "never"),
    "io": ("host_io_failed", "execution_failure", False, "never"),
}

_SECRET_REDACT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("bearer_token", re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)([^\s\"',;]{6,})")),
    ("api_key_kv", re.compile(r"(?i)((?:api[_-]?key|access[_-]?token|secret[_-]?key|altium_token|jlcpcb_token|password)\s*[:=]\s*[\"']?)([^\"'\s,;]{6,})")),
    ("private_key_pem", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----")),
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def configure_utf8_streams() -> None:
    if sys.platform != "win32":
        return
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def sanitize_path(path_value: str | os.PathLike[str], base_dir: Path | None = None) -> str:
    text = str(path_value)
    if not text or text.startswith("<") or text.startswith(("http://", "https://", "ev:", "elecb:")):
        return text
    p = Path(text)
    base = (base_dir or Path.cwd()).resolve()
    try:
        return p.resolve().relative_to(base).as_posix()
    except (ValueError, OSError):
        return p.name or text


def redact_sensitive_text(text: str) -> tuple[str, list[str]]:
    out = text
    hits: list[str] = []
    for name, rx in _SECRET_REDACT_RULES:
        if name == "private_key_pem":
            if rx.search(out):
                hits.append(name)
                out = rx.sub(f"<REDACTED:{name}>", out)
        else:
            if rx.search(out):
                hits.append(name)
                out = rx.sub(rf"\1<REDACTED:{name}>", out)
    return out, hits


class BudgetExceededError(RuntimeError):
    """Raised when a bounded solver or parser exceeds safety budgets."""


class TargetFailure(Exception):
    """Structured failure explaining why an electronics target, circuit, or BOM was refused."""

    def __init__(
        self,
        failure_kind: str,
        reason: str,
        *,
        operation: str = "",
        path: str | os.PathLike[str] | None = None,
        format: str | None = None,  # noqa: A002
        integrity_check: str | None = None,
    ) -> None:
        if failure_kind not in FAILURE_KINDS:
            raise ValueError(f"Unknown failure_kind {failure_kind!r}")
        super().__init__(reason)
        self.failure_kind = failure_kind
        self.reason = reason
        self.operation = operation
        self.path = str(path) if path is not None else None
        self.format = format
        self.integrity_check = integrity_check

    def to_dict(self) -> dict[str, Any]:
        code, category, retryable, retry_scope = FAILURE_KINDS[self.failure_kind]
        payload: dict[str, Any] = {
            "status": "error",
            "failure_kind": self.failure_kind,
            "code": code,
            "category": category,
            "retryable": retryable,
            "retry_scope": retry_scope,
            "reason": self.reason,
        }
        if self.operation:
            payload["operation"] = self.operation
        if self.path is not None:
            payload["path"] = sanitize_path(self.path)
        if self.format is not None:
            payload["format"] = self.format
        if self.integrity_check is not None:
            payload["integrity_check"] = self.integrity_check
        return payload


@dataclass(frozen=True, slots=True)
class Budgets:
    max_bytes: int = 8 * 1024 * 1024
    max_nodes: int = 64
    max_components: int = 256
    max_time_steps: int = 5_000
    max_freq_points: int = 500
    max_records: int = 10_000


def bounded_read_bytes(path: str | os.PathLike[str], max_bytes: int, *, operation: str = "read") -> bytes:
    p = Path(path)
    if not p.exists():
        raise TargetFailure("access", f"Path does not exist: {sanitize_path(p)}", operation=operation, path=p)
    if not p.is_file():
        raise TargetFailure("selection", f"Expected file, got other: {sanitize_path(p)}", operation=operation, path=p)
    size = p.stat().st_size
    if size > max_bytes:
        raise TargetFailure("truncated", f"File size {size} exceeds budget {max_bytes}", operation=operation, path=p)
    try:
        return p.read_bytes()
    except OSError as exc:
        raise TargetFailure("io", f"Unable to read {sanitize_path(p)}: {exc}", operation=operation, path=p) from exc


def bounded_read_text(path: str | os.PathLike[str], max_bytes: int, *, operation: str = "read_text") -> str:
    return bounded_read_bytes(path, max_bytes, operation=operation).decode("utf-8", errors="replace")


def bounded_read_json(path: str | os.PathLike[str], max_bytes: int, *, operation: str = "read_json") -> Any:
    text = bounded_read_text(path, max_bytes, operation=operation)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise TargetFailure("malformed", f"Invalid JSON in {sanitize_path(path)}: {exc}", operation=operation, path=path, format="json") from exc


def emit_json(payload: Any, output: Path | None = None) -> None:
    rendered = json.dumps(payload, indent=2, ensure_ascii=False)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)


def guarded(fn: F) -> F:
    @functools.wraps(fn)
    def _wrapper(*args: Any, **kwargs: Any) -> Any:
        configure_utf8_streams()
        try:
            return fn(*args, **kwargs)
        except TargetFailure as exc:
            print(json.dumps(exc.to_dict(), indent=2, ensure_ascii=False), file=sys.stderr)
            raise SystemExit(2) from exc

    return _wrapper  # type: ignore[return-value]
