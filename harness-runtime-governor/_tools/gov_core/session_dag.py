"""Branchable JSONL session-tree DAG auditor & provider-safe tool-history repair."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text


def audit_and_repair_session_tree(
    events: list[dict[str, Any]],
    *,
    source_label: str = "<session_jsonl>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Validate JSONL session DAG (cycles, orphans, branches) and repair unpaired tool calls."""
    b = budgets or Budgets()
    items = events[: b.max_events]
    by_id: dict[str, dict[str, Any]] = {}
    orphans: list[str] = []
    branches: list[str] = []
    children: dict[str, list[str]] = {}

    for idx, ev in enumerate(items):
        eid = str(ev.get("id") or f"ev-{idx + 1:04d}")
        by_id[eid] = ev

    for eid, ev in by_id.items():
        pid = ev.get("parent_id")
        if pid is not None and str(pid) not in by_id:
            orphans.append(eid)
        elif pid is not None:
            children.setdefault(str(pid), []).append(eid)
            if len(children[str(pid)]) > 1 and str(pid) not in branches:
                branches.append(str(pid))

    # Cycle detection
    cycles: list[str] = []
    for eid in by_id:
        seen: set[str] = set()
        cur: str | None = eid
        while cur is not None and cur in by_id:
            if cur in seen:
                cycles.append(eid)
                break
            seen.add(cur)
            p = by_id[cur].get("parent_id")
            cur = str(p) if p is not None else None

    # Provider-safe tool call / result pairing
    pending_calls: dict[str, dict[str, Any]] = {}
    repaired_events: list[dict[str, Any]] = []
    unpaired_calls: list[str] = []
    dangling_results: list[str] = []

    for idx, ev in enumerate(items):
        role = str(ev.get("role") or ev.get("type") or "")
        tc_id = ev.get("tool_call_id")
        repaired_events.append(ev)
        if role == "tool_call" and tc_id:
            pending_calls[str(tc_id)] = ev
        elif role == "tool_result" and tc_id:
            if str(tc_id) in pending_calls:
                pending_calls.pop(str(tc_id))
            else:
                dangling_results.append(str(tc_id))

    for tc_id, call_ev in pending_calls.items():
        unpaired_calls.append(tc_id)
        repaired_events.append({
            "id": f"repair-{tc_id}",
            "parent_id": call_ev.get("id"),
            "role": "tool_result",
            "tool_call_id": tc_id,
            "synthetic_repair": True,
            "status": "error_orphaned_tool_call",
        })

    valid_dag = len(orphans) == 0 and len(cycles) == 0
    facets = {
        "session_dag": make_facet(
            "session_dag",
            {
                "valid_dag": valid_dag,
                "event_count": len(items),
                "branch_points": branches,
                "orphan_ids": orphans,
                "cycle_nodes": cycles,
                "unpaired_tool_calls": unpaired_calls,
                "dangling_tool_results": dangling_results,
                "repaired_event_count": len(repaired_events),
            },
            coverage=CoverageDeclaration.complete("session_dag"),
            item_count=len(items),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="session_tree_dag",
        facets=facets,
        signatures=[make_signature("session_dag", "valid" if valid_dag else "defects", {"repairs": len(unpaired_calls)})],
        source_mode="offline_capture",
        sha256=sha256_hex(json.dumps(items, sort_keys=True)),
    )


def audit_session_jsonl_file(path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    text = bounded_read_text(path, b.max_bytes, operation="audit_session_jsonl_file")
    events: list[dict[str, Any]] = []
    for idx, line in enumerate(text.splitlines(), 1):
        clean = line.strip()
        if not clean:
            continue
        try:
            obj = json.loads(clean)
        except json.JSONDecodeError as exc:
            raise TargetFailure("malformed", f"Invalid JSONL line {idx}: {exc}", operation="audit_session_jsonl_file", path=path, format="jsonl") from exc
        if isinstance(obj, dict):
            events.append(obj)
    return audit_and_repair_session_tree(events, source_label=str(path), budgets=b)
