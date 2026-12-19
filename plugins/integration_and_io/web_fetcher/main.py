"""Web fetcher and HTML-to-Markdown distillation tools."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Any
import structlog

from harness.kernel.context import ServiceContext, ServiceKey
from harness.plugins.base import HarnessPlugin
from harness.services.web_fetcher import (
    WEB_FETCHER_KEY,
    WebFetcherService,
    WebFetchResult,
    WebHttpResponse,
    WebMarkdownResult,
)

logger = structlog.get_logger(__name__)

_MAX_RESPONSE_BYTES: int = 8 * 1024 * 1024  # 8 MiB
_BLOCKED_HOSTNAMES: frozenset[str] = frozenset({
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
})


def _is_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    )


def _validate_fetch_url(url: str) -> str:
    """Reject non-HTTP(S) schemes, loopback/private/link-local IPs, and DNS resolutions to them."""
    parsed = urllib.parse.urlsplit(str(url or "").strip())
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme {scheme!r}; only http/https allowed")
    host = (parsed.hostname or "").strip().rstrip(".").lower()
    if not host:
        raise ValueError("URL must include a hostname")
    if host in _BLOCKED_HOSTNAMES or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError(f"Blocked internal/local hostname: {host!r}")
    # Literal IP check (covers IPv4, IPv6, and IPv4-mapped IPv6)
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None
    if ip_obj is not None:
        if _is_blocked_ip(ip_obj):
            raise ValueError(f"Blocked non-public IP address: {host!r}")
        return parsed.geturl()
    # Hostname DNS resolution check (fail closed)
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
        if _is_blocked_ip(resolved_ip):
            raise ValueError(f"Hostname {host!r} resolved to blocked non-public IP {addr_str!r}")
    return parsed.geturl()


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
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
        _validate_fetch_url(abs_url)
        return super().redirect_request(req, fp, code, msg, headers, abs_url)


def _read_bounded(response: Any, max_bytes: int = _MAX_RESPONSE_BYTES) -> bytes:
    raw = response.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"Response body exceeded maximum allowed size ({max_bytes} bytes)")
    return raw


def _html_to_markdown(html_content: str) -> str:
    """Convert HTML content to clean, readable Markdown."""
    # 1. Remove script, style, head, noscript, and iframe elements
    cleaned = re.sub(r"<(script|style|head|noscript|iframe)[^>]*>.*?</\1>", "", html_content, flags=re.DOTALL | re.IGNORECASE)

    # 2. Convert headers: <h1> -> # Header
    for level in range(6, 0, -1):
        cleaned = re.sub(
            rf"<h{level}[^>]*>(.*?)</h{level}>",
            lambda m, lvl=level: f"\n{'#' * lvl} {m.group(1).strip()}\n",
            cleaned,
            flags=re.DOTALL | re.IGNORECASE,
        )

    # 3. Convert code blocks and pre
    cleaned = re.sub(r"<pre[^>]*><code[^>]*>(.*?)</code></pre>", r"\n```\n\1\n```\n", cleaned, flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"<code[^>]*>(.*?)</code>", r"`\1`", cleaned, flags=re.DOTALL | re.IGNORECASE)

    # 4. Convert links: <a href="url">text</a> -> [text](url)
    cleaned = re.sub(r'<a\s+[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', r"[\2](\1)", cleaned, flags=re.DOTALL | re.IGNORECASE)

    # 5. Convert lists
    cleaned = re.sub(r"<li[^>]*>(.*?)</li>", r"\n- \1", cleaned, flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"</?(ul|ol)[^>]*>", "\n", cleaned, flags=re.IGNORECASE)

    # 6. Convert paragraphs, line breaks, blockquotes
    cleaned = re.sub(r"<br\s*/?>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<p[^>]*>(.*?)</p>", r"\n\1\n", cleaned, flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"<blockquote[^>]*>(.*?)</blockquote>", r"\n> \1\n", cleaned, flags=re.DOTALL | re.IGNORECASE)

    # 7. Strip remaining HTML tags
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)

    # 8. Unescape common HTML entities
    cleaned = (
        cleaned.replace("&nbsp;", " ")
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&#39;", "'")
    )

    # 9. Clean excessive blank lines
    lines = [line.strip() for line in cleaned.splitlines()]
    result: list[str] = []
    prev_blank = False
    for line in lines:
        if not line:
            if not prev_blank:
                result.append("")
                prev_blank = True
        else:
            result.append(line)
            prev_blank = False

    return "\n".join(result).strip()


def web_fetch_url(url: str, timeout: float = 15.0) -> dict[str, Any]:
    """Fetch URL and return status, headers, and text body (SSRF-guarded, bounded)."""
    try:
        safe_url = _validate_fetch_url(url)
        req = urllib.request.Request(
            safe_url,
            headers={"User-Agent": "BrainHarness/1.0 (Autonomous Agent Assistant)"},
        )
        opener = urllib.request.build_opener(_SafeRedirectHandler)
        with opener.open(req, timeout=timeout) as response:
            status_code = response.getcode()
            headers = dict(response.info()) if hasattr(response.info(), "items") else {}
            info_obj = response.info()
            charset = info_obj.get_content_charset() if hasattr(info_obj, "get_content_charset") else "utf-8"
            charset = charset or "utf-8"
            raw_data = _read_bounded(response)
            body_text = raw_data.decode(charset, errors="replace")

            return {
                "status": "ok",
                "status_code": status_code,
                "url": safe_url,
                "headers": headers,
                "body": body_text,
            }
    except urllib.error.HTTPError as e:
        return {
            "status": "error",
            "status_code": e.code,
            "error": f"HTTP Error {e.code}: {e.reason}",
        }
    except Exception as e:
        return {"status": "error", "error": str(e)}


def web_fetch_markdown(url: str, timeout: float = 15.0) -> dict[str, Any]:
    """Fetch URL and convert the HTML response to clean Markdown."""
    res = web_fetch_url(url, timeout=timeout)
    if res.get("status") != "ok":
        return res

    body = res.get("body", "")
    markdown = _html_to_markdown(body)

    return {
        "status": "ok",
        "url": url,
        "markdown": markdown,
        "length_chars": len(markdown),
    }


def web_http_request(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    json_data: dict[str, Any] | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Perform a custom HTTP request (SSRF-guarded, bounded)."""
    try:
        safe_url = _validate_fetch_url(url)
        req_headers = dict(headers) if headers else {}
        req_headers.setdefault("User-Agent", "BrainHarness/1.0 (Autonomous Agent Assistant)")

        data_bytes = None
        if json_data is not None:
            data_bytes = json.dumps(json_data).encode("utf-8")
            req_headers["Content-Type"] = "application/json"

        req = urllib.request.Request(
            safe_url,
            data=data_bytes,
            headers=req_headers,
            method=method.upper(),
        )

        opener = urllib.request.build_opener(_SafeRedirectHandler)
        with opener.open(req, timeout=timeout) as response:
            status_code = response.getcode()
            resp_headers = dict(response.info()) if hasattr(response.info(), "items") else {}
            info_obj = response.info()
            charset = info_obj.get_content_charset() if hasattr(info_obj, "get_content_charset") else "utf-8"
            charset = charset or "utf-8"
            raw_body = _read_bounded(response).decode(charset, errors="replace")

            parsed_json = None
            if "application/json" in resp_headers.get("Content-Type", ""):
                try:
                    parsed_json = json.loads(raw_body)
                except Exception:
                    pass

            return {
                "status": "ok",
                "status_code": status_code,
                "url": safe_url,
                "headers": resp_headers,
                "json": parsed_json,
                "body": raw_body if parsed_json is None else None,
            }
    except urllib.error.HTTPError as e:
        return {"status": "error", "status_code": e.code, "error": f"HTTP Error {e.code}: {e.reason}"}
    except Exception as e:
        return {"status": "error", "error": str(e)}


