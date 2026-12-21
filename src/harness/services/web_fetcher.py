"""Web fetcher and Markdown distillation protocol, typed models, and ServiceKey."""

from __future__ import annotations

import ipaddress
import socket
from typing import Any, Protocol, runtime_checkable
import urllib.parse
import urllib.request
from pydantic import BaseModel, Field

from harness.kernel.context import ServiceKey

RESIDUAL_DNS_REBINDING_TOCTOU: bool = True

_BLOCKED_HOSTNAMES: frozenset[str] = frozenset({
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
})


def is_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True for any non-global IP (loopback, RFC1918, CGNAT 100.64/10, link-local, reserved, etc.)."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
        or not ip_obj.is_global
    )


def validate_public_http_url(url: str) -> str:
    """Reject non-HTTP(S) schemes, internal hostnames, non-global IPs (incl. CGNAT), and DNS resolutions to them.

    Residual limitation (DNS-rebinding TOCTOU): this validates DNS resolution
    at check time only; callers using stdlib HTTP clients re-resolve at connect
    time without IP pinning. See ``RESIDUAL_DNS_REBINDING_TOCTOU``.
    """
    parsed = urllib.parse.urlsplit(str(url or "").strip())
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme {scheme!r}; only http/https allowed")
    host = (parsed.hostname or "").strip().rstrip(".").lower()
    if not host:
        raise ValueError("URL must include a hostname")
    if host in _BLOCKED_HOSTNAMES or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError(f"Blocked internal/local hostname: {host!r}")
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None
    if ip_obj is not None:
        if is_blocked_ip(ip_obj):
            raise ValueError(f"Blocked non-public IP address: {host!r}")
        return parsed.geturl()
    port = parsed.port or (443 if scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"DNS resolution failed for {host!r}: {exc}") from exc
    if not infos:
        raise ValueError(f"DNS resolution returned no addresses for {host!r}")
    for info in infos:
        addr_str = str(info[4][0]).split("%", 1)[0]
        try:
            resolved_ip = ipaddress.ip_address(addr_str)
        except ValueError as exc:
            raise ValueError(f"Unparseable resolved IP {addr_str!r} for {host!r}") from exc
        if is_blocked_ip(resolved_ip):
            raise ValueError(f"Hostname {host!r} resolved to blocked non-public IP {addr_str!r}")
    return parsed.geturl()


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-validate every redirect target URL against SSRF policy before following."""

    def redirect_request(  # type: ignore[override]
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        abs_url = urllib.parse.urljoin(req.full_url, newurl)
        validate_public_http_url(abs_url)
        return super().redirect_request(req, fp, code, msg, headers, abs_url)


class WebFetchResult(BaseModel):
    """Result of raw HTTP GET web fetch."""

    status: str = Field(default="ok", description="Status indicator (ok, error)")
    status_code: int | None = Field(default=None, description="HTTP response status code")
    url: str = Field(default="", description="Fetched URL")
    headers: dict[str, str] = Field(default_factory=dict, description="Response HTTP headers")
    body: str | None = Field(default=None, description="Decoded textual response body")
    error: str | None = Field(default=None, description="Error explanation if fetch failed")


class WebMarkdownResult(BaseModel):
    """Result of fetching a URL and distilling HTML to clean Markdown."""

    status: str = Field(default="ok", description="Status indicator (ok, error)")
    url: str = Field(default="", description="Fetched URL")
    markdown: str = Field(default="", description="Cleaned, structured Markdown distillation")
    length_chars: int = Field(default=0, description="Character length of Markdown output")
    error: str | None = Field(default=None, description="Error explanation if fetch/distill failed")


class WebHttpResponse(BaseModel):
    """Result of custom HTTP request execution."""

    status: str = Field(default="ok", description="Status indicator (ok, error)")
    status_code: int | None = Field(default=None, description="HTTP status code")
    url: str = Field(default="", description="Target request URL")
    headers: dict[str, str] = Field(default_factory=dict, description="Response headers")
    json_data: Any | None = Field(default=None, description="Parsed JSON response payload if applicable")
    body: str | None = Field(default=None, description="Raw text response body if not JSON")
    error: str | None = Field(default=None, description="Error explanation if request failed")


@runtime_checkable
class WebFetcherService(Protocol):
    """Protocol for web fetching, HTML distillation, and HTTP client requests."""

    def fetch_url(self, url: str, timeout: float = 15.0) -> WebFetchResult:
        """Fetch URL synchronously."""
        ...

    async def fetch_url_async(self, url: str, timeout: float = 15.0) -> WebFetchResult:
        """Fetch URL asynchronously without blocking event loops."""
        ...

    def fetch_markdown(self, url: str, timeout: float = 15.0) -> WebMarkdownResult:
        """Fetch URL and distill to clean Markdown synchronously."""
        ...

    async def fetch_markdown_async(self, url: str, timeout: float = 15.0) -> WebMarkdownResult:
        """Fetch URL and distill to clean Markdown asynchronously."""
        ...

    def http_request(
        self,
        url: str,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        json_data: dict[str, Any] | None = None,
        timeout: float = 15.0,
    ) -> WebHttpResponse:
        """Execute custom HTTP request synchronously."""
        ...

    async def http_request_async(
        self,
        url: str,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        json_data: dict[str, Any] | None = None,
        timeout: float = 15.0,
    ) -> WebHttpResponse:
        """Execute custom HTTP request asynchronously."""
        ...


WEB_FETCHER_KEY: ServiceKey[WebFetcherService] = ServiceKey("service.web_fetcher")
