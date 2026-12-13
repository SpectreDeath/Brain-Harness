"""Bounded I/O, structured target failures, and budget refusals for passive RE tooling.

Pure Python stdlib. Mirrors the REA v7.0 error vocabulary (`docs/reference/target-failures.md`
and `limits-and-recovery.md`): clients branch on ``failure_kind`` and ``retry_class``, never on messages.
"""

from __future__ import annotations

from dataclasses import dataclass
import errno
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys
from typing import Any, Callable, TypeVar

F = TypeVar("F", bound=Callable[..., Any])

# failure_kind -> (code, category, retry_class)
FAILURE_KINDS: dict[str, tuple[str, str, str]] = {
    "selection": ("invalid_request", "invalid_input", "change_first"),
    "unrecognized": ("unsupported_target", "unsupported_target", "never"),
    "unsupported": ("unsupported_target", "unsupported_target", "never"),
    "malformed": ("unsupported_target", "unsupported_target", "never"),
    "truncated": ("unsupported_target", "unsupported_target", "never"),
    "integrity": ("target_integrity_mismatch", "integrity_mismatch", "never"),
    "conflict": ("input_conflict", "invalid_input", "change_first"),
    "changed": ("artifact_changed", "integrity_mismatch", "same_call"),
    "access": ("access_denied", "unavailable", "change_first"),
    "io": ("host_io_failed", "execution_failure", "never"),
}
TRANSIENT_ERRNOS = frozenset(
    e for e in (errno.EAGAIN, errno.EINTR, errno.EBUSY, errno.ETIMEDOUT, errno.EMFILE, errno.ENFILE) if e
)

_MACHINE_PATH_RX = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\[^\\/\s]+[\\/]|/(?:home|Users|root)/)")


def configure_utf8_streams() -> None:
    """Force UTF-8 stdout/stderr on Windows so box-drawing and non-ASCII output never crashes."""
    if sys.platform != "win32":
        return
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def sanitize_path(path_value: str | os.PathLike[str], base_dir: Path | None = None) -> str:
    """Return a portable relative path (or basename) that never leaks drive letters or home dirs."""
    text = str(path_value)
    if not text or text.startswith("<"):
        return text
    p = Path(text)
    base = (base_dir or Path.cwd()).resolve()
    try:
        return p.resolve().relative_to(base).as_posix()
    except (ValueError, OSError):
        return p.name or text


def find_machine_paths(text: str) -> list[str]:
    """Locate machine-local path fragments (drive letters, UNC shares, home dirs) in text."""
    return [m.group(0) for m in _MACHINE_PATH_RX.finditer(text)]


class TargetFailure(Exception):
    """A target the reader cannot use as-is. ``failure_kind`` is the machine identifier."""

    def __init__(
        self,
        failure_kind: str,
        reason: str,
        *,
        operation: str = "",
        path: str | os.PathLike[str] | None = None,
        format: str | None = None,  # noqa: A002 - mirrors REA wire field name
        offset: int | None = None,
        field: str | None = None,
        partial_observation: dict[str, Any] | None = None,
        available_bytes: int | None = None,
        required_bytes: int | None = None,
        inputs: list[dict[str, str]] | None = None,
        related_operations: list[str] | None = None,
        integrity_check: str | None = None,
        transient: bool = False,
    ) -> None:
        if failure_kind not in FAILURE_KINDS:
            raise ValueError(f"Unknown failure_kind {failure_kind!r}; expected one of {sorted(FAILURE_KINDS)}")
        super().__init__(reason)
        self.failure_kind = failure_kind
        self.reason = reason
        self.operation = operation
        self.path = None if path is None else str(path)
        self.format = format
        self.offset = offset
        self.field = field
        self.partial_observation = partial_observation
        self.available_bytes = available_bytes
        self.required_bytes = required_bytes
        self.inputs = inputs
        self.related_operations = related_operations
        self.integrity_check = integrity_check
        self.transient = transient

    @property
    def code(self) -> str:
        return FAILURE_KINDS[self.failure_kind][0]

    @property
    def category(self) -> str:
        return FAILURE_KINDS[self.failure_kind][1]

    @property
    def retry_class(self) -> str:
        if self.failure_kind == "io":
            return "same_call" if self.transient else "never"
        return FAILURE_KINDS[self.failure_kind][2]

    @property
    def retryable(self) -> bool:
        return self.retry_class == "same_call"

    def to_dict(self, *, sanitize: bool = True) -> dict[str, Any]:
        details: dict[str, Any] = {
            "operation": self.operation or None,
            "path": (sanitize_path(self.path) if sanitize and self.path else self.path),
            "failure_kind": self.failure_kind,
            "format": self.format,
            "reason": self.reason,
            "offset": self.offset,
            "field": self.field,
            "partial_observation": self.partial_observation,
            "available_bytes": self.available_bytes,
            "required_bytes": self.required_bytes,
            "inputs": self.inputs,
            "related_operations": self.related_operations,
            "integrity_check": self.integrity_check,
        }
        return {
            "code": self.code,
            "category": self.category,
            "retryable": self.retryable,
            "retry_class": self.retry_class,
            "message": self.reason,
            "details": {k: v for k, v in details.items() if v is not None},
        }


