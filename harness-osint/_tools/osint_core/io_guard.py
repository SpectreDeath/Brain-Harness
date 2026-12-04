"""Bounded I/O, structured REA-compatible refusals, redaction, and safe HTTPS helpers for ``osint_core`` (stdlib only)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import functools
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import sys
import time
from typing import Any, Callable, TypeVar
from urllib.parse import urlparse
import urllib.error
import urllib.request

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
    "changed": ("artifact_changed", "integrity_mismatch", True, "same_call"),
    "io": ("host_io_failed", "execution_failure", False, "never"),
}

_MACHINE_PATH_RX = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\[^\\/\s]+[\\/]|/(?:home|Users|root)/)")

_SECRET_REDACT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("bearer_token", re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)([^\s\"',;]{6,})")),
    ("api_key_kv", re.compile(r"(?i)((?:api[_-]?key|access[_-]?token|secret[_-]?key|cookie|set-cookie|password|passwd)\s*[:=]\s*[\"']?)([^\"'\s,;]{6,})")),
    ("github_pat", re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{12,}|github_pat_[A-Za-z0-9_]{16,})\b")),
    ("aws_access_key", re.compile(r"\b(AKIA[0-9A-Z]{16})\b")),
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
    if not text or text.startswith("<") or text.startswith(("http://", "https://")):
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
    """Redact credentials, cookies, bearer tokens, and private keys; return ``(redacted, rule_hits)``."""
    out = text
    hits: list[str] = []
    for name, rx in _SECRET_REDACT_RULES:
        if name in ("github_pat", "aws_access_key", "private_key_pem"):
            if rx.search(out):
                hits.append(name)
                out = rx.sub(f"<REDACTED:{name}>", out)
        else:
            if rx.search(out):
                hits.append(name)
                out = rx.sub(rf"\1<REDACTED:{name}>", out)
    return out, hits


class TargetFailure(Exception):
    """Structured failure explaining why an OSINT target or source cannot be processed."""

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
        status_code: int | None = None,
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
        self.status_code = status_code

    @property
    def code(self) -> str:
        return FAILURE_KINDS[self.failure_kind][0]

    @property
    def category(self) -> str:
        return FAILURE_KINDS[self.failure_kind][1]

    @property
    def retryable(self) -> bool:
        if self.failure_kind == "io" and self.transient:
            return True
        return FAILURE_KINDS[self.failure_kind][2]

    @property
    def retry_class(self) -> str:
        if self.failure_kind == "io" and self.transient:
            return "same_call"
        return FAILURE_KINDS[self.failure_kind][3]

    def to_dict(self, *, sanitize_paths: bool = True) -> dict[str, Any]:
        target_path = sanitize_path(self.path) if (self.path and sanitize_paths) else self.path
        details = {
            "failure_kind": self.failure_kind,
            "operation": self.operation or None,
            "path": target_path,
            "format": self.format,
            "field": self.field,
            "available_bytes": self.available_bytes,
            "required_bytes": self.required_bytes,
            "integrity_check": self.integrity_check,
            "status_code": self.status_code,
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
    """Raised when an operation exceeds a configured per-call resource budget."""

    def __init__(
        self,
        parameter: str,
        effective_value: int | float,
        required_value: int | float | None = None,
        *,
        operation: str = "",
    ) -> None:
        self.parameter = parameter
        self.effective_value = effective_value
        self.required_value = required_value
        self.operation = operation
        if required_value is not None:
            msg = f"{parameter} is {effective_value} but {required_value} is required; raise {self.control} to at least {required_value}"
        else:
            msg = f"{parameter} is {effective_value} and was exceeded before total measurement; raise {self.control}"
        super().__init__(msg)

    @property
    def control(self) -> str:
        return "--" + self.parameter.replace("_", "-")

    def to_dict(self) -> dict[str, Any]:
        limit_obj: dict[str, Any] = {
            "parameter": self.parameter,
            "effective_value": self.effective_value,
            "control": self.control,
        }
        if self.required_value is not None:
            limit_obj["required_value"] = self.required_value
        return {
            "code": "budget_exceeded",
            "category": "budget_exceeded",
            "retryable": False,
            "retry_class": "change_first",
            "message": str(self),
            "details": {
                "operation": self.operation or None,
                "limit": limit_obj,
            },
        }


@dataclass(frozen=True, slots=True)
class Budgets:
    max_bytes: int = 64 * 1024 * 1024
    max_records: int = 10_000
    max_members: int = 10_000
    max_fetch_bytes: int = 4 * 1024 * 1024
    max_decompress_bytes: int = 16 * 1024 * 1024
    timeout_seconds: float = 15.0
    max_redirects: int = 5
    min_host_interval_seconds: float = 0.0
    cache_dir: str | None = None
    cache_ttl_seconds: int = 3600

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_bytes": self.max_bytes,
            "max_records": self.max_records,
            "max_members": self.max_members,
            "max_fetch_bytes": self.max_fetch_bytes,
            "max_decompress_bytes": self.max_decompress_bytes,
            "timeout_seconds": self.timeout_seconds,
            "max_redirects": self.max_redirects,
            "min_host_interval_seconds": self.min_host_interval_seconds,
            "cache_ttl_seconds": self.cache_ttl_seconds,
        }


_LAST_HOST_FETCH: dict[str, float] = {}


def _is_public_ip(ip_text: str) -> bool:
    ip = ipaddress.ip_address(ip_text)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    ):
        return False
    return True


def validate_public_http_url(url: str, *, operation: str = "http_get") -> str:
    """Validate http(s) URL, forbid embedded credentials, and block loopback/RFC1918/metadata SSRF targets."""
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        raise TargetFailure("selection", f"Only http:// or https:// URLs with host are permitted (got {url!r})", operation=operation)
    if parsed.username or parsed.password:
        raise TargetFailure("selection", "Embedded URL credentials are not permitted", operation=operation)

    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    try:
        ipaddress.ip_address(host)
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise TargetFailure("io", f"DNS resolution failed for {host}: {exc}", operation=operation, transient=True) from exc
        resolved = [info[4][0] for info in infos if info and len(info) >= 5 and info[4]]
        if not resolved:
            raise TargetFailure("io", f"No addresses resolved for {host}", operation=operation, transient=True)
        for ip_str in resolved:
            if not _is_public_ip(ip_str):
                raise TargetFailure("access", f"Blocked non-public SSRF address {ip_str} for host {host}", operation=operation)
    else:
        if not _is_public_ip(host):
            raise TargetFailure("access", f"Blocked non-public SSRF literal address {host}", operation=operation)
    return host.lower()


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Enforce hop caps and re-run SSRF IP checks on every HTTP redirect target."""

    def __init__(self, *, max_redirects: int, operation: str) -> None:
        self.max_redirects = max_redirects
        self.operation = operation
        self.redirects_seen = 0

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        self.redirects_seen += 1
        if self.redirects_seen > self.max_redirects:
            raise TargetFailure(
                "access",
                f"Exceeded max_redirects={self.max_redirects} redirecting to {newurl}",
                operation=self.operation,
            )
        validate_public_http_url(newurl, operation=self.operation)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def bounded_read_bytes(path: str | os.PathLike[str], max_bytes: int, *, operation: str = "read") -> bytes:
    """Read a regular local file atomically inside ``max_bytes``, checking TOCTOU mutations."""
    p = Path(path)
    if not p.exists():
        raise TargetFailure("selection", f"Target does not exist: {sanitize_path(p)}", operation=operation, path=p)
    if p.is_dir():
        raise TargetFailure("conflict", f"Expected file, got directory: {sanitize_path(p)}", operation=operation, path=p)
    try:
        st_before = p.stat()
        if st_before.st_size > max_bytes:
            raise BudgetExceededError("max_bytes", max_bytes, st_before.st_size, operation=operation)
        data = p.read_bytes()
        st_after = p.stat()
    except OSError as exc:
        raise TargetFailure("io", f"Failed reading {sanitize_path(p)}: {exc}", operation=operation, path=p) from exc
    if st_before.st_size != st_after.st_size or st_before.st_mtime_ns != st_after.st_mtime_ns:
        raise TargetFailure("changed", "Target changed during read", operation=operation, path=p, transient=True)
    if len(data) > max_bytes:
        raise BudgetExceededError("max_bytes", max_bytes, len(data), operation=operation)
    return data


