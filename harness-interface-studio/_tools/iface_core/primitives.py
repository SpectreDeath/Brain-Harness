"""Pure-stdlib UI Behavior Primitive, WebMCP bridge & Tri-Modal (ARIA/SSR/RTL) contract auditor."""

from __future__ import annotations

import re
from typing import Any

from .envelope import make_envelope
from .io_guard import TargetFailure

KEBAB_RX = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
SSR_FORBIDDEN_TOKENS = ("document.", "window.", "Date.now(", "Math.random(", "crypto.randomUUID(")
WAI_ARIA_ROLES = frozenset({
    "accordion", "alertdialog", "button", "checkbox", "combobox",
    "dialog", "listbox", "menu", "menubar", "popover",
    "radiogroup", "slider", "switch", "tabs", "tooltip",
})
ACTION_SYNONYMS = {
    "open": "setOpen",
    "close": "setOpen",
    "show": "setOpen",
    "hide": "setOpen",
    "toggle": "setOpen",
    "select": "setValue",
}


def audit_ui_primitive(payload: dict[str, Any], *, target_path: str = "<primitive>") -> dict[str, Any]:
    """Audit headless slot naming, controlled/default exclusivity, live keys, WebMCP redaction & SSR/RTL safety."""
    if not isinstance(payload, dict):
        raise TargetFailure("malformed", "UI primitive spec must be a JSON object", operation="audit_ui_primitive")

    name = str(payload.get("name") or "")
    controlled = list(payload.get("controlled") or [])
    defaults = list(payload.get("default_keys") or [])
    live = list(payload.get("live") or [])
    api_actions = set(payload.get("api_actions") or [])
    agent_actions = list(payload.get("agent_actions") or [])
    role = str(payload.get("aria_role") or "dialog").lower()
    ssr_source = str(payload.get("ssr_source") or "")
    dom_nodes = list(payload.get("dom_nodes") or [])

    violations: list[str] = []
    if not KEBAB_RX.match(name):
        violations.append(f"Primitive name {name!r} must be kebab-case")

    controlled_norm = {k.lower() for k in controlled}
    for dk in defaults:
        base = dk[7:].lower() if dk.lower().startswith("default") else dk.lower()
        if base in controlled_norm:
            violations.append(f"Controlled/default collision on {dk!r}")

    overlap_live = set(controlled) & set(live)
    if overlap_live:
        violations.append(f"Live keys overlap controlled keys: {sorted(overlap_live)}")

    missing_actions = [a for a in agent_actions if ACTION_SYNONYMS.get(a, a) not in api_actions and a not in api_actions]
    if missing_actions:
        violations.append(f"agent_actions missing on api: {missing_actions}")

    if role not in WAI_ARIA_ROLES:
        violations.append(f"Unsupported WAI-ARIA APG role: {role!r}")

    ssr_leaks = [tok for tok in SSR_FORBIDDEN_TOKENS if tok in ssr_source]
    if ssr_leaks:
        violations.append(f"SSR browser global leaks: {ssr_leaks}")

    sanitized_nodes: list[dict[str, Any]] = []
    secret_redactions = 0
    confirm_gates = 0
    hidden_stripped = 0
    for node in dom_nodes:
        if not isinstance(node, dict):
            continue
        if node.get("data_agent_hidden"):
            hidden_stripped += 1
            continue
        copy_node = dict(node)
        if copy_node.get("data_agent_secret"):
            copy_node["value"] = "[redacted]"
            secret_redactions += 1
        prompt = str(copy_node.get("data_agent_confirm") or "")
        if prompt:
            confirm_gates += 1
            if len(prompt) > 200:
                violations.append("data-agent-confirm prompt exceeds 200 chars")
        sanitized_nodes.append(copy_node)

    data = {
        "name": name,
        "aria_role": role,
        "rtl_mirrored": bool(payload.get("rtl_mirrored", True)),
        "valid": len(violations) == 0,
        "violations": violations,
        "sanitized_snapshot_count": len(sanitized_nodes),
        "hidden_stripped": hidden_stripped,
        "secret_redactions": secret_redactions,
        "confirm_gates": confirm_gates,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="ui_primitive_audit",
        facets={"ui_primitive": {"state": "available", "data": data}},
    )
