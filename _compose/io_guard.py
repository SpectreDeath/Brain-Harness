"""Pure-stdlib bounded I/O, path confinement, structured failures, and CLI helpers for ``_compose``."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timezone
import functools
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any, Callable, TypeVar

from .contracts import (
    canonical_json as canonical_json,
    sha256_hex as sha256_hex,
    utc_now_iso as utc_now_iso,
)

F = TypeVar("F", bound=Callable[..., Any])
_TOKEN_RX = re.compile(r"[a-z0-9]+")


def tokenize_terms(
    text: str,
    *,
    stopwords: Collection[str] = (),
    min_len: int = 2,
) -> list[str]:
    """Extract lowercase alphanumeric tokens preserving order with optional stopword filtering."""
    if not stopwords:
        return [t for t in _TOKEN_RX.findall(text.lower()) if len(t) >= min_len]
    stop = stopwords if isinstance(stopwords, (frozenset, set)) else frozenset(stopwords)
    return [t for t in _TOKEN_RX.findall(text.lower()) if len(t) >= min_len and t not in stop]


def tokenize_term_set(
    text: str,
    *,
    stopwords: Collection[str] = (),
    min_len: int = 2,
) -> set[str]:
    """Extract unique lowercase alphanumeric tokens with optional stopword filtering."""
    return set(tokenize_terms(text, stopwords=stopwords, min_len=min_len))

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


def parse_iso_utc(ts: str | None) -> datetime:
    """Parse an ISO-8601 timestamp cleanly into timezone-aware UTC datetime."""
    if not ts:
        return datetime.now(timezone.utc)
    clean = ts.strip()
    if clean.endswith("Z"):
        clean = clean[:-1] + "+00:00"
    dt = datetime.fromisoformat(clean)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _atomic_write_str(path: str | Path, rendered: str) -> None:
    p = assert_confined_path(Path(path), operation="atomic_write")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=p.parent,
            prefix=f".{p.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(rendered)
        os.replace(tmp_path, p)
    except BaseException:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_text(path: str | Path, text: str) -> None:
    """Atomically write UTF-8 text to disk via unique sibling temp file rename."""
    _atomic_write_str(path, text)


def atomic_write_json(path: str | Path, payload: Any, *, indent: int = 2) -> None:
    """Atomically write formatted JSON to disk via unique sibling temp file rename."""
    _atomic_write_str(path, json.dumps(payload, indent=indent, ensure_ascii=False) + "\n")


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
    if not text or text.startswith("<") or text.startswith(("http://", "https://", "ev:", "compb:")):
        return text
    p = Path(text)
    base = (base_dir or Path.cwd()).resolve()
    try:
        return p.resolve().relative_to(base).as_posix()
    except (ValueError, OSError):
        return p.name or text


class ComposeFailure(Exception):
    """Structured failure explaining why a harness composition step cannot proceed."""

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
    max_bytes: int = 64 * 1024 * 1024
    max_steps: int = 64
    step_timeout_seconds: int = 120
    max_records: int = 10_000


def assert_confined_path(candidate: Path, allowed_root: Path | None = None, *, operation: str = "path_check") -> Path:
    """Reject directory traversal tokens and any target pointing inside ``Brain Harness`` or sensitive dotfiles."""
    raw_parts = Path(candidate).parts
    if ".." in raw_parts:
        raise ComposeFailure("access", f"Path traversal ('..') is forbidden: {candidate}", operation=operation, path=candidate)
    resolved = candidate.resolve()
    if any(part.lower() == "brain harness" for part in resolved.parts):
        raise ComposeFailure("access", f"Refusing path inside protected Brain Harness tree: {sanitize_path(resolved)}", operation=operation, path=resolved)
    if any(part.lower() in (".git", ".env") or part.lower().startswith(".env.") for part in resolved.parts):
        raise ComposeFailure("access", f"Refusing path inside protected credential/VCS target: {sanitize_path(resolved)}", operation=operation, path=resolved)
    if allowed_root is not None:
        root_res = allowed_root.resolve()
        if resolved != root_res and root_res not in resolved.parents:
            raise ComposeFailure("access", f"Path escapes allowed root {root_res.name}", operation=operation, path=resolved)
    return resolved


def discover_harness_dirs(
    workspace_root: str | os.PathLike[str],
    *,
    require_non_empty: bool = False,
    operation: str = "discover_harnesses",
) -> list[Path]:
    """Return sorted ``harness-*`` workspace directories under ``workspace_root``."""
    root = Path(workspace_root).resolve()
    if not root.is_dir():
        if require_non_empty:
            raise ComposeFailure("access", f"No harness-* directories found under {root}", operation=operation, path=root)
        return []
    dirs = sorted(
        p
        for p in root.iterdir()
        if not p.is_symlink() and p.is_dir() and p.name.startswith("harness-") and p.resolve().parent == root
    )
    if require_non_empty and not dirs:
        raise ComposeFailure("access", f"No harness-* directories found under {root}", operation=operation, path=root)
    return dirs


def recipe_content_sha256(recipe: Any) -> str:
    """Compute canonical SHA-256 of a recipe excluding mutable receipt-tracking meta fields.

    Stripping ``meta.last_receipt_id`` and ``meta.last_verified_utc`` prevents circular
    hashing when ``refresh_recipes`` writes back verified metadata.
    """
    if isinstance(recipe, dict):
        body = dict(recipe)
        meta = body.get("meta")
        if isinstance(meta, dict):
            clean_meta = {k: v for k, v in meta.items() if k not in {"last_receipt_id", "last_verified_utc"}}
            body["meta"] = clean_meta
        return sha256_hex(canonical_json(body))
    return sha256_hex(canonical_json(recipe))


def bounded_read_bytes(path: str | os.PathLike[str], max_bytes: int, *, operation: str = "read") -> bytes:
    p = Path(path)
    if not p.exists():
        raise ComposeFailure("access", f"Path does not exist: {sanitize_path(p)}", operation=operation, path=p)
    if not p.is_file():
        raise ComposeFailure("selection", f"Expected file, got other: {sanitize_path(p)}", operation=operation, path=p)
    size = p.stat().st_size
    if size > max_bytes:
        raise ComposeFailure("truncated", f"File size {size} exceeds budget {max_bytes}", operation=operation, path=p)
    try:
        return p.read_bytes()
    except OSError as exc:
        raise ComposeFailure("io", f"Unable to read {sanitize_path(p)}: {exc}", operation=operation, path=p) from exc


def bounded_read_text(path: str | os.PathLike[str], max_bytes: int, *, operation: str = "read_text") -> str:
    return bounded_read_bytes(path, max_bytes, operation=operation).decode("utf-8", errors="replace")


def bounded_read_json(path: str | os.PathLike[str], max_bytes: int, *, operation: str = "read_json") -> Any:
    text = bounded_read_text(path, max_bytes, operation=operation)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ComposeFailure("malformed", f"Invalid JSON in {sanitize_path(path)}: {exc}", operation=operation, path=path, format="json") from exc


def parse_json_stdout(stdout_raw: str, *, label: str = "step", operation: str = "run_recipe") -> Any:
    """Parse canonical JSON stdout, salvaging leading log chatter or markdown fences deterministically."""
    text = stdout_raw.strip()
    if not text:
        raise ComposeFailure("malformed", f"Step {label!r} emitted empty stdout", operation=operation)
    try:
        return json.loads(text)
    except Exception:
        pass
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fence:
        candidate = fence.group(1).strip()
        try:
            return json.loads(candidate)
        except Exception:
            pass
    for idx, ch in enumerate(text):
        if ch in "{[":
            try:
                return json.loads(text[idx:])
            except Exception:
                continue
    raise ComposeFailure("malformed", f"Step {label!r} did not emit valid JSON on stdout", operation=operation)


def emit_json(payload: Any, output: Path | None = None) -> None:
    rendered = json.dumps(payload, indent=2, ensure_ascii=False)
    if output is not None:
        safe_out = assert_confined_path(Path(output), operation="emit_json")
        atomic_write_text(safe_out, rendered + "\n")
    else:
        print(rendered)


def guarded(fn: F) -> F:
    @functools.wraps(fn)
    def _wrapper(*args: Any, **kwargs: Any) -> Any:
        configure_utf8_streams()
        try:
            return fn(*args, **kwargs)
        except ComposeFailure as exc:
            print(json.dumps(exc.to_dict(), indent=2, ensure_ascii=False), file=sys.stderr)
            raise SystemExit(2) from exc

    return _wrapper  # type: ignore[return-value]
