"""Anti-stall fork-round planning and mechanism-level dead-end trap gating for ``evo_core``.

Grounded in:
- Cai et al., 'Fork-and-Flush' search diversity for autonomous hill-climbing
- Dead-end map of killed levers (capped mechanism-level traps with retry justification)
"""

from __future__ import annotations

import json
import math
from typing import Any, Sequence

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure


def _ambition_tier(consecutive_misses: int, ladder: Sequence[int]) -> str:
    t1, t2, t3 = (int(ladder[0]), int(ladder[1]), int(ladder[2])) if len(ladder) >= 3 else (2, 4, 6)
    if consecutive_misses >= t3:
        return "fresh_explore"
    if consecutive_misses >= t2:
        return "opposite_bet"
    if consecutive_misses >= t1:
        return "structural_refactor"
    return "incremental"


def _lane_rank_key(lane: dict[str, Any]) -> tuple[float, float, str]:
    official = lane.get("official_score")
    local = lane.get("score", 0.0)
    primary = float(official) if official is not None else float(local)
    return (primary, float(local), str(lane.get("lane_id") or ""))


def plan_fork_round_and_diversity(
    lanes: Sequence[dict[str, Any]],
    *,
    traps: Sequence[dict[str, Any]] = (),
    miss_escalation_steps: Sequence[int] = (2, 4, 6),
    explore_ratio: float = 0.2,
    max_traps_carried: int = 30,
    source_label: str = "<fork_round_plan>",
) -> dict[str, Any]:
    """Plan a Fork-and-Flush round: reseed lanes from the provisional leader with empty handoffs and enforce explore share."""
    if not lanes:
        raise TargetFailure("selection", "At least one lane is required for fork-round planning", operation="plan_fork_round_and_diversity")
    if not 0.0 <= float(explore_ratio) <= 1.0:
        raise TargetFailure("selection", "explore_ratio must be in [0.0, 1.0]", operation="plan_fork_round_and_diversity")

    ranked = sorted((dict(ln) for ln in lanes), key=_lane_rank_key, reverse=True)
    leader = ranked[0]
    leader_id = str(leader.get("lane_id") or "lane-1")
    min_explore = math.ceil(len(ranked) * float(explore_ratio)) if float(explore_ratio) > 0.0 else 0

    carried_traps = [
        {
            "mechanism_tag": str(t.get("mechanism_tag") or t.get("lever") or "").strip(),
            "reason_died": str(t.get("reason_died") or "").strip(),
            "measured_delta": t.get("measured_delta"),
        }
        for t in list(traps)[:max_traps_carried]
        if str(t.get("mechanism_tag") or t.get("lever") or "").strip()
    ]

    # Identify lanes already pushed into explore/opposite modes by consecutive misses
    assignments: list[dict[str, Any]] = []
    explore_indices: set[int] = set()
    for idx, lane in enumerate(ranked):
        misses = max(0, int(lane.get("consecutive_misses", 0)))
        tier = _ambition_tier(misses, miss_escalation_steps)
        if tier in ("fresh_explore", "opposite_bet") and idx != 0:
            explore_indices.add(idx)

    # Top up standing explore share from lowest-scoring non-leader lanes
    for idx in range(len(ranked) - 1, 0, -1):
        if len(explore_indices) >= min_explore:
            break
        explore_indices.add(idx)

    for idx, lane in enumerate(ranked):
        lid = str(lane.get("lane_id") or f"lane-{idx + 1}")
        misses = max(0, int(lane.get("consecutive_misses", 0)))
        tier = _ambition_tier(misses, miss_escalation_steps)
        keeps = list(lane.get("keeps_since_seed") or [])
        is_leader = lid == leader_id and idx == 0

        if idx in explore_indices:
            mode = "explore_empty_lineage"
            seed_from = None if tier == "fresh_explore" else leader_id
            empty_handoff = True
            ambition = "fresh_explore" if tier == "fresh_explore" else "opposite_bet"
        elif is_leader:
            mode = "hold_leader"
            seed_from = leader_id
            empty_handoff = False
            ambition = tier
        else:
            mode = "fork_and_flush"
            seed_from = leader_id
            empty_handoff = True
            ambition = tier

        assignments.append({
            "lane_id": lid,
            "mode": mode,
            "seed_from_leader": seed_from,
            "empty_handoff": empty_handoff,
            "ambition_tier": ambition,
            "consecutive_misses": misses,
            "remerge_checklist": keeps,
            "context_carried": ["traps_summary", "remerge_checklist"] if empty_handoff else ["full_lineage", "traps_summary"],
        })

    data = {
        "leader_lane_id": leader_id,
        "leader_score": _lane_rank_key(leader)[0],
        "lane_count": len(assignments),
        "explore_lane_count": len(explore_indices),
        "explore_share": round(len(explore_indices) / len(assignments), 4),
        "carried_traps_count": len(carried_traps),
        "traps_summary": carried_traps,
        "assignments": assignments,
    }
    cov = CoverageDeclaration.complete("compass")
    sigs = [make_signature("fork_round", leader_id, {"lanes": len(assignments), "explore": len(explore_indices)})]
    return make_envelope(
        target_path=source_label,
        detected_kind="fork_round_plan",
        facets={"fork_round_plan": make_facet("fork_round_plan", data, coverage=cov, item_count=len(assignments))},
        signatures=sigs,
        source_mode="derived",
        sha256=sha256_hex(json.dumps(data, sort_keys=True)),
    )


