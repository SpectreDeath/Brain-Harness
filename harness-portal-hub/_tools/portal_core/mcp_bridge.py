"""Pure-stdlib MCP server/sidecar/gateway/dispatcher bridge & JSON-RPC 2.0 frame validator."""

from __future__ import annotations

import json
import re
from typing import Any

from .envelope import make_envelope
from .io_guard import TargetFailure

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
VALID_TRANSPORTS = frozenset({"stdio", "streamable_http", "sse"})
VALID_STRATEGIES = frozenset({"round_robin", "least_loaded", "sticky_session"})
VALID_MCP_METHODS = frozenset({
    "initialize",
    "tools/list",
    "tools/call",
    "resources/list",
    "resources/read",
    "prompts/list",
    "prompts/get",
})
BATCH_COMPANION_TOOLS = frozenset({"poll_batch", "collect_batch", "cancel_batch"})
_SAFE_CORR_RX = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")


def audit_mcp_server(spec: dict[str, Any], *, target_path: str = "<mcp_server>") -> dict[str, Any]:
    """Audit MCP server transport, sidecar loopback/env locks, Gateway cascade & Dispatcher pool routing."""
    if not isinstance(spec, dict):
        raise TargetFailure("malformed", "MCP server spec must be a JSON object", operation="audit_mcp_server")

    server_name = str(spec.get("name") or "mcp-server")
    transport = str(spec.get("transport") or "stdio").lower()
    host = str(spec.get("host") or "127.0.0.1")
    port = int(spec.get("port", 8765))
    health_path = str(spec.get("health_path") or "/health")
    caller_env = dict(spec.get("env") or {})
    tools = [str(t) for t in (spec.get("tools") or [])]
    blocked_tools = {str(t) for t in (spec.get("blocked_tools") or [])}
    strategy = str(spec.get("dispatch_strategy") or "least_loaded").lower()
    workers = list(spec.get("workers") or [])
    rate_limit_rpm = int(spec.get("rate_limit_rpm", 60))

    violations: list[str] = []
    if transport not in VALID_TRANSPORTS:
        violations.append(f"Unsupported MCP transport {transport!r}")
    if transport != "stdio":
        if host not in LOOPBACK_HOSTS and not bool(spec.get("allow_remote_tls", False)):
            violations.append(f"Non-loopback MCP sidecar host {host!r} rejected without allow_remote_tls=true")
        if port <= 0 or port > 65535:
            violations.append(f"Invalid MCP port {port}")
        if not health_path.startswith("/"):
            violations.append(f"Health endpoint {health_path!r} must start with '/'")

    locked_overrides = [k for k in ("SIDECAR_HOST", "SIDECAR_PORT") if k in caller_env]
    if locked_overrides:
        violations.append(f"Caller env attempted to override locked sidecar vars: {locked_overrides}")

    if strategy not in VALID_STRATEGIES:
        violations.append(f"Unsupported dispatcher strategy {strategy!r}")
    if rate_limit_rpm < 1:
        violations.append("rate_limit_rpm must be >= 1")

    effective_blocked = set(blocked_tools)
    cascaded: list[str] = []
    if "parallel_execute" in effective_blocked:
        for comp in sorted(BATCH_COMPANION_TOOLS):
            if comp not in effective_blocked:
                effective_blocked.add(comp)
                cascaded.append(comp)

    seen: set[str] = set()
    dup_tools: list[str] = []
    for t in tools:
        if t in seen:
            dup_tools.append(t)
        seen.add(t)
    if dup_tools:
        violations.append(f"Duplicate MCP tool names require upstream disambiguation: {sorted(set(dup_tools))}")

    exposed_tools = [t for t in dict.fromkeys(tools) if t not in effective_blocked]

    selected_worker: str | None = None
    healthy_workers = [w for w in workers if isinstance(w, dict) and w.get("healthy", True)]
    if healthy_workers:
        if strategy == "least_loaded":
            healthy_workers.sort(key=lambda w: (int(w.get("in_flight", 0)), str(w.get("id", ""))))
        selected_worker = str(healthy_workers[0].get("id") or "worker-1")

    data = {
        "server_name": server_name,
        "transport": transport,
        "host": host if transport != "stdio" else "stdio",
        "port": port if transport != "stdio" else None,
        "exposed_tools": exposed_tools,
        "effective_blocked_tools": sorted(effective_blocked),
        "cascaded_batch_blocks": cascaded,
        "dispatch_strategy": strategy,
        "selected_worker": selected_worker,
        "valid": len(violations) == 0,
        "violations": violations,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="portal_mcp_bridge",
        facets={"mcp_audit": {"state": "available", "data": data}},
    )


def build_mcp_jsonrpc_frame(
    method: str,
    params: dict[str, Any] | None = None,
    *,
    request_id: str | int = 1,
    correlation_id: str = "mcp-corr-001",
) -> dict[str, Any]:
    """Construct and validate a bounded JSON-RPC 2.0 MCP envelope."""
    if method not in VALID_MCP_METHODS:
        raise TargetFailure("malformed", f"Unsupported MCP JSON-RPC method {method!r}", operation="build_mcp_jsonrpc_frame")
    if not _SAFE_CORR_RX.match(correlation_id):
        raise TargetFailure("malformed", f"Unsafe correlation_id {correlation_id!r}", operation="build_mcp_jsonrpc_frame")
    frame = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
        "params": params or {},
        "_meta": {"correlation_id": correlation_id},
    }
    encoded = json.dumps(frame, ensure_ascii=False).encode("utf-8")
    if len(encoded) > 64 * 1024:
        raise TargetFailure("selection", "MCP JSON-RPC metadata frame exceeds 64 KB cap", operation="build_mcp_jsonrpc_frame")
    return make_envelope(
        target_path=f"mcp://{method}",
        detected_kind="portal_mcp_frame",
        facets={"mcp_frame": {"state": "available", "data": frame}},
    )