class BudgetExceededError(Exception):
    """An operation needs more than a configured per-call allowance; says exactly what to raise."""

    def __init__(
        self,
        parameter: str,
        effective_value: int | float,
        required_value: int | float | None = None,
        *,
        operation: str = "",
        control_kind: str = "parameter",
    ) -> None:
        self.parameter = parameter
        self.effective_value = effective_value
        self.required_value = required_value
        self.operation = operation
        self.control_kind = control_kind
        if required_value is not None:
            msg = (
                f"{parameter} is {effective_value} but {required_value} is required; "
                f"raise {self.control} to at least {required_value}"
            )
        else:
            msg = (
                f"{parameter} is {effective_value} and was exceeded before a total could be measured; "
                f"raise {self.control}"
            )
        super().__init__(msg)

    @property
    def control(self) -> str:
        return "--" + self.parameter.replace("_", "-")

    def to_dict(self) -> dict[str, Any]:
        limit_obj: dict[str, Any] = {
            "control_kind": self.control_kind,
            "parameter": self.parameter,
            "effective_value": self.effective_value,
            "refusal": "limit",
            "control": self.control,
        }
        if self.required_value is not None:
            limit_obj["required_value"] = self.required_value
        details: dict[str, Any] = {
            "operation": self.operation or None,
            "limit": limit_obj,
        }
        return {
            "code": "resource_constraint",
            "category": "resource_constraint",
            "retryable": False,
            "retry_class": "change_first",
            "message": str(self),
            "details": {k: v for k, v in details.items() if v is not None},
        }


@dataclass(frozen=True, slots=True)
class Budgets:
    """Per-call allowances shared by every passive reader."""

    max_bytes: int = 64 * 1024 * 1024
    max_records: int = 10_000
    max_members: int = 10_000
    max_member_bytes: int = 16 * 1024 * 1024
    max_integer_text_bytes: int = 8 * 1024 * 1024
    max_decompress_bytes: int = 16 * 1024 * 1024

    def require(self, parameter: str, required: int | float, *, operation: str = "") -> None:
        effective = getattr(self, parameter)
        if required > effective:
            raise BudgetExceededError(parameter, effective, required, operation=operation)

    def to_dict(self) -> dict[str, int]:
        return {
            "max_bytes": self.max_bytes,
            "max_records": self.max_records,
            "max_members": self.max_members,
            "max_member_bytes": self.max_member_bytes,
            "max_integer_text_bytes": self.max_integer_text_bytes,
            "max_decompress_bytes": self.max_decompress_bytes,
        }


def enforce_integer_text_budget(payload: Any, *, max_integer_text_bytes: int = 8 * 1024 * 1024, operation: str = "serialize") -> int:
    """Measure integer/numeric text storage in parsed outputs and fail before amplification DoS."""
    stack = [payload]
    used = 0
    while stack:
        cur = stack.pop()
        if isinstance(cur, bool):
            continue
        if isinstance(cur, (int, float)):
            used += len(str(cur)) * 2  # UTF-16 code unit conservative estimate per REA spec
            if used > max_integer_text_bytes:
                raise BudgetExceededError("max_integer_text_bytes", max_integer_text_bytes, used, operation=operation)
        elif isinstance(cur, list):
            stack.extend(cur)
        elif isinstance(cur, dict):
            stack.extend(cur.values())
    return used


def _stat_target(path: Path, operation: str) -> os.stat_result:
    try:
        return path.stat()
    except FileNotFoundError as exc:
        raise TargetFailure("selection", "target does not exist", operation=operation, path=path) from exc
    except PermissionError as exc:
        raise TargetFailure("access", "host permissions denied the read", operation=operation, path=path) from exc
    except OSError as exc:
        raise TargetFailure(
            "io", f"host could not stat the target ({exc.strerror})", operation=operation, path=path,
            transient=exc.errno in TRANSIENT_ERRNOS,
        ) from exc


