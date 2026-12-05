"""Multi-bot turn leases, hop-depth guards, and Orca FIFO composite-thread settlement."""

from __future__ import annotations

import json
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets


def schedule_orca_turns(
    tasks: list[dict[str, Any]],
    *,
    swarm_id: str = "swarm-01",
    max_hop_depth: int = 4,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Verify multi-bot turn leases, hop-depth bounds & composite thread keying in FIFO order."""
    b = budgets or Budgets()
    cap = min(max_hop_depth, b.max_hop_depth)
    active_leases: dict[str, str] = {}
    violations: list[dict[str, Any]] = []
    settled: list[dict[str, Any]] = []

    for idx, task in enumerate(tasks):
        tid = str(task.get("task_id") or f"task-{idx + 1:03d}")
        worker = str(task.get("worker") or "worker-1")
        lane = str(task.get("lane") or "default")
        hop = int(task.get("hop_depth", 0))
        target_resource = str(task.get("worktree") or task.get("resource") or "")
        composite_key = f"{swarm_id}::{worker}::{lane}"

        task_errors: list[str] = []
        if hop > cap:
            task_errors.append(f"hop_depth_exceeded:{hop}>{cap}")
        if target_resource:
            owner = active_leases.get(target_resource)
            if owner is not None and owner != worker and not task.get("release_prior_lease"):
                task_errors.append(f"worktree_lease_conflict:{target_resource}_held_by_{owner}")
            else:
                active_leases[target_resource] = worker

        if task_errors:
            violations.append({"task_id": tid, "worker": worker, "reasons": task_errors})
        else:
            settled.append({
                "seq": idx + 1,
                "task_id": tid,
                "worker": worker,
                "composite_thread_key": composite_key,
                "hop_depth": hop,
                "worktree": target_resource,
                "status": "SETTLED",
            })

    facets = {
        "turn_schedule": make_facet(
            "turn_schedule",
            {
                "swarm_id": swarm_id,
                "max_hop_depth": cap,
                "submitted_count": len(tasks),
                "settled_count": len(settled),
                "violation_count": len(violations),
                "settled": settled,
                "violations": violations,
            },
            coverage=CoverageDeclaration.complete("turns"),
            item_count=len(tasks),
        )
    }
    return make_envelope(
        target_path=f"{swarm_id}:turns",
        detected_kind="orca_turn_schedule",
        facets=facets,
        signatures=[make_signature("orca_fifo", "clean" if not violations else "conflicts", {"settled": len(settled)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(tasks, sort_keys=True)),
    )
