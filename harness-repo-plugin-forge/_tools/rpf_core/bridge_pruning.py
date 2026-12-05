"""BrainBridge index pruning and architectural commit trajectory summarizer."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .four_axis_audit import PRUNED_PARTS
from .io_guard import TargetFailure


def analyze_bridge_trajectory(
    paths: list[str],
    commits: list[dict[str, str]] | None = None,
    *,
    source_label: str = "rpf:bridge",
) -> dict[str, Any]:
    """Filter candidate bridge files using BrainBridge pruning rules and group commit touchpoints."""
    if not isinstance(paths, list) or not paths:
        raise TargetFailure("selection", "Bridge analyzer requires a non-empty 'paths' list", operation="analyze_bridge_trajectory")

    retained: list[str] = []
    pruned: list[str] = []
    for raw in paths:
        norm = str(raw).replace("\\", "/")
        parts = set(PurePosixPath(norm).parts[:-1])
        if parts & PRUNED_PARTS or any(norm.startswith(p + "/") for p in PRUNED_PARTS):
            pruned.append(norm)
        else:
            retained.append(norm)

    commit_list = commits or []
    breaking_commits = [c["sha"] for c in commit_list if isinstance(c, dict) and c.get("kind") == "architecture" and c.get("sha")]

    data = {
        "input_paths": len(paths),
        "retained_count": len(retained),
        "pruned_count": len(pruned),
        "retained_paths": retained,
        "pruned_paths": pruned,
        "commit_count": len(commit_list),
        "architecture_commits": breaking_commits,
    }
    sigs = [make_signature("bridge_pruning", source_label, {"retained": len(retained), "pruned": len(pruned)})]
    return make_envelope(
        target_path=source_label,
        detected_kind="bridge_pruning_report",
        facets={"bridge_pruning": make_facet("bridge_pruning", data, coverage=CoverageDeclaration.complete("bridge_pruning"), item_count=len(retained))},
        signatures=sigs,
        sha256=sha256_hex(f"{source_label}:{len(retained)}:{len(pruned)}"),
    )
