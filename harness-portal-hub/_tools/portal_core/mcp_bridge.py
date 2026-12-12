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
READINESS_TOOL_NAMES = frozenset({"check_readiness", "readiness", "health_check"})
_SAFE_CORR_RX = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")
_RAW_OPENAPI_NAME_RX = re.compile(r"^(?:get|post|put|patch|delete)_api_", re.IGNORECASE)
_BYPASS_TOOL_RX = re.compile(
    r"(?:sso|token_management|admin_|information_schema|raw_sql|list_all_schemas|drop_table)",
    re.IGNORECASE,
)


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

    # Curated semantic MCP surface diagnostics (NVIDIA anti-tool-bloat pattern)
    semantic_layer_mode = bool(spec.get("semantic_layer_mode", False))
    max_curated_tools = max(1, int(spec.get("max_curated_tools", 15)))
    raw_openapi_names = [t for t in exposed_tools if _RAW_OPENAPI_NAME_RX.match(t)]
    bypass_tools = [t for t in exposed_tools if _BYPASS_TOOL_RX.search(t)]
    has_readiness_tool = any(t.lower() in READINESS_TOOL_NAMES for t in exposed_tools)
    tool_bloat = len(exposed_tools) > max_curated_tools

    curation_warnings: list[str] = []
    if tool_bloat:
        msg = f"Tool bloat: {len(exposed_tools)} exposed tools exceeds curated cap ({max_curated_tools})"
        curation_warnings.append(msg)
        if semantic_layer_mode:
            violations.append(msg)
    if raw_openapi_names:
        msg = f"Auto-generated OpenAPI operation names weaken agent routing: {raw_openapi_names[:5]}"
        curation_warnings.append(msg)
        if semantic_layer_mode:
            violations.append(msg)
    if bypass_tools:
        msg = f"Sensitive admin or raw-catalog bypass tools exposed: {bypass_tools}"
        curation_warnings.append(msg)
        if semantic_layer_mode:
            violations.append(msg)
    if semantic_layer_mode and exposed_tools and not has_readiness_tool:
        msg = "Semantic MCP server missing composite readiness tool (e.g. check_readiness)"
        curation_warnings.append(msg)
        violations.append(msg)

    deductions = 0.25 * len(curation_warnings)
    curation_score = round(max(0.0, 1.0 - deductions), 2)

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
        "semantic_layer_mode": semantic_layer_mode,
        "curation_score": curation_score,
        "curation_warnings": curation_warnings,
        "raw_openapi_names": raw_openapi_names,
        "bypass_tools": bypass_tools,
        "has_readiness_tool": has_readiness_tool,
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
