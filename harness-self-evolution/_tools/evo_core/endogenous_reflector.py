"""Endogenous report/log reflection & staged proposal drafter (never auto-adopts)."""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, bounded_read_json


def reflect_on_trajectories(
    trajectories: list[dict[str, Any]],
    *,
    min_recurrence: int = 2,
    source_label: str = "<trajectories>",
) -> dict[str, Any]:
    """Extract recurring failure motifs and stage non-auto-adopted proposal drafts."""
    motif_counts: Counter[str] = Counter()
    motif_examples: dict[str, list[str]] = {}

    for idx, tr in enumerate(trajectories):
        tid = str(tr.get("run_id") or f"run-{idx + 1:03d}")
        for err in tr.get("errors") or []:
            key = str(err).strip()
            if key:
                motif_counts[key] += 1
                motif_examples.setdefault(key, []).append(tid)

    staged_proposals: list[dict[str, Any]] = []
    for motif, cnt in sorted(motif_counts.items(), key=lambda kv: (-kv[1], kv[0])):
        if cnt >= min_recurrence:
            staged_proposals.append({
                "proposal_id": f"prop-{sha256_hex(motif)[:10]}",
                "cue": f"recurring_failure:{motif}",
                "lesson": f"Mitigate recurring failure motif `{motif}` observed across {cnt} runs.",
                "evidence_runs": motif_examples[motif][:10],
                "recurrence": cnt,
                "staged": True,
                "auto_adopted": False,
            })

    facets = {
        "endogenous_reflection": make_facet(
            "endogenous_reflection",
            {
                "trajectory_count": len(trajectories),
                "unique_error_motifs": len(motif_counts),
                "staged_proposal_count": len(staged_proposals),
                "auto_adopted": False,
                "staged_proposals": staged_proposals,
            },
            coverage=CoverageDeclaration.complete("reflection"),
            item_count=len(trajectories),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="endogenous_reflection",
        facets=facets,
        signatures=[make_signature("reflector", "staged_only", {"proposals": len(staged_proposals)})],
        source_mode="offline_capture",
        sha256=sha256_hex(json.dumps(trajectories, sort_keys=True)),
    )


def reflect_file(path: str | Path, *, min_recurrence: int = 2, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    data = bounded_read_json(path, b.max_bytes, operation="reflect_file")
    runs = data.get("runs") if isinstance(data, dict) else data
    return reflect_on_trajectories(runs, min_recurrence=min_recurrence, source_label=str(path))