class WebFetcherPlugin(HarnessPlugin, WebFetcherService):
    """Harness Plugin providing web fetching, markdown extraction, and HTTP request capabilities."""

    name = "plugin.web_fetcher"
    version = "1.0.0"
    description = "Web fetcher and HTML-to-Markdown distillation tools"
    trusted = True

    @property
    def provides(self) -> list[ServiceKey[Any]]:
        return [WEB_FETCHER_KEY]

    @property
    def requires(self) -> list[ServiceKey[Any]]:
        return []

    async def on_load(self, ctx: ServiceContext) -> None:
        logger.info("loading_plugin", plugin=self.name)
        ctx.provide(WEB_FETCHER_KEY, self, provider=self.name)

    async def on_enable(self) -> None:
        logger.info("enabling_plugin", plugin=self.name)

    async def on_disable(self) -> None:
        logger.info("disabling_plugin", plugin=self.name)

    async def on_unload(self) -> None:
        logger.info("unloading_plugin", plugin=self.name)

    # -------------------------------------------------------------------------
    # WebFetcherService Protocol Implementation
    # -------------------------------------------------------------------------

    def fetch_url(self, url: str, timeout: float = 15.0) -> WebFetchResult:
        res = web_fetch_url(url=url, timeout=timeout)
        return WebFetchResult(
            status=res["status"],
            status_code=res.get("status_code"),
            url=res.get("url", url),
            headers=res.get("headers", {}),
            body=res.get("body"),
            error=res.get("error"),
        )

    async def fetch_url_async(self, url: str, timeout: float = 15.0) -> WebFetchResult:
        return await asyncio.to_thread(self.fetch_url, url, timeout)

    def fetch_markdown(self, url: str, timeout: float = 15.0) -> WebMarkdownResult:
        res = web_fetch_markdown(url=url, timeout=timeout)
        return WebMarkdownResult(
            status=res["status"],
            url=res.get("url", url),
            markdown=res.get("markdown", ""),
            length_chars=res.get("length_chars", 0),
            error=res.get("error"),
        )

    async def fetch_markdown_async(self, url: str, timeout: float = 15.0) -> WebMarkdownResult:
        return await asyncio.to_thread(self.fetch_markdown, url, timeout)

    def http_request(
        self,
        url: str,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        json_data: dict[str, Any] | None = None,
        timeout: float = 15.0,
    ) -> WebHttpResponse:
        res = web_http_request(
            url=url,
            method=method,
            headers=headers,
            json_data=json_data,
            timeout=timeout,
        )
        return WebHttpResponse(
            status=res["status"],
            status_code=res.get("status_code"),
            url=res.get("url", url),
            headers=res.get("headers", {}),
            json_data=res.get("json"),
            body=res.get("body"),
            error=res.get("error"),
        )

    async def http_request_async(
        self,
        url: str,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        json_data: dict[str, Any] | None = None,
        timeout: float = 15.0,
    ) -> WebHttpResponse:
        return await asyncio.to_thread(
            self.http_request, url, method, headers, json_data, timeout
        )

# Module-level plugin singleton (Rule 45)
plugin = WebFetcherPlugin()
