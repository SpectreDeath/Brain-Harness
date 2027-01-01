"""Bounded, SSRF-guarded stdlib HTTP transport for the model-chat bench.

Every outbound model call and health probe goes through :func:`http_request`. Policy is explicit data:
``loopback`` endpoints must resolve only to loopback addresses, ``external`` endpoints must be https on an
allowlisted host resolving only to public addresses. Redirects are never followed off-allowlist, responses
are size- and time-bounded, and anything unparseable is reported as an error with a named reason
(never as success). The resolved address is connected to directly so DNS cannot change between check
and use. Secrets are passed in ``headers`` by the caller at call time and are never logged or returned.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import http.client
import ipaddress
import socket
import ssl
import time
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit

DEFAULT_TIMEOUT_S = 30.0
DEFAULT_MAX_BYTES = 4 * 1024 * 1024
MAX_REDIRECTS = 2
LOOPBACK_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1"})
_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")


@dataclass(frozen=True)
class HostPolicy:
    """Where a request may go. ``mode`` is ``loopback`` or ``external``."""

    mode: str
    allowed_hosts: frozenset[str] = frozenset()


@dataclass
class HttpRequest:
    url: str
    policy: HostPolicy
    method: str = "GET"
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes | None = None
    timeout_s: float = DEFAULT_TIMEOUT_S
    max_bytes: int = DEFAULT_MAX_BYTES


@dataclass
class HttpResult:
    """Outcome of one request. ``error`` (a named reason) is set whenever the response must not be trusted."""

    status: int | None = None
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    error: str | None = None
    elapsed_s: float = 0.0

    @property
    def ok(self) -> bool:
        return self.error is None and self.status is not None and 200 <= self.status < 300


Transport = Callable[[HttpRequest], HttpResult]


def resolve_host(host: str) -> list[str]:
    """Resolve ``host`` to IP strings (patched in tests)."""
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


def _ip_ok(ip_text: str, mode: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_text.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if mode == "loopback":
        return ip.is_loopback
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NETWORK:
        return False
    return not (ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def check_url_policy(url: str, policy: HostPolicy) -> tuple[str | None, str | None]:
    """Return (host, error_reason). Error reasons are stable machine codes; the URL is never echoed."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        _ = parts.port
    except ValueError:
        return None, "invalid_url"
    if not host:
        return None, "invalid_url"
    if parts.username is not None or parts.password is not None or parts.fragment:
        return None, "url_userinfo_or_fragment_forbidden"
    if policy.mode == "loopback":
        if parts.scheme not in ("http", "https"):
            return None, "unsupported_scheme"
        if host not in LOOPBACK_HOSTNAMES:
            return None, "loopback_host_required"
    elif policy.mode == "external":
        if parts.scheme != "https":
            return None, "https_required"
        if host not in policy.allowed_hosts:
            return None, "host_not_allowlisted"
        # Also block literal non-external IP hosts (incl. CGNAT 100.64.0.0/10) before DNS/connect.
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            if not _ip_ok(host, "external"):
                return None, "resolved_address_not_permitted"
    else:
        return None, "unknown_policy_mode"
    return host, None


def _connect(host: str, port: int, scheme: str, policy: HostPolicy, timeout_s: float) -> http.client.HTTPConnection:
    try:
        addrs = resolve_host(host)
    except OSError:
        raise _PolicyError("dns_failure") from None
    if not addrs:
        raise _PolicyError("dns_failure")
    if not all(_ip_ok(a, policy.mode) for a in addrs):
        raise _PolicyError("resolved_address_not_permitted")
    try:
        sock = socket.create_connection((addrs[0], port), timeout=timeout_s)
    except OSError:
        raise _PolicyError("connect_failed") from None
    if scheme == "https":
        ctx = ssl.create_default_context()
        try:
            sock = ctx.wrap_socket(sock, server_hostname=host)
        except (ssl.SSLError, OSError):
            sock.close()
            raise _PolicyError("tls_failure") from None
        conn: http.client.HTTPConnection = http.client.HTTPSConnection(host, port, timeout=timeout_s)
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout_s)
    conn.sock = sock
    return conn


class _PolicyError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def http_request(req: HttpRequest) -> HttpResult:
    """Perform one bounded request under ``req.policy``; never raises for network/policy problems."""
    started = time.monotonic()
    deadline = started + max(0.1, float(req.timeout_s))
    url = req.url
    method = req.method.upper()
    try:
        for _hop in range(MAX_REDIRECTS + 1):
            host, err = check_url_policy(url, req.policy)
            if err is not None or host is None:
                code = err or "invalid_url"
                if _hop > 0 and code in ("host_not_allowlisted", "loopback_host_required", "https_required"):
                    code = "redirect_off_allowlist"
                return HttpResult(error=code, elapsed_s=time.monotonic() - started)
            parts = urlsplit(url)
            scheme = parts.scheme
            port = parts.port or (443 if scheme == "https" else 80)
            path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return HttpResult(error="timeout", elapsed_s=time.monotonic() - started)
            conn = _connect(host, port, scheme, req.policy, remaining)
            try:
                headers = {"Host": parts.netloc, "Accept": "application/json", "Connection": "close", **req.headers}
                body = req.body if method != "GET" else None
                conn.request(method, path, body=body, headers=headers)
                resp = conn.getresponse()
                status = resp.status
                resp_headers = {k.lower(): v for k, v in resp.getheaders()}
                if 300 <= status < 400 and resp_headers.get("location"):
                    if method != "GET":
                        return HttpResult(status=status, error="redirect_not_followed", elapsed_s=time.monotonic() - started)
                    url = urljoin(url, resp_headers["location"])
                    continue
                chunks: list[bytes] = []
                total = 0
                while True:
                    if time.monotonic() > deadline:
                        return HttpResult(status=status, headers=resp_headers, error="timeout", elapsed_s=time.monotonic() - started)
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > req.max_bytes:
                        return HttpResult(status=status, headers=resp_headers, error="response_too_large", elapsed_s=time.monotonic() - started)
                    chunks.append(chunk)
                return HttpResult(status=status, headers=resp_headers, body=b"".join(chunks), elapsed_s=time.monotonic() - started)
            finally:
                conn.close()
        return HttpResult(error="too_many_redirects", elapsed_s=time.monotonic() - started)
    except _PolicyError as exc:
        return HttpResult(error=exc.code, elapsed_s=time.monotonic() - started)
    except (socket.timeout, TimeoutError):
        return HttpResult(error="timeout", elapsed_s=time.monotonic() - started)
    except (OSError, http.client.HTTPException):
        return HttpResult(error="transport_error", elapsed_s=time.monotonic() - started)


def parse_json_body(result: HttpResult) -> tuple[Any, str | None]:
    """Strictly parse a JSON body; returns (value, error_reason)."""
    if result.error is not None:
        return None, result.error
    try:
        return json_loads_strict(result.body.decode("utf-8")), None
    except (UnicodeDecodeError, ValueError):
        return None, "unparseable_response"


def _reject_constant(token: str) -> Any:
    raise ValueError(f"non-finite constant {token}")


def json_loads_strict(text: str) -> Any:
    import json

    return json.loads(text, parse_constant=_reject_constant)
