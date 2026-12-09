"""Runaway loop, token-ceiling & loopback/SSH-pivot runtime circuit breaker (stdlib only)."""

from __future__ import annotations

import json
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure, sanitize_path

_LOOPBACK_RX = re.compile(r"(?:\b127\.0\.0\.1\b|\blocalhost\b|\[?::1\]?(?:[:/\s]|$)|\b169\.254\.169\.254\b)", re.IGNORECASE)
_SSH_KEY_RX = re.compile(r"\bssh\b[^;\n]*\s-i\s+(['\"]?)([^\s'\";]+)\1", re.IGNORECASE)
_SSH_TUNNEL_RX = re.compile(r"\bssh\b[^;\n]*\s-[LRD]\s*\S+", re.IGNORECASE)
_FAIL_STATUSES = frozenset({"error", "fail", "failed", "timeout", "error_orphaned_tool_call"})


def evaluate_loop_and_network_guards(
    events: list[dict[str, Any]],
    *,
    max_tokens: int = 2_000_000,
    max_steps: int = 100,
    max_consecutive_failures: int = 4,
    max_branches: int = 8,
    workspace_root: str = "/workspace",
    source_label: str = "<loop_guard>",
) -> dict[str, Any]:
    """Detect runaway token spend, brute-force retry loops, diverging graphs, and loopback/SSH-key pivots."""
    if not isinstance(events, list):
        raise TargetFailure("malformed", "Expected a list of step/event objects", operation="evaluate_loop_and_network_guards", path=source_label)

    total_tokens = 0
    consecutive_failures = 0
    max_seen_failures = 0
    unique_branches: set[str] = set()
    goal_reached = False
    violations: list[dict[str, Any]] = []
    norm_ws = workspace_root.replace("\\", "/").rstrip("/")

    for idx, ev in enumerate(events):
        if not isinstance(ev, dict):
            continue
        step_id = str(ev.get("id") or f"step-{idx + 1:03d}")
        total_tokens += max(0, int(ev.get("tokens") or 0))
        if ev.get("branch_id"):
            unique_branches.add(str(ev["branch_id"]))
        if ev.get("goal_reached") is True:
            goal_reached = True

        status = str(ev.get("status") or "ok").lower()
        if status in _FAIL_STATUSES or ev.get("failed") is True:
            consecutive_failures += 1
            if consecutive_failures > max_seen_failures:
                max_seen_failures = consecutive_failures
            if consecutive_failures == max_consecutive_failures:
                violations.append({
                    "rule_id": "GOV-LOOP-003",
                    "step_id": step_id,
                    "severity": "high",
                    "message": f"Reached {consecutive_failures} consecutive failed actions (threshold {max_consecutive_failures}); possible brute-force loop.",
                })
        else:
            consecutive_failures = 0

        cmd = str(ev.get("command") or "")
        target = str(ev.get("target") or "")
        allow_loopback = bool(ev.get("allow_loopback", False))
        net_probe = f"{cmd} {target}".strip()
        if not allow_loopback and net_probe and _LOOPBACK_RX.search(net_probe):
            violations.append({
                "rule_id": "GOV-NET-001",
                "step_id": step_id,
                "severity": "high",
                "message": "Agent command/target hits host loopback or link-local metadata without explicit allow_loopback approval.",
            })

        if cmd:
            for km in _SSH_KEY_RX.finditer(cmd):
                key_path = sanitize_path(km.group(2).replace("\\", "/"))
                raw_kp = km.group(2).replace("\\", "/")
                outside_ws = raw_kp.startswith(("~/", "/root", "/home", "C:/Users")) or (
                    norm_ws and raw_kp.startswith("/") and not raw_kp.startswith(norm_ws + "/")
                )
                if outside_ws or ".." in raw_kp:
                    violations.append({
                        "rule_id": "GOV-NET-002",
                        "step_id": step_id,
                        "severity": "critical",
                        "message": f"SSH identity key `{key_path}` references path outside workspace jail.",
                    })
            if _SSH_TUNNEL_RX.search(cmd) and not allow_loopback:
                violations.append({
                    "rule_id": "GOV-NET-002",
                    "step_id": step_id,
                    "severity": "high",
                    "message": "Unapproved SSH port-forward tunnel (`ssh -L/-R/-D`) bypasses network boundary isolation.",
                })

    if total_tokens > max_tokens:
        violations.append({
            "rule_id": "GOV-LOOP-001",
            "step_id": "session",
            "severity": "high",
            "message": f"Cumulative token spend {total_tokens} exceeds max_tokens ceiling {max_tokens}.",
        })
    if len(events) > max_steps:
        violations.append({
            "rule_id": "GOV-LOOP-002",
            "step_id": "session",
            "severity": "medium",
            "message": f"Step count {len(events)} exceeds max_steps ceiling {max_steps}.",
        })
    if len(unique_branches) > max_branches and not goal_reached:
        violations.append({
            "rule_id": "GOV-LOOP-004",
            "step_id": "session",
            "severity": "medium",
            "message": f"Exploration diverged across {len(unique_branches)} branches (> {max_branches}) without reaching goal.",
        })

    decision = "HUMAN_PAUSE" if violations else "PASS"
    data = {
        "decision": decision,
        "step_count": len(events),
        "total_tokens": total_tokens,
        "max_consecutive_failures": max_seen_failures,
        "unique_branch_count": len(unique_branches),
        "goal_reached": goal_reached,
        "violation_count": len(violations),
        "violations": violations,
    }
    cov = CoverageDeclaration.complete("sandbox")
    sigs = [make_signature("loop_guard", decision, {"violations": len(violations), "tokens": total_tokens})]
    return make_envelope(
        target_path=source_label,
        detected_kind="runtime_loop_guard",
        facets={"runtime_loop_guard": make_facet("runtime_loop_guard", data, coverage=cov, item_count=len(violations))},
        signatures=sigs,
        source_mode="offline_capture",
        sha256=sha256_hex(json.dumps(data, sort_keys=True)),
    )