def _norm_tag(value: Any) -> str:
    return " ".join(str(value or "").strip().lower().split())


def check_dead_end_traps_gate(
    candidate: dict[str, Any],
    traps: Sequence[dict[str, Any]],
    *,
    max_traps: int = 30,
    source_label: str = "<dead_end_trap_gate>",
) -> dict[str, Any]:
    """Block retries of killed mechanisms unless candidate names why the death reason no longer holds."""
    if not isinstance(candidate, dict):
        raise TargetFailure("malformed", "candidate must be a JSON object", operation="check_dead_end_traps_gate")
    cid = str(candidate.get("candidate_id") or "cand-001")
    tag = _norm_tag(candidate.get("mechanism_tag") or candidate.get("lever"))
    if not tag:
        raise TargetFailure("selection", "candidate must declare mechanism_tag or lever", operation="check_dead_end_traps_gate")

    matched = [t for t in traps if _norm_tag(t.get("mechanism_tag") or t.get("lever")) == tag]
    override = candidate.get("retry_override") or {}
    if isinstance(override, dict):
        ack_death = str(override.get("reason_died_acknowledged") or "").strip()
        why_valid = str(override.get("why_no_longer_holds") or "").strip()
        justified = len(ack_death) >= 6 and len(why_valid) >= 10
        justification_text = f"{ack_death} -> {why_valid}" if justified else ""
    else:
        justified = False
        justification_text = ""

    if not justified:
        raw_just = str(candidate.get("retry_justification") or "").strip()
        # Free-text justification must explicitly state both prior blocker and changed condition
        justified = len(raw_just) >= 20 and ("no longer" in raw_just.lower() or "changed" in raw_just.lower() or "fixed" in raw_just.lower())
        justification_text = raw_just if justified else ""

    if not matched:
        verdict = "CLEAR"
        allowed = True
    elif justified:
        verdict = "RETRY_JUSTIFIED"
        allowed = True
    else:
        verdict = "BLOCKED_DEAD_END_TRAP"
        allowed = False

    consolidation_required = len(traps) > max_traps
    warnings: list[str] = []
    if consolidation_required:
        warnings.append(f"Traps ledger exceeds cap ({len(traps)} > {max_traps}); consolidate to mechanism-level entries.")
    if not allowed:
        warnings.append(f"Mechanism {tag!r} matches dead-end trap(s); retry blocked without naming why reason_died no longer holds.")

    data = {
        "candidate_id": cid,
        "mechanism_tag": tag,
        "allowed": allowed,
        "verdict": verdict,
        "matched_traps_count": len(matched),
        "matched_traps": [
            {
                "mechanism_tag": str(m.get("mechanism_tag") or m.get("lever") or ""),
                "base_sha": str(m.get("base_sha") or ""),
                "measured_delta": m.get("measured_delta"),
                "kill_bar": m.get("kill_bar"),
                "reason_died": str(m.get("reason_died") or ""),
            }
            for m in matched
        ],
        "retry_justification": justification_text or None,
        "traps_count": len(traps),
        "max_traps": max_traps,
        "consolidation_required": consolidation_required,
        "warnings": warnings,
    }
    cov = CoverageDeclaration.complete("compass")
    sigs = [make_signature("dead_end_trap_gate", cid, {"verdict": verdict, "allowed": allowed})]
    return make_envelope(
        target_path=source_label,
        detected_kind="dead_end_trap_gate",
        facets={"dead_end_trap_gate": make_facet("dead_end_trap_gate", data, coverage=cov, item_count=len(matched))},
        signatures=sigs,
        source_mode="derived",
        sha256=sha256_hex(json.dumps(data, sort_keys=True)),
    )
