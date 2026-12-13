"""User-only lifecycle hook validation and pure command/payload builders (no subprocess import in core)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex

VALID_HOOK_EVENTS = frozenset({"on_session_start", "pre_bash", "post_bash", "post_turn"})
DEFAULT_TIMEOUT_S = 15.0
MAX_TIMEOUT_S = 120.0


def normalize_user_hooks(hooks_spec: dict[str, Any], event: str) -> tuple[bool, str | None, list[dict[str, Any]]]:
    """Validate and normalize user-only hook specs; refuses repository/workspace origins."""
    if event not in VALID_HOOK_EVENTS:
        return False, f"unsupported hook event {event!r}", []
    origin = str(hooks_spec.get("origin") or hooks_spec.get("source") or "user_config").lower()
    if origin in ("repo", "repository", "workspace", "untrusted"):
        return False, f"refused untrusted hook origin {origin!r}", []

    raw_entries = hooks_spec.get(event)
    if isinstance(raw_entries, (str, dict)):
        raw_entries = [raw_entries]
    if not isinstance(raw_entries, list):
        return True, None, []

    normalized: list[dict[str, Any]] = []
    for item in raw_entries:
        cmd = item.strip() if isinstance(item, str) else str((item or {}).get("command") or "").strip()
        if not cmd:
            continue
        timeout_s = DEFAULT_TIMEOUT_S
        if isinstance(item, dict) and item.get("timeout_s") is not None:
            timeout_s = max(1.0, min(float(item["timeout_s"]), MAX_TIMEOUT_S))
        normalized.append({"command": cmd, "timeout_s": timeout_s})
    return True, None, normalized


def audit_hook_config(
    spec: dict[str, Any],
    *,
    source_origin: str = "user_config",
    target_path: str = "<hooks_audit>",
) -> dict[str, Any]:
    """Audit lifecycle hook configuration for origin safety, event validity & bounded timeouts."""
    origin = str(spec.get("origin") or spec.get("source") or source_origin).lower()
    hooks = spec.get("hooks") if isinstance(spec.get("hooks"), dict) else spec
    violations: list[str] = []
    if origin in ("repo", "repository", "workspace", "untrusted"):
        violations.append(f"untrusted_hook_origin:{origin}")

    configured_counts: dict[str, int] = {}
    if isinstance(hooks, dict):
        for ev, val in hooks.items():
            if ev in ("origin", "source"):
                continue
            if ev not in VALID_HOOK_EVENTS:
                violations.append(f"unsupported_event:{ev}")
                continue
            entries = [val] if isinstance(val, (str, dict)) else (val if isinstance(val, list) else [])
            valid_entries = 0
            for item in entries:
                if isinstance(item, str) and item.strip():
                    valid_entries += 1
                elif isinstance(item, dict) and isinstance(item.get("command"), str) and item["command"].strip():
                    valid_entries += 1
                    try:
                        raw_t = float(item.get("timeout_s", DEFAULT_TIMEOUT_S))
                    except (TypeError, ValueError):
                        raw_t = -1.0
                    if raw_t <= 0 or raw_t > MAX_TIMEOUT_S:
                        violations.append(f"timeout_out_of_bounds:{ev}:{raw_t}")
                else:
                    violations.append(f"malformed_hook_entry:{ev}")
            configured_counts[ev] = valid_entries

    data = {
        "origin": origin,
        "stdio_capture_mode": "temporary_file",
        "configured_counts": configured_counts,
        "valid": len(violations) == 0,
        "violations": violations,
    }
    facets = {
        "lifecycle_hooks_audit": make_facet(
            "lifecycle_hooks_audit",
            data,
            coverage=CoverageDeclaration.complete("root"),
            item_count=sum(configured_counts.values()),
        )
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="lifecycle_hooks_audit",
        facets=facets,
        signatures=[make_signature("lifecycle_hooks", origin, {"valid": data["valid"]})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(data, sort_keys=True)),
    )


def prepare_hook_payload(event: str, payload: dict[str, Any], *, cwd: Path | None = None) -> bytes:
    """Serialize bounded JSON stdin payload for hook invocation."""
    body = {"event": event, **payload}
    if cwd is not None and "cwd" not in body:
        body["cwd"] = str(cwd)
    return (json.dumps(body, ensure_ascii=False) + "\n").encode("utf-8")
