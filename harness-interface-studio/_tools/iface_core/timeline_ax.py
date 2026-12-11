"""Pure-stdlib HyperFrames 16:9 GSAP timeline compiler & desktop accessibility tree router."""

from __future__ import annotations

import hashlib
from typing import Any

from .envelope import make_envelope
from .io_guard import TargetFailure

VALID_RESOLUTIONS = {(1280, 720), (1920, 1080)}
VALID_TRANSITIONS = frozenset({"fade", "slide", "zoom", "cut"})


def compile_hyperframes_timeline(payload: dict[str, Any], *, target_path: str = "<timeline>") -> dict[str, Any]:
    """Validate 16:9 aspect resolution, bounded scene durations, transitions & frame budget."""
    if not isinstance(payload, dict):
        raise TargetFailure("malformed", "Timeline payload must be a JSON object", operation="compile_hyperframes_timeline")

    width = int(payload.get("width", 1920))
    height = int(payload.get("height", 1080))
    fps = max(1, int(payload.get("fps", 30)))
    scenes = list(payload.get("scenes") or [])
    if not scenes:
        raise TargetFailure("malformed", "Timeline requires at least one scene", operation="compile_hyperframes_timeline")

    issues: list[str] = []
    if (width, height) not in VALID_RESOLUTIONS:
        issues.append(f"Resolution {width}x{height} must be 16:9 (1280x720 or 1920x1080)")

    compiled: list[dict[str, Any]] = []
    cursor_ms = 0
    for idx, sc in enumerate(scenes):
        if not isinstance(sc, dict):
            raise TargetFailure("malformed", f"Scene #{idx} must be a JSON object", operation="compile_hyperframes_timeline")
        sid = str(sc.get("id") or f"scene-{idx + 1}")
        dur_ms = int(sc.get("duration_ms", 0))
        trans = str(sc.get("transition") or "fade").lower()
        if not (1000 <= dur_ms <= 10000):
            issues.append(f"Scene {sid!r} duration_ms={dur_ms} outside [1000, 10000]")
        if trans not in VALID_TRANSITIONS:
            issues.append(f"Scene {sid!r} unsupported transition {trans!r}")
        frames = round((dur_ms / 1000.0) * fps)
        compiled.append({"id": sid, "start_ms": cursor_ms, "end_ms": cursor_ms + dur_ms, "frames": frames, "transition": trans})
        cursor_ms += dur_ms

    data = {
        "resolution": f"{width}x{height}",
        "fps": fps,
        "scene_count": len(compiled),
        "total_duration_ms": cursor_ms,
        "total_frames": sum(c["frames"] for c in compiled),
        "valid": len(issues) == 0,
        "issues": issues,
        "scenes": compiled,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="hyperframes_timeline",
        facets={"hyperframes_timeline": {"state": "available", "data": data}},
    )


def route_desktop_ax_tree(payload: dict[str, Any], *, target_path: str = "<ax_tree>") -> dict[str, Any]:
    """Allocate qualified @<snap>:eN desktop accessibility refs and redact password/secret nodes."""
    if not isinstance(payload, dict):
        raise TargetFailure("malformed", "Desktop accessibility payload must be a JSON object", operation="route_desktop_ax_tree")

    window_title = str(payload.get("window_title") or "DesktopApp")
    nodes = list(payload.get("nodes") or [])
    max_retries = int(payload.get("max_retries", 2))
    snap_id = "s" + hashlib.sha256(f"{window_title}:{len(nodes)}".encode()).hexdigest()[:7]

    allocated: list[dict[str, Any]] = []
    redacted_count = 0
    for idx, node in enumerate(nodes, 1):
        if not isinstance(node, dict):
            continue
        role = str(node.get("role") or "unknown").lower()
        if role == "chromium_wrapper":
            # Web-wrapper transparency bypass consumes zero logical depth
            continue
        sensitive = bool(node.get("is_password") or node.get("sensitive"))
        val = "[redacted]" if sensitive else node.get("value")
        if sensitive:
            redacted_count += 1
        allocated.append({
            "ref": f"@{snap_id}:e{idx}",
            "role": role,
            "name": str(node.get("name") or ""),
            "value": val,
            "retry_safe": bool(node.get("idempotent", role != "destructive_button")),
        })

    data = {
        "window_title": window_title,
        "snapshot_id": snap_id,
        "allocated_ref_count": len(allocated),
        "redacted_secret_nodes": redacted_count,
        "bounded_retry_budget": min(3, max(0, max_retries)),
        "refs": allocated,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="desktop_ax_snapshot",
        facets={"desktop_ax": {"state": "available", "data": data}},
    )
