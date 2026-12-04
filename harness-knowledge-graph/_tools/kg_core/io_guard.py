"""Pure-stdlib bounded I/O, structured refusals, redaction, and CLI helpers for ``kg_core``."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import functools
import io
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

_MACHINE_PATH_RX = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\[^\\/\s]+[\\/]|/(?:home|Users|root)/)")

_SECRET_REDACT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("bearer_token", re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)([^\s\"',;]{6,})")),
    ("api_key_kv", re.compile(r"(?i)((?:api[_-]?key|access[_-]?token|secret[_-]?key|neo4j_password|password|passwd)\s*[:=]\s*[\"']?)([^\"'\s,;]{6,})")),
    ("neo4j_uri_auth", re.compile(r"(?i)(bolt(?:\+s|\+ssc)?://|neo4j(?:\+s|\+ssc)?://)([^:@/\s]+:[^@/\s]+@)")),
    ("private_key_pem", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----")),
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def configure_utf8_streams() -> None:
    """Force UTF-8 stdout/stderr on Windows so Unicode output never fails."""
    if sys.platform != "win32":
        return
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def sanitize_path(path_value: str | os.PathLike[str], base_dir: Path | None = None) -> str:
    """Return a portable relative path or basename without drive letters or home directories."""
    text = str(path_value)
    if not text or text.startswith("<") or text.startswith(("http://", "https://", "ev:", "kg:")):
        return text
    p = Path(text)
    base = (base_dir or Path.cwd()).resolve()
    try:
        return p.resolve().relative_to(base).as_posix()
    except (ValueError, OSError):
        return p.name or text


def find_machine_paths(text: str) -> list[str]:
    return [m.group(0) for m in _MACHINE_PATH_RX.finditer(text)]


def redact_sensitive_text(text: str) -> tuple[str, list[str]]:
    """Redact credentials, tokens, Neo4j URI passwords, and private keys."""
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


class TargetFailure(Exception):
    """Structured failure explaining why a KG target or source cannot be processed."""

    def __init__(
        self,
        failure_kind: str,
        reason: str,
        *,
        operation: str = "",
        path: str | os.PathLike[str] | None = None,
        format: str | None = None,  # noqa: A002
        field: str | None = None,
        available_bytes: int | None = None,
        required_bytes: int | None = None,
        integrity_check: str | None = None,
        transient: bool = False,
    ) -> None:
        if failure_kind not in FAILURE_KINDS:
            raise ValueError(f"Unknown failure_kind {failure_kind!r}")
        super().__init__(reason)
        self.failure_kind = failure_kind
        self.reason = reason
        self.operation = operation
        self.path = str(path) if path is not None else None
        self.format = format
        self.field = field
        self.available_bytes = available_bytes
        self.required_bytes = required_bytes
        self.integrity_check = integrity_check
        self.transient = transient

    @property
    def code(self) -> str:
        return FAILURE_KINDS[self.failure_kind][0]

    @property
    def category(self) -> str:
        return FAILURE_KINDS[self.failure_kind][1]

    @property
    def retryable(self) -> bool:
        return self.transient or FAILURE_KINDS[self.failure_kind][2]

    @property
    def retry_scope(self) -> str:
        return FAILURE_KINDS[self.failure_kind][3]

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": "error",
            "failure_kind": self.failure_kind,
            "code": self.code,
            "category": self.category,
            "retryable": self.retryable,
            "retry_scope": self.retry_scope,
            "reason": self.reason,
        }
        if self.operation:
            payload["operation"] = self.operation
        if self.path is not None:
            payload["path"] = sanitize_path(self.path)
        if self.format is not None:
            payload["format"] = self.format
        if self.field is not None:
            payload["field"] = self.field
        if self.available_bytes is not None:
            payload["available_bytes"] = self.available_bytes
        if self.required_bytes is not None:
            payload["required_bytes"] = self.required_bytes
        if self.integrity_check is not None:
            payload["integrity_check"] = self.integrity_check
        return payload


@dataclass(frozen=True, slots=True)
class Budgets:
    max_bytes: int = 8 * 1024 * 1024
    max_triples: int = 10_000
    max_rows: int = 10_000
    max_depth: int = 12
    max_cte_rows: int = 2_000
    max_nodes: int = 10_000


def bounded_read_bytes(path: str | os.PathLike[str], max_bytes: int, *, operation: str = "read") -> bytes:
    p = Path(path)
    if not p.exists():
        raise TargetFailure("access", f"Path does not exist: {sanitize_path(p)}", operation=operation, path=p)
    if not p.is_file():
        raise TargetFailure("selection", f"Expected a file, got directory/other: {sanitize_path(p)}", operation=operation, path=p)
    size = p.stat().st_size
    if size > max_bytes:
        raise TargetFailure(
            "truncated",
            f"File size {size} exceeds byte budget {max_bytes}",
            operation=operation,
            path=p,
            available_bytes=size,
            required_bytes=max_bytes,
        )
    try:
        return p.read_bytes()
    except OSError as exc:
        raise TargetFailure("io", f"Unable to read {sanitize_path(p)}: {exc}", operation=operation, path=p) from exc


def bounded_read_text(path: str | os.PathLike[str], max_bytes: int, *, operation: str = "read_text") -> str:
    raw = bounded_read_bytes(path, max_bytes, operation=operation)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace")


def bounded_read_json(path: str | os.PathLike[str], max_bytes: int, *, operation: str = "read_json") -> Any:
    text = bounded_read_text(path, max_bytes, operation=operation)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise TargetFailure("malformed", f"Invalid JSON in {sanitize_path(path)}: {exc}", operation=operation, path=path, format="json") from exc


def bounded_read_csv(path: str | os.PathLike[str], budgets: Budgets | None = None, *, operation: str = "read_csv") -> tuple[list[str], list[dict[str, str]], bool]:
    b = budgets or Budgets()
    text = bounded_read_text(path, b.max_bytes, operation=operation)
    reader = csv.DictReader(io.StringIO(text))
    headers = list(reader.fieldnames or [])
    if not headers:
        raise TargetFailure("malformed", f"CSV missing header row: {sanitize_path(path)}", operation=operation, path=path, format="csv")
    rows: list[dict[str, str]] = []
    truncated = False
    for row in reader:
        if len(rows) >= b.max_rows:
            truncated = True
            break
        rows.append({str(k): "" if v is None else str(v) for k, v in row.items() if k is not None})
    return headers, rows, truncated


def emit_json(payload: Any, output: Path | None = None) -> None:
    rendered = json.dumps(payload, indent=2, ensure_ascii=False)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)


def guarded(fn: F) -> F:
    """Wrap Click command functions so TargetFailure emits structured JSON and exits cleanly."""

    @functools.wraps(fn)
    def _wrapper(*args: Any, **kwargs: Any) -> Any:
        configure_utf8_streams()
        try:
            return fn(*args, **kwargs)
        except TargetFailure as exc:
            print(json.dumps(exc.to_dict(), indent=2, ensure_ascii=False), file=sys.stderr)
            raise SystemExit(2) from exc

    return _wrapper  # type: ignore[return-value]
