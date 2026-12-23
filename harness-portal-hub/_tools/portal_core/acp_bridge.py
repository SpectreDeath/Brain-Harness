"""Pure-stdlib ACP / A2A v1.0 agent-to-agent capability cards and tamper-evident handoff routing."""

from __future__ import annotations

import re
from typing import Any

from .connectors import scrub_uri_credentials
from .envelope import make_envelope
from .io_guard import TargetFailure, canonical_json, sha256_hex
from .mcp_bridge import audit_session_mcp_bindings

VALID_AGENT_PROTOCOLS = frozenset({"acp/1", "a2a/1.0"})
VALID_TASK_STATES = frozenset({"submitted", "working", "input_required", "completed", "failed", "canceled"})
VALID_PORTS = frozenset({"kg_triples/1", "bundle/2", "envelope/1", "sarif/2.1.0", "geojson/1", "records/1", "action_proposal/1", "eval_report/1", "mcp_gateway/1", "pipeline_report/1", "json/any"})
_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")


def validate_agent_card(card: dict[str, Any], *, target_path: str = "<agent_card>") -> dict[str, Any]:
    """Validate an ACP/A2A Agent Card for protocol conformance, port compatibility & trust boundaries."""
    if not isinstance(card, dict):
        raise TargetFailure("malformed", "Agent card must be a JSON object", operation="validate_agent_card")

    agent_id = str(card.get("agent_id") or "")
    protocol = str(card.get("protocol") or "acp/1").lower()
    endpoint = scrub_uri_credentials(str(card.get("endpoint") or ""))
    auth_mode = str(card.get("auth_mode") or "bearer_env").lower()
    capabilities = [str(c) for c in (card.get("capabilities") or [])]
    input_ports = [str(p) for p in (card.get("input_ports") or ["json/any"])]
    output_ports = [str(p) for p in (card.get("output_ports") or ["json/any"])]
    trust_boundary = str(card.get("trust_boundary") or "sandboxed_local")

    violations: list[str] = []
    if not agent_id or not _SAFE_ID_RX.match(agent_id):
        violations.append(f"Invalid agent_id {agent_id!r}")
    if protocol not in VALID_AGENT_PROTOCOLS:
        violations.append(f"Unsupported agent protocol {protocol!r}")
    if not endpoint:
        violations.append("Agent endpoint URI is required")
    if auth_mode not in ("none_loopback", "bearer_env", "mtls", "oauth2_pkce"):
        violations.append(f"Unsupported auth_mode {auth_mode!r}")
    if not capabilities:
        violations.append("Agent card must declare at least one capability")
    for p in (*input_ports, *output_ports):
        if p not in VALID_PORTS:
            violations.append(f"Unsupported port contract {p!r}")

    data = {
        "agent_id": agent_id,
        "protocol": protocol,
        "endpoint": endpoint,
        "auth_mode": auth_mode,
        "capabilities": capabilities,
        "input_ports": input_ports,
        "output_ports": output_ports,
        "trust_boundary": trust_boundary,
        "valid": len(violations) == 0,
        "violations": violations,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="portal_acp_agent_card",
        facets={"acp_agent_card": {"state": "available", "data": data}},
    )


def route_acp_handoff(handoff: dict[str, Any], *, target_path: str = "<acp_handoff>") -> dict[str, Any]:
    """Validate and seal an ACP/A2A agent-to-agent task handoff with cycle & hop-budget enforcement."""
    if not isinstance(handoff, dict):
        raise TargetFailure("malformed", "ACP handoff payload must be a JSON object", operation="route_acp_handoff")

    protocol = str(handoff.get("protocol") or "acp/1").lower()
    sender = str(handoff.get("sender_agent") or "")
    recipient = str(handoff.get("recipient_agent") or "")
    intent = scrub_uri_credentials(str(handoff.get("intent") or ""))
    state = str(handoff.get("state") or "submitted").lower()
    payload_port = str(handoff.get("payload_port") or "json/any")
    hop_count = int(handoff.get("hop_count", 1))
    max_hops = max(1, int(handoff.get("max_hops", 6)))
    visited = [str(a) for a in (handoff.get("visited_agents") or ([sender] if sender else []))]
    correlation_id = str(handoff.get("correlation_id") or "acp-corr-001")

    violations: list[str] = []
    if protocol not in VALID_AGENT_PROTOCOLS:
        violations.append(f"Unsupported protocol {protocol!r}")
    if not sender or not recipient:
        violations.append("Both sender_agent and recipient_agent are required")
    if sender and sender == recipient:
        violations.append("Self-routing handoff loop detected (sender == recipient)")
    if recipient and recipient in visited:
        violations.append(f"Agent routing cycle detected: {recipient!r} already in visited_agents")
    if hop_count > max_hops:
        violations.append(f"hop_count ({hop_count}) exceeds max_hops ({max_hops})")
    if state not in VALID_TASK_STATES:
        violations.append(f"Invalid ACP task state {state!r}")
    if payload_port not in VALID_PORTS:
        violations.append(f"Unsupported payload_port {payload_port!r}")
    if not _SAFE_ID_RX.match(correlation_id):
        violations.append(f"Unsafe correlation_id {correlation_id!r}")

    if "session_mcp_servers" in handoff:
        mcp_audit = audit_session_mcp_bindings(
            {
                "mcpServers": handoff.get("session_mcp_servers"),
                "global_server_names": handoff.get("global_server_names") or (),
                "disconnected_servers": handoff.get("disconnected_servers") or (),
                "active_calls": handoff.get("active_calls") or (),
                "requested_calls": handoff.get("requested_calls") or (),
            },
            target_path=target_path,
        )["facets"]["session_mcp_audit"]["data"]
        violations.extend(mcp_audit["violations"])

    core_msg = {
        "protocol": protocol,
        "sender_agent": sender,
        "recipient_agent": recipient,
        "intent": intent,
        "state": state,
        "payload_port": payload_port,
        "hop_count": hop_count,
        "max_hops": max_hops,
        "visited_agents": visited + ([recipient] if recipient and recipient not in visited else []),
        "correlation_id": correlation_id,
    }
    task_id = "acp:" + sha256_hex(canonical_json(core_msg))
    data = {
        **core_msg,
        "task_id": task_id,
        "valid": len(violations) == 0,
        "violations": violations,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="portal_acp_handoff",
        facets={"acp_handoff": {"state": "available", "data": data}},
    )
