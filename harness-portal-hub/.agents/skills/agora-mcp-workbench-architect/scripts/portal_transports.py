"""Live stdlib host/network/subprocess transports for Portal-Hub (HTTP/GraphQL, MCP stdio/HTTP, ACP local dispatch)."""

from __future__ import annotations

import ipaddress
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

_TOOLS_DIR = Path(__file__).resolve().parents[4] / "_tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from portal_core.acp_bridge import route_acp_handoff  # noqa: E402
from portal_core.connectors import scrub_uri_credentials  # noqa: E402
from portal_core.envelope import make_envelope  # noqa: E402
from portal_core.io_guard import TargetFailure  # noqa: E402
from portal_core.mcp_bridge import LOOPBACK_HOSTS, build_mcp_jsonrpc_frame  # noqa: E402

_GRAPHQL_MUTATION_RX = re.compile(r"\bmutation\b", re.IGNORECASE)


def _is_public_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )


def _enforce_host_policy(
    hostname: str | None,
    *,
    port: int = 80,
    allow_hosts: list[str] | None,
    operation: str,
) -> str:
    host = (hostname or "").strip().rstrip(".").lower()
    if not host:
        raise TargetFailure("malformed", "Target URL is missing a valid hostname", operation=operation)
    if allow_hosts is not None:
        normalized_allow = {h.strip().rstrip(".").lower() for h in allow_hosts if h.strip()}
        if host not in normalized_allow:
            raise TargetFailure("policy", f"Host {host!r} not in explicit allow_hosts", operation=operation)
        return host
    if host in LOOPBACK_HOSTS or host.endswith((".localhost", ".local", ".internal")):
        raise TargetFailure("policy", f"SSRF guard blocked local host {host!r} without allow_hosts", operation=operation)
    try:
        ipaddress.ip_address(host)
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise TargetFailure("io", f"DNS resolution failed for {host!r}: {exc}", operation=operation) from exc
        resolved = [info[4][0] for info in infos if info and len(info) >= 5 and info[4]]
        if not resolved:
            raise TargetFailure("io", f"No addresses resolved for {host!r}", operation=operation)
        for ip_str in resolved:
            if not _is_public_ip(ip_str):
                raise TargetFailure("policy", f"SSRF guard blocked non-public IP {ip_str!r} for host {host!r}", operation=operation)
    else:
        if not _is_public_ip(host):
            raise TargetFailure("policy", f"SSRF guard blocked non-public IP {host!r}", operation=operation)
    return host


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-run host/SSRF policy on every redirect hop and enforce a hop cap."""

    def __init__(self, *, allow_hosts: list[str] | None, max_redirects: int = 5, operation: str) -> None:
        self.allow_hosts = allow_hosts
        self.max_redirects = max_redirects
        self.operation = operation
        self.redirects_seen = 0

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        self.redirects_seen += 1
        if self.redirects_seen > self.max_redirects:
            raise TargetFailure("policy", f"Exceeded max_redirects={self.max_redirects}", operation=self.operation)
        abs_url = urllib.parse.urljoin(req.full_url, newurl)
        rp = urllib.parse.urlparse(abs_url)
        if rp.scheme.lower() not in ("http", "https"):
            raise TargetFailure("policy", f"Redirect to unsupported scheme {rp.scheme!r}", operation=self.operation)
        rport = rp.port or (443 if rp.scheme.lower() == "https" else 80)
        _enforce_host_policy(rp.hostname, port=rport, allow_hosts=self.allow_hosts, operation=self.operation)
        return super().redirect_request(req, fp, code, msg, headers, abs_url)


def _salvage_json(stdout_text: str) -> Any:
    raw = stdout_text.strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        for idx in range(len(raw) - 1, -1, -1):
            if raw[idx] in "{[":
                try:
                    return json.loads(raw[idx:])
                except json.JSONDecodeError:
                    continue
        return None


def _scrub_json(value: Any) -> Any:
    if isinstance(value, str):
        return scrub_uri_credentials(value)
    if isinstance(value, list):
        return [_scrub_json(v) for v in value]
    if isinstance(value, dict):
        return {k: _scrub_json(v) for k, v in value.items()}
    return value


def fetch_http_readonly(
    url: str,
    *,
    allow_hosts: list[str] | None = None,
    graphql_query: str | None = None,
    max_bytes: int = 1024 * 1024,
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    """Perform a read-only SSRF-guarded HTTP/GraphQL fetch sealed into ev:<sha256>."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise TargetFailure("policy", f"Unsupported URL scheme {parsed.scheme!r}", operation="fetch_http_readonly")
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    host = _enforce_host_policy(parsed.hostname, port=port, allow_hosts=allow_hosts, operation="fetch_http_readonly")

    method = "GET"
    req_body: bytes | None = None
    headers = {"Accept": "application/json, text/plain;q=0.9", "User-Agent": "harness-portal-hub/1.0"}
    if graphql_query is not None:
        if _GRAPHQL_MUTATION_RX.search(graphql_query):
            raise TargetFailure("policy", "GraphQL mutation refused in read-only portal mode", operation="fetch_http_readonly")
        method = "POST"
        req_body = json.dumps({"query": graphql_query}).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=req_body, headers=headers, method=method)
    opener = urllib.request.build_opener(
        _SafeRedirectHandler(allow_hosts=allow_hosts, operation="fetch_http_readonly")
    )
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            status_code = int(getattr(resp, "status", 200))
            raw = resp.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        raise TargetFailure("io", f"HTTP error {exc.code} fetching {scrub_uri_credentials(url)}", operation="fetch_http_readonly") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TargetFailure("io", f"Network failure fetching {scrub_uri_credentials(url)}: {exc}", operation="fetch_http_readonly") from exc

    truncated = len(raw) > max_bytes
    raw = raw[:max_bytes]
    text = scrub_uri_credentials(raw.decode("utf-8", errors="replace"))
    try:
        parsed_json: Any = _scrub_json(json.loads(text))
        content_kind = "json"
    except json.JSONDecodeError:
        parsed_json = None
        content_kind = "text"

    sanitized_url = scrub_uri_credentials(url)
    data = {
        "url": sanitized_url,
        "host": host,
        "method": method,
        "status_code": status_code,
        "content_kind": content_kind,
        "byte_length": len(raw),
        "truncated": truncated,
        "payload": parsed_json if parsed_json is not None else text,
    }
    return make_envelope(
        target_path=sanitized_url,
        detected_kind="portal_http_fetch",
        facets={"http_fetch": {"state": "available", "data": data}},
    )


