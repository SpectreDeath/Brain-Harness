"""Pure-stdlib Gradio Blocks reactive DAG, shared state isolation & queue auditor."""

from __future__ import annotations

from typing import Any

from .envelope import make_envelope
from .io_guard import TargetFailure


def _has_cycle(edges: list[tuple[str, str]]) -> bool:
    adj: dict[str, list[str]] = {}
    for src, dst in edges:
        adj.setdefault(src, []).append(dst)
    visiting: set[str] = set()
    visited: set[str] = set()

    def dfs(node: str) -> bool:
        if node in visiting:
            return True
        if node in visited:
            return False
        visiting.add(node)
        for nxt in adj.get(node, []):
            if dfs(nxt):
                return True
        visiting.remove(node)
        visited.add(node)
        return False

    return any(dfs(n) for n in list(adj))


def audit_gradio_blocks(payload: dict[str, Any], *, target_path: str = "<gradio>") -> dict[str, Any]:
    """Validate Gradio Blocks reactive DAG acyclicity, session state isolation & queue limits."""
    if not isinstance(payload, dict):
        raise TargetFailure("malformed", "Gradio app spec must be a JSON object", operation="audit_gradio_blocks")

    app_name = str(payload.get("app_name") or "gradio-app")
    edges_raw = list(payload.get("events") or [])
    edges: list[tuple[str, str]] = []
    for e in edges_raw:
        if isinstance(e, dict):
            edges.append((str(e.get("trigger") or ""), str(e.get("target") or "")))
        elif isinstance(e, (list, tuple)) and len(e) >= 2:
            edges.append((str(e[0]), str(e[1])))

    cyclic = _has_cycle(edges)
    shared_globals = list(payload.get("shared_mutable_globals") or [])
    logic_separated = bool(payload.get("logic_separated", True))
    concurrency_limit = int(payload.get("concurrency_limit", 4))

    issues: list[str] = []
    if cyclic:
        issues.append("Reactive Blocks event graph contains a feedback cycle")
    if shared_globals:
        issues.append(f"Module-level mutable globals leak across sessions: {shared_globals}")
    if not logic_separated:
        issues.append("Business logic is tightly coupled inside UI callback handlers")
    if concurrency_limit < 1 or concurrency_limit > 64:
        issues.append(f"Queue concurrency_limit {concurrency_limit} outside safe bounds [1, 64]")

    data = {
        "app_name": app_name,
        "edge_count": len(edges),
        "dag_acyclic": not cyclic,
        "shared_mutable_globals": shared_globals,
        "logic_separated": logic_separated,
        "concurrency_limit": concurrency_limit,
        "valid": len(issues) == 0,
        "issues": issues,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="gradio_blocks_audit",
        facets={"gradio_audit": {"state": "available", "data": data}},
    )
