"""Read-only IDE brain plan-evolution and autobiographical timeline miner."""

from __future__ import annotations

from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure


def mine_brain_timeline(events: list[dict[str, Any]], *, source_label: str = "mind:timeline") -> dict[str, Any]:
    """Build a deterministically sorted plan/decision evolution timeline from IDE brain records."""
    if not isinstance(events, list) or not events:
        raise TargetFailure("selection", "Timeline events must be a non-empty list", operation="mine_brain_timeline")

    normalized: list[dict[str, Any]] = []
    decision_turns = 0
    for idx, ev in enumerate(events):
        if not isinstance(ev, dict) or not ev.get("timestamp") or not ev.get("summary"):
            raise TargetFailure("malformed", f"Event #{idx} requires 'timestamp' and 'summary'", operation="mine_brain_timeline")
        kind = str(ev.get("kind") or "observation")
        if kind in {"plan_revision", "decision", "pivot"}:
            decision_turns += 1
        normalized.append({
            "timestamp": str(ev["timestamp"]),
            "kind": kind,
            "artifact": str(ev.get("artifact") or "implementation_plan.md"),
            "summary": str(ev["summary"]).strip(),
            "event_sha256": sha256_hex(f"{ev['timestamp']}:{kind}:{ev['summary']}"),
        })

    ordered = sorted(normalized, key=lambda item: (item["timestamp"], item["event_sha256"]))
    artifacts = sorted({item["artifact"] for item in ordered})
    data = {
        "event_count": len(ordered),
        "decision_turn_count": decision_turns,
        "distinct_artifacts": artifacts,
        "earliest_utc": ordered[0]["timestamp"],
        "latest_utc": ordered[-1]["timestamp"],
        "timeline": ordered,
    }
    sigs = [make_signature("brain_timeline", source_label, {"events": len(ordered), "decision_turns": decision_turns})]
    return make_envelope(
        target_path=source_label,
        detected_kind="brain_timeline_report",
        facets={"brain_timeline": make_facet("brain_timeline", data, coverage=CoverageDeclaration.complete("brain_timeline"), item_count=len(ordered))},
        signatures=sigs,
        sha256=sha256_hex(f"{source_label}:{len(ordered)}:{ordered[-1]['event_sha256']}"),
    )