def call_mcp_live(
    transport: str,
    *,
    method: str,
    params: dict[str, Any] | None = None,
    command: list[str] | None = None,
    url: str | None = None,
    allow_remote_tls: bool = False,
    timeout_s: float = 15.0,
    correlation_id: str = "mcp-live-001",
    max_bytes: int = 1024 * 1024,
) -> dict[str, Any]:
    """Dispatch a live JSON-RPC 2.0 MCP request over stdio or streamable_http cleanly."""
    tr = transport.strip().lower()
    frame_env = build_mcp_jsonrpc_frame(method, params, correlation_id=correlation_id)
    frame = frame_env["facets"]["mcp_frame"]["data"]

    if tr == "stdio":
        if not command or not isinstance(command, list):
            raise TargetFailure("malformed", "stdio MCP call requires non-empty command list", operation="call_mcp_live")
        proc = subprocess.run(
            [str(c) for c in command],
            input=json.dumps(frame) + "\n",
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        if proc.returncode != 0:
            raise TargetFailure("io", f"MCP stdio command exited {proc.returncode}: {scrub_uri_credentials(proc.stderr)}", operation="call_mcp_live")
        resp_obj = _salvage_json(proc.stdout)
        if resp_obj is None:
            raise TargetFailure("malformed", "MCP stdio server emitted no valid JSON-RPC response", operation="call_mcp_live")
        target = f"stdio://{command[0]}"
    elif tr == "streamable_http":
        if not url:
            raise TargetFailure("malformed", "streamable_http MCP call requires target url", operation="call_mcp_live")
        parsed = urllib.parse.urlparse(url)
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").strip().lower()
        if scheme not in ("http", "https"):
            raise TargetFailure("policy", f"Unsupported MCP URL scheme {scheme!r}", operation="call_mcp_live")
        if host not in LOOPBACK_HOSTS and not (allow_remote_tls and scheme == "https"):
            raise TargetFailure("policy", f"Non-loopback MCP endpoint {host!r} rejected without allow_remote_tls=True and https", operation="call_mcp_live")
        req = urllib.request.Request(
            url,
            data=json.dumps(frame).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                raw = resp.read(max_bytes)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TargetFailure("io", f"MCP HTTP transport failed: {exc}", operation="call_mcp_live") from exc
        resp_obj = json.loads(raw.decode("utf-8"))
        target = scrub_uri_credentials(url)
    else:
        raise TargetFailure("malformed", f"Unsupported MCP live transport {transport!r}", operation="call_mcp_live")

    scrubbed_resp = _scrub_json(resp_obj)
    data = {
        "transport": tr,
        "method": method,
        "correlation_id": correlation_id,
        "response": scrubbed_resp,
    }
    return make_envelope(
        target_path=target,
        detected_kind="portal_mcp_live_call",
        facets={"mcp_live_call": {"state": "available", "data": data}},
    )


def dispatch_acp_local(
    handoff: dict[str, Any],
    *,
    harnesses_root: str | Path,
    target_args: list[str] | None = None,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """Validate an ACP/A2A handoff and execute it against a sibling spawned harness CLI under path confinement."""
    validated_env = route_acp_handoff(handoff, target_path="<acp_dispatch>")
    hdata = validated_env["facets"]["acp_handoff"]["data"]
    if not hdata["valid"]:
        raise TargetFailure("policy", f"Refused invalid ACP handoff: {hdata['violations']}", operation="dispatch_acp_local")

    root = Path(harnesses_root).resolve()
    recipient = str(hdata["recipient_agent"])
    recipient_dir = (root / recipient).resolve()
    if recipient_dir.parent != root or not recipient_dir.is_dir():
        raise TargetFailure("policy", f"Recipient agent {recipient!r} not confined under {root}", operation="dispatch_acp_local")

    mk_path = recipient_dir / "microkernel.json"
    if not mk_path.is_file():
        raise TargetFailure("not_found", f"Missing microkernel.json in {recipient}", operation="dispatch_acp_local")
    mk = json.loads(mk_path.read_text(encoding="utf-8"))
    cli_rel = mk.get("cli")
    if not cli_rel:
        contracts_path = root / "_compose" / "port_contracts.json"
        if contracts_path.is_file():
            cli_rel = json.loads(contracts_path.read_text(encoding="utf-8")).get(recipient, {}).get("cli")
    if not cli_rel:
        raise TargetFailure("not_found", f"Unable to resolve CLI path for recipient {recipient!r}", operation="dispatch_acp_local")

    rel_cli = Path(str(cli_rel))
    if not str(cli_rel).strip() or "\x00" in str(cli_rel) or rel_cli.is_absolute() or ".." in rel_cli.parts:
        raise TargetFailure("policy", f"Invalid or unconfined recipient CLI: {cli_rel}", operation="dispatch_acp_local")
    cli_path = (recipient_dir / rel_cli).resolve()
    if cli_path == recipient_dir or not cli_path.is_relative_to(recipient_dir) or not cli_path.is_file():
        raise TargetFailure("policy", f"Invalid or unconfined recipient CLI: {cli_rel}", operation="dispatch_acp_local")

    if target_args is None:
        args = [str(a) for a in (mk.get("snap_protocol", {}).get("default_entrypoint", {}).get("args") or ["--help"])]
    else:
        args = [str(a) for a in target_args]

    proc = subprocess.run(
        [sys.executable, str(cli_path), *args],
        cwd=str(recipient_dir),
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    parsed_stdout = _scrub_json(_salvage_json(proc.stdout))
    state = "completed" if proc.returncode == 0 else "failed"
    data = {
        "task_id": hdata["task_id"],
        "protocol": hdata["protocol"],
        "sender_agent": hdata["sender_agent"],
        "recipient_agent": recipient,
        "state": state,
        "returncode": proc.returncode,
        "cli": str(cli_rel),
        "args": args,
        "response": parsed_stdout if parsed_stdout is not None else scrub_uri_credentials(proc.stdout[:4000]),
        "stderr": scrub_uri_credentials(proc.stderr[:2000]) if proc.stderr else "",
    }
    return make_envelope(
        target_path=f"acp://{recipient}",
        detected_kind="portal_acp_dispatch",
        facets={"acp_dispatch": {"state": "available", "data": data}},
    )