def bounded_read_bytes(path: str | os.PathLike[str], max_bytes: int, *, operation: str = "read") -> bytes:
    """Read a regular file fully under ``max_bytes`` and prove it did not change mid-read."""
    p = Path(path)
    st = _stat_target(p, operation)
    if not stat.S_ISREG(st.st_mode):
        raise TargetFailure("selection", "target is not a regular file", operation=operation, path=p)
    if st.st_size > max_bytes:
        raise BudgetExceededError("max_bytes", max_bytes, st.st_size, operation=operation)
    try:
        with open(p, "rb") as handle:
            data = handle.read(max_bytes + 1)
    except PermissionError as exc:
        raise TargetFailure("access", "host permissions denied the read", operation=operation, path=p) from exc
    except OSError as exc:
        raise TargetFailure(
            "io", f"host could not read the target ({exc.strerror})", operation=operation, path=p,
            transient=exc.errno in TRANSIENT_ERRNOS,
        ) from exc
    after = _stat_target(p, operation)
    if len(data) != st.st_size or (after.st_size, after.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
        raise TargetFailure(
            "changed", "file changed while it was read", operation=operation, path=p,
            integrity_check="read-coverage",
        )
    return data


def sha256_file(path: str | os.PathLike[str], max_bytes: int, *, operation: str = "hash") -> str:
    """Stream a SHA-256 under ``max_bytes`` without loading the file into memory."""
    p = Path(path)
    st = _stat_target(p, operation)
    if not stat.S_ISREG(st.st_mode):
        raise TargetFailure("selection", "target is not a regular file", operation=operation, path=p)
    if st.st_size > max_bytes:
        raise BudgetExceededError("max_bytes", max_bytes, st.st_size, operation=operation)
    digest = hashlib.sha256()
    total = 0
    try:
        with open(p, "rb") as handle:
            while chunk := handle.read(1024 * 1024):
                total += len(chunk)
                digest.update(chunk)
    except PermissionError as exc:
        raise TargetFailure("access", "host permissions denied the read", operation=operation, path=p) from exc
    except OSError as exc:
        raise TargetFailure("io", f"host could not read the target ({exc.strerror})", operation=operation, path=p) from exc
    after = _stat_target(p, operation)
    if total != st.st_size or (after.st_size, after.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
        raise TargetFailure("changed", "file changed while it was hashed", operation=operation, path=p, integrity_check="read-coverage")
    return digest.hexdigest()


def require_bytes(data: bytes, offset: int, length: int, *, format: str, field: str | None = None, path: str | None = None) -> memoryview:  # noqa: A002
    """Return ``data[offset:offset+length]`` or raise a ``truncated`` TargetFailure naming the field."""
    if offset < 0 or length < 0:
        raise TargetFailure("malformed", "negative offset or length", format=format, field=field, offset=offset, path=path)
    end = offset + length
    if end > len(data):
        raise TargetFailure(
            "truncated", f"bytes end before declared structure {field or ''}".strip(), format=format, field=field,
            offset=offset, available_bytes=max(len(data) - offset, 0), required_bytes=length, path=path,
        )
    return memoryview(data)[offset:end]


def unpack_at(fmt: str, data: bytes, offset: int, *, format: str, field: str | None = None, path: str | None = None) -> tuple[Any, ...]:  # noqa: A002
    """``struct.unpack_from`` that reports ``truncated`` instead of ``struct.error``."""
    size = struct.calcsize(fmt)
    require_bytes(data, offset, size, format=format, field=field, path=path)
    return struct.unpack_from(fmt, data, offset)


def read_cstring(data: bytes, offset: int, *, format: str, field: str | None = None, max_len: int = 4096) -> str:  # noqa: A002
    """Read a NUL-terminated string within bounds; never reads past ``max_len`` bytes."""
    if offset < 0 or offset >= len(data):
        raise TargetFailure("truncated", "string offset outside the file", format=format, field=field, offset=offset)
    end = data.find(b"\x00", offset, min(len(data), offset + max_len))
    if end < 0:
        raise TargetFailure("malformed", "unterminated string", format=format, field=field, offset=offset)
    return data[offset:end].decode("utf-8", errors="replace")


def emit_json(payload: Any, output: Path | None = None) -> None:
    """Print deterministic UTF-8 JSON and optionally mirror it to ``output``."""
    rendered = json.dumps(payload, indent=2, ensure_ascii=False)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered + "\n", encoding="utf-8")
    sys.stdout.write(rendered + "\n")


def guarded(fn: F) -> F:
    """Turn TargetFailure/BudgetExceededError into a structured JSON error on stderr and exit 1."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except (TargetFailure, BudgetExceededError) as exc:
            sys.stderr.write(json.dumps({"error": exc.to_dict()}, indent=2, ensure_ascii=False) + "\n")
            raise SystemExit(1) from exc

    return wrapper  # type: ignore[return-value]