def sha256_file(path: str | os.PathLike[str], max_bytes: int, *, operation: str = "hash") -> str:
    data = bounded_read_bytes(path, max_bytes, operation=operation)
    return hashlib.sha256(data).hexdigest()


def bounded_http_get(
    url: str,
    *,
    budgets: Budgets | None = None,
    accept: str = "application/json, text/plain, */*",
    operation: str = "http_get",
    user_agent: str = "harness-osint/1.0 (+passive-public-osint)",
    cache_dir: str | Path | None = None,
    cache_ttl_seconds: int | None = None,
) -> dict[str, Any]:
    """Perform a strictly SSRF-validated, bounded, optionally cached passive HTTP/HTTPS GET."""
    b = budgets or Budgets()
    eff_cache_dir = cache_dir if cache_dir is not None else b.cache_dir
    eff_ttl = b.cache_ttl_seconds if cache_ttl_seconds is None else cache_ttl_seconds
    host = validate_public_http_url(url, operation=operation)

    cache_meta_p: Path | None = None
    cache_body_p: Path | None = None
    if eff_cache_dir is not None:
        cdir = Path(eff_cache_dir)
        key = hashlib.sha256(f"{accept}|{url}".encode("utf-8")).hexdigest()
        cache_meta_p = cdir / f"{key}.meta.json"
        cache_body_p = cdir / f"{key}.body.bin"
        if cache_meta_p.is_file() and cache_body_p.is_file():
            try:
                meta = json.loads(cache_meta_p.read_text(encoding="utf-8"))
                age = time.time() - float(meta.get("fetched_epoch") or 0.0)
                if 0.0 <= age <= eff_ttl:
                    body = cache_body_p.read_bytes()
                    return {
                        "url": str(meta.get("url") or url),
                        "status_code": int(meta.get("status_code") or 200),
                        "headers": dict(meta.get("headers") or {}),
                        "body": body,
                        "truncated": bool(meta.get("truncated")),
                        "fetched_at_utc": str(meta.get("fetched_at_utc") or utc_now_iso()),
                        "cached": True,
                        "cache_age_seconds": round(age, 2),
                    }
            except (OSError, ValueError, json.JSONDecodeError):
                pass

    if b.min_host_interval_seconds > 0:
        prev = _LAST_HOST_FETCH.get(host)
        if prev is not None:
            wait_s = b.min_host_interval_seconds - (time.monotonic() - prev)
            if wait_s > 0:
                time.sleep(min(wait_s, 10.0))

    req = urllib.request.Request(url, method="GET", headers={"User-Agent": user_agent, "Accept": accept})
    parsed = urlparse(url)
    ctx = ssl.create_default_context() if parsed.scheme.lower() == "https" else None
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ctx),
        _SafeRedirectHandler(max_redirects=b.max_redirects, operation=operation),
    )
    try:
        _LAST_HOST_FETCH[host] = time.monotonic()
        with opener.open(req, timeout=b.timeout_seconds) as resp:
            status_code = int(getattr(resp, "status", 200) or 200)
            headers = {k.lower(): v for k, v in resp.headers.items()}
            raw = resp.read(b.max_fetch_bytes + 1)
            truncated = len(raw) > b.max_fetch_bytes
            if truncated:
                raw = raw[: b.max_fetch_bytes]
            fetched_utc = utc_now_iso()
            result = {
                "url": str(resp.geturl() or url),
                "status_code": status_code,
                "headers": headers,
                "body": raw,
                "truncated": truncated,
                "fetched_at_utc": fetched_utc,
                "cached": False,
            }
            if cache_meta_p is not None and cache_body_p is not None and status_code == 200:
                cache_meta_p.parent.mkdir(parents=True, exist_ok=True)
                cache_body_p.write_bytes(raw)
                cache_meta_p.write_text(
                    json.dumps({
                        "url": result["url"],
                        "status_code": status_code,
                        "headers": headers,
                        "truncated": truncated,
                        "fetched_at_utc": fetched_utc,
                        "fetched_epoch": time.time(),
                    }, indent=2),
                    encoding="utf-8",
                )
            return result
    except TargetFailure:
        raise
    except urllib.error.HTTPError as exc:
        sc = int(exc.code)
        transient = sc in (408, 425, 429, 500, 502, 503, 504)
        kind = "access" if sc in (401, 403) else ("selection" if sc == 404 else "io")
        retry_after = exc.headers.get("Retry-After") if exc.headers else None
        extra = f" (Retry-After={retry_after})" if retry_after else ""
        raise TargetFailure(kind, f"HTTP {sc} fetching {url}{extra}", operation=operation, status_code=sc, transient=transient) from exc
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ssl.SSLError) as exc:
        raise TargetFailure("io", f"Network/HTTP error fetching {url}: {exc}", operation=operation, transient=True) from exc


def emit_json(payload: Any, output: Path | None = None) -> None:
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


def guarded(fn: F) -> F:
    """Wrap Click CLI entrypoints to emit structured JSON errors for TargetFailure / BudgetExceededError."""

    @functools.wraps(fn)
    def _wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except TargetFailure as exc:
            print(json.dumps({"error": exc.to_dict()}, indent=2, ensure_ascii=False), file=sys.stderr)
            raise SystemExit(1) from exc
        except BudgetExceededError as exc:
            print(json.dumps({"error": exc.to_dict()}, indent=2, ensure_ascii=False), file=sys.stderr)
            raise SystemExit(1) from exc

    return _wrapper  # type: ignore[return-value]
