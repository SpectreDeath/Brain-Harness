"""Pure-stdlib MCP server/sidecar/gateway/dispatcher bridge & JSON-RPC 2.0 frame validator."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlsplit

from .connectors import scrub_uri_credentials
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

    tool_meta = [m for m in (spec.get("tool_metadata") or []) if isinstance(m, dict)]
    discovery_warnings: list[str] = []
    for tm in tool_meta:
        tname = str(tm.get("name") or "<unnamed>")
        desc = str(tm.get("description") or "").strip()
        if not desc:
            msg = f"Tool {tname!r} missing description for progressive discovery"
            discovery_warnings.append(msg)
            if semantic_layer_mode:
                violations.append(msg)
            continue
        lead_240 = desc[:240]
        if len(desc) > 240 and "." not in lead_240 and ";" not in lead_240:
            discovery_warnings.append(f"Tool {tname!r} opening 240 chars lack a concise boundary summary sentence")
        prereqs = [str(p).strip() for p in (tm.get("prerequisites") or []) if str(p).strip()]
        missing_prereq = [p for p in prereqs if p not in desc]
        if missing_prereq:
            msg = f"Tool {tname!r} omits prerequisite tool(s) {missing_prereq} from description"
            discovery_warnings.append(msg)
            if semantic_layer_mode:
                violations.append(msg)

    for sr in (spec.get("sample_refusals") or []):
        sr_txt = str(sr).strip()
        if len(sr_txt) < 20 or sr_txt.lower() in {"invalid input", "invalid value", "error", "bad request"}:
            msg = f"Bare refusal {sr_txt!r} does not teach field path, rule, or accepted form"
            discovery_warnings.append(msg)
            if semantic_layer_mode:
                violations.append(msg)

    deductions = 0.25 * len(curation_warnings) + 0.1 * len(discovery_warnings)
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
        "discovery_warnings": discovery_warnings,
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


MAX_SESSION_MCP_SERVERS = 64
_SESSION_MCP_NAME_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_HTTP_HEADER_NAME_RX = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")


def audit_session_mcp_bindings(
    spec: dict[str, Any],
    *,
    target_path: str = "<session_mcp_bindings>",
) -> dict[str, Any]:
    """Audit session-local ACP/MCP server bindings (no global fallback, busy-call guard, secret isolation)."""
    if not isinstance(spec, dict):
        raise TargetFailure("malformed", "Session MCP spec must be a JSON object", operation="audit_session_mcp_bindings")

    raw_servers = spec.get("mcpServers") if "mcpServers" in spec else spec.get("session_mcp_servers")
    if not isinstance(raw_servers, list):
        raise TargetFailure("malformed", "mcpServers must be a list", operation="audit_session_mcp_bindings")

    global_names = {str(g) for g in (spec.get("global_server_names") or ())}
    disconnected = {str(d) for d in (spec.get("disconnected_servers") or ())}
    active_calls = {str(a) for a in (spec.get("active_calls") or ())}
    requested_calls = [str(c) for c in (spec.get("requested_calls") or ())]
    persisted_metadata = json.dumps(spec.get("persisted_metadata") or {}, sort_keys=True)
    cli_argv = [str(a) for a in (spec.get("cli_argv") or ())]

    violations: list[str] = []
    if len(raw_servers) > MAX_SESSION_MCP_SERVERS:
        violations.append(f"Session MCP server count ({len(raw_servers)}) exceeds cap ({MAX_SESSION_MCP_SERVERS})")

    bound_names: list[str] = []
    seen_names: set[str] = set()
    secret_values: list[str] = []

    for idx, item in enumerate(raw_servers):
        if not isinstance(item, dict):
            violations.append(f"mcpServers[{idx}] must be a JSON object")
            continue
        name = str(item.get("name") or "")
        if not _SESSION_MCP_NAME_RX.match(name):
            violations.append(f"Invalid session MCP server name {name!r}")
        if name in seen_names:
            violations.append(f"Duplicate session MCP server name {name!r}")
        if name and name in global_names:
            violations.append(f"Session MCP server {name!r} shadows global server name")
        seen_names.add(name)
        bound_names.append(name)

        kind = str(item.get("type") or "stdio").lower()
        if kind not in ("stdio", "http"):
            violations.append(f"Unsupported session MCP transport {kind!r} on {name!r} (only stdio and Streamable http allowed)")
            continue

        pair_field = "headers" if kind == "http" else "env"
        pairs = item.get(pair_field, [])
        if not isinstance(pairs, list):
            violations.append(f"Session MCP {pair_field} on {name!r} must be a list of name/value pairs")
            pairs = []
        seen_keys: set[str] = set()
        for pair in pairs:
            if (
                not isinstance(pair, dict)
                or not isinstance(pair.get("name"), str)
                or not pair["name"]
                or not isinstance(pair.get("value"), str)
                or "\x00" in pair["name"] + pair["value"]
            ):
                violations.append(f"Malformed {pair_field} pair on session MCP server {name!r}")
                continue
            k, v = pair["name"], pair["value"]
            if k in seen_keys:
                violations.append(f"Duplicate {pair_field} key {k!r} on {name!r}")
            seen_keys.add(k)
            if kind == "http" and (not _HTTP_HEADER_NAME_RX.match(k) or any(ch in v for ch in "\r\n")):
                violations.append(f"Invalid HTTP header {k!r} on session MCP server {name!r}")
            if kind == "stdio" and "=" in k:
                violations.append(f"Invalid env var name {k!r} (contains '=') on {name!r}")
            if v and (any(tok in k.upper() for tok in ("KEY", "TOKEN", "SECRET", "AUTH", "PASS")) or len(v) >= 12):
                secret_values.append(v)

        if kind == "http":
            url = item.get("url")
            if not isinstance(url, str) or not url:
                violations.append(f"Session HTTP MCP server {name!r} requires a URL")
            else:
                try:
                    parsed = urlsplit(url)
                    ok_url = (
                        parsed.scheme in ("http", "https")
                        and bool(parsed.hostname)
                        and not parsed.fragment
                        and not parsed.username
                        and not parsed.password
                        and parsed.port != 0
                    )
                except ValueError:
                    ok_url = False
                if not ok_url:
                    violations.append(f"Invalid HTTP MCP URL on {name!r} (no userinfo, fragments, or port 0)")
                if url and len(url) >= 8:
                    secret_values.append(url)
        else:
            cmd = item.get("command")
            args = item.get("args", [])
            if not isinstance(cmd, str) or not cmd or "\x00" in cmd:
                violations.append(f"Session stdio MCP server {name!r} requires non-empty command")
            if not isinstance(args, list) or any(not isinstance(a, str) or "\x00" in a for a in args):
                violations.append(f"Session stdio MCP server {name!r} args must be clean strings")

    for req in requested_calls:
        if req in disconnected:
            violations.append(f"Disconnected session MCP server {req!r} must fail closed (no global fallback)")
        elif req not in seen_names and req in global_names:
            violations.append(f"Global server {req!r} cannot satisfy unbound session-scoped server call")
        elif req in active_calls:
            violations.append(f"Overlapping call to busy session MCP server {req!r} rejected")

    leaked_in_metadata = [s for s in secret_values if s in persisted_metadata]
    if leaked_in_metadata:
        violations.append(f"Session MCP credentials/URLs leaked into persisted metadata ({len(leaked_in_metadata)} item(s))")
    leaked_in_argv = [s for s in secret_values if any(s in arg for arg in cli_argv)]
    if leaked_in_argv:
        violations.append(f"Session MCP credentials/URLs leaked into CLI argv ({len(leaked_in_argv)} item(s))")

    data = {
        "session_mcp_count": len(raw_servers),
        "bound_servers": bound_names,
        "disconnected_fail_closed": sorted(disconnected & set(requested_calls)),
        "busy_rejected": sorted(active_calls & set(requested_calls)),
        "fail_closed_no_global_fallback": True,
        "valid": len(violations) == 0,
        "violations": violations,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="portal_session_mcp_audit",
        facets={"session_mcp_audit": {"state": "available", "data": data}},
    )


def build_lazy_mcp_manifest(
    servers_spec: dict[str, Any],
    *,
    cli_prefix: str = "portal_cli.py",
    target_path: str = "<lazy_mcp_manifest>",
) -> dict[str, Any]:
    """Emit name-only MCP server stubs + CLI commands instead of injecting upfront tool schemas."""
    if not isinstance(servers_spec, dict):
        raise TargetFailure("malformed", "servers_spec must be a JSON object", operation="build_lazy_mcp_manifest")

    raw_servers = servers_spec.get("servers") if isinstance(servers_spec.get("servers"), list) else []
    upfront_schema_chars = 0
    stubs: list[dict[str, Any]] = []

    for srv in raw_servers:
        if not isinstance(srv, dict) or not srv.get("name"):
            continue
        name = str(srv["name"])
        schemas = srv.get("tool_schemas") or srv.get("tools") or []
        upfront_schema_chars += len(json.dumps(schemas, ensure_ascii=False))
        stubs.append({
            "server": name,
            "list_tools_cmd": f"{cli_prefix} mcp tools {name}",
            "call_tool_cmd": f"{cli_prefix} mcp call {name} <tool> --args '{{}}'",
            "deferred_tool_count": len(schemas),
        })

    manifest_chars = len(json.dumps(stubs, ensure_ascii=False))
    upfront_tokens = max(1, upfront_schema_chars // 4) if upfront_schema_chars else max(1, manifest_chars // 4)
    lazy_tokens = max(1, manifest_chars // 4)
    saved_tokens = max(0, upfront_tokens - lazy_tokens)

    data = {
        "server_count": len(stubs),
        "upfront_schema_tokens_est": upfront_tokens,
        "lazy_manifest_tokens_est": lazy_tokens,
        "estimated_tokens_saved": saved_tokens,
        "schema_injected_upfront": False,
        "stubs": stubs,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="portal_lazy_mcp_manifest",
        facets={"lazy_mcp_manifest": {"state": "available", "data": data}},
    )


def format_contract_refusal(
    field_path: str,
    rule: str,
    accepted_form: str,
    *,
    rejected_preview: str | None = None,
) -> dict[str, Any]:
    """Emit a 1-sentence actionable validation refusal without echoing credentials/URLs (rea-main tool-design.md)."""
    safe_rule = rule.strip().rstrip(".")
    safe_form = accepted_form.strip().rstrip(".")
    msg = f"Invalid {field_path}: {safe_rule}; expected {safe_form}."
    out: dict[str, Any] = {
        "field": field_path,
        "rule": safe_rule,
        "accepted_form": safe_form,
        "message": scrub_uri_credentials(msg),
    }
    if rejected_preview:
        scrubbed = scrub_uri_credentials(rejected_preview)
        out["rejected_preview"] = scrubbed[:48] + ("..." if len(scrubbed) > 48 else "")
    return out


MCP_GATEWAY_PORT_SCHEMA = "portal_core.mcp_gateway/1"
_VALID_GATEWAY_STATUSES = frozenset({"reachable", "unreachable", "quarantined", "bound", "ok", "error"})


def build_mcp_gateway_port(
    connection_entry: dict[str, Any],
    *,
    status: str = "bound",
    tools: list[str] | None = None,
    response: dict[str, Any] | None = None,
    error: str | None = None,
    probe: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Emit a typed ``mcp_gateway/1`` payload (with credential scrubbing and tool-cap check)."""
    if not isinstance(connection_entry, dict) or connection_entry.get("kind") != "mcp_gateway":
        raise TargetFailure("selection", "Expected an mcp_gateway connection entry", operation="build_mcp_gateway_port")
    conn_ref = str(connection_entry.get("ref") or f"conn:{connection_entry.get('name') or ''}").strip()
    if not conn_ref.startswith("conn:") or len(conn_ref) <= 5:
        raise TargetFailure("malformed", f"Invalid MCP gateway connection ref {conn_ref!r}", operation="build_mcp_gateway_port")
    transport = str(connection_entry.get("transport") or "streamable_http").strip().lower()
    if transport not in VALID_TRANSPORTS:
        raise TargetFailure("malformed", f"Unsupported MCP gateway transport {transport!r}", operation="build_mcp_gateway_port")
    st = str(status or "bound").strip().lower()
    if st not in _VALID_GATEWAY_STATUSES:
        raise TargetFailure("malformed", f"Invalid MCP gateway status {st!r}", operation="build_mcp_gateway_port")
    bounds = connection_entry.get("bounds")
    if not isinstance(bounds, dict):
        raise TargetFailure("malformed", "MCP gateway entry missing bounds object", operation="build_mcp_gateway_port")
    max_tools = int(bounds.get("max_tools", 64))
    clean_tools: list[str] = []
    if tools is not None:
        if len(tools) > max_tools:
            raise TargetFailure(
                "policy",
                f"MCP gateway tool count ({len(tools)}) exceeds bounds.max_tools ({max_tools})",
                operation="build_mcp_gateway_port",
            )
        clean_tools = [scrub_uri_credentials(str(t)) for t in tools]
    endpoint_raw = connection_entry.get("endpoint") or connection_entry.get("resolved_endpoint")
    clean_endpoint = scrub_uri_credentials(str(endpoint_raw)) if endpoint_raw else None
    source_url_raw = connection_entry.get("source_url")
    clean_source_url = scrub_uri_credentials(str(source_url_raw)) if source_url_raw else None
    safe_error = scrub_uri_credentials(str(error)) if error else None

    payload: dict[str, Any] = {
        "schema": MCP_GATEWAY_PORT_SCHEMA,
        "connection_ref": conn_ref,
        "external": bool(connection_entry.get("external", True)),
        "in_place": bool(connection_entry.get("in_place", True)),
        "vendored": bool(connection_entry.get("vendored", False)),
        "source_url": clean_source_url,
        "transport": transport,
        "endpoint": clean_endpoint,
        "read_only": bool(connection_entry.get("read_only", True)),
        "bounds": dict(bounds),
        "status": st,
        "probe": probe,
        "tools": clean_tools if tools is not None else None,
        "response": response,
        "error": safe_error,
    }
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    max_bytes = int(bounds.get("max_bytes", 1024 * 1024))
    if len(encoded) > max_bytes:
        raise TargetFailure(
            "policy",
            f"MCP gateway payload ({len(encoded)} bytes) exceeds bounds.max_bytes ({max_bytes})",
            operation="build_mcp_gateway_port",
        )
    return payload
