"""High-scale session trajectory ingestion with overlapping k-step window indexing."""

from __future__ import annotations

from collections import Counter
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure


def harvest_trajectory_okf(
    events: list[dict[str, Any]],
    *,
    budgets: Budgets | None = None,
    source_label: str = "distill:trajectory",
) -> dict[str, Any]:
    """Extract failing->recovered patterns and overlapping k-step action windows from trajectories."""
    b = budgets or Budgets()
    if not isinstance(events, list) or not events:
        raise TargetFailure("selection", "Trajectory requires a non-empty event list", operation="harvest_trajectory_okf")

    omitted = max(0, len(events) - b.max_events)
    scanned = events[: b.max_events]

    actions: list[str] = []
    failures = 0
    recoveries = 0
    prev_failed = False

    for idx, ev in enumerate(scanned):
        if not isinstance(ev, dict) or not ev.get("action"):
            raise TargetFailure("malformed", f"Trajectory event #{idx} requires 'action'", operation="harvest_trajectory_okf")
        action = str(ev["action"]).strip()
        status = str(ev.get("status") or "ok").lower()
        actions.append(action)
        if status in {"error", "fail", "failed"}:
            failures += 1
            prev_failed = True
        else:
            if prev_failed:
                recoveries += 1
            prev_failed = False

    w = max(2, min(b.window_size, len(actions))) if len(actions) >= 2 else 1
    windows = [" -> ".join(actions[i : i + w]) for i in range(max(1, len(actions) - w + 1))]
    motif_counts = Counter(windows)
    top_motifs = [{"sequence": seq, "count": cnt} for seq, cnt in motif_counts.most_common(5)]

    data = {
        "event_count": len(scanned),
        "failure_count": failures,
        "recovery_count": recoveries,
        "window_size": w,
        "window_count": len(windows),
        "top_motifs": top_motifs,
    }
    cov = CoverageDeclaration(scope="trajectory_okf", status="partial" if omitted else "complete", truncated=bool(omitted), omitted_count=omitted)
    sigs = [make_signature("trajectory_okf", source_label, {"events": len(scanned), "recoveries": recoveries})]
    return make_envelope(
        target_path=source_label,
        detected_kind="trajectory_okf_summary",
        facets={"trajectory_okf": make_facet("trajectory_okf", data, coverage=cov, item_count=len(scanned))},
        signatures=sigs,
        sha256=sha256_hex(f"{source_label}:{len(scanned)}:{failures}:{recoveries}"),
    )
