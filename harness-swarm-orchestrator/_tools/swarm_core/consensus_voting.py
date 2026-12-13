"""Formal social-choice consensus voting (Borda, Condorcet, Plurality) & payoff dominance."""

from __future__ import annotations

from collections import Counter, defaultdict
import json
from typing import Any, Sequence

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure


def evaluate_swarm_consensus(
    ballots: list[list[str]],
    *,
    weights: list[float] | None = None,
    source_label: str = "<swarm_ballots>",
) -> dict[str, Any]:
    """Compute Borda scores, Plurality top-choice, and Condorcet pairwise winner."""
    if not ballots:
        raise TargetFailure("selection", "ballots list cannot be empty", operation="evaluate_swarm_consensus", path=source_label)

    w_list = weights if (weights and len(weights) == len(ballots)) else [1.0] * len(ballots)
    candidates = sorted({c for b in ballots for c in b})
    if not candidates:
        raise TargetFailure("malformed", "Ballots contain no candidates", operation="evaluate_swarm_consensus", path=source_label)

    borda: dict[str, float] = {c: 0.0 for c in candidates}
    plurality: dict[str, float] = {c: 0.0 for c in candidates}
    pairwise: dict[tuple[str, str], float] = defaultdict(float)

    for ballot, wt in zip(ballots, w_list):
        if ballot:
            plurality[ballot[0]] += float(wt)
        n_c = len(ballot)
        for rank_idx, cand in enumerate(ballot):
            borda[cand] += float(wt) * (n_c - 1 - rank_idx)
        for i in range(n_c):
            for j in range(i + 1, n_c):
                pairwise[(ballot[i], ballot[j])] += float(wt)

    condorcet_winner: str | None = None
    for c in candidates:
        if all(pairwise[(c, other)] > pairwise[(other, c)] for other in candidates if other != c):
            condorcet_winner = c
            break

    borda_ranked = sorted(
        [{"candidate": c, "borda_score": round(borda[c], 4), "plurality_score": round(plurality[c], 4)} for c in candidates],
        key=lambda x: (-x["borda_score"], x["candidate"]),
    )
    borda_winner = borda_ranked[0]["candidate"]

    facets = {
        "consensus_vote": make_facet(
            "consensus_vote",
            {
                "voter_count": len(ballots),
                "candidate_count": len(candidates),
                "borda_winner": borda_winner,
                "condorcet_winner": condorcet_winner,
                "condorcet_cycle_detected": condorcet_winner is None and len(candidates) >= 3,
                "rankings": borda_ranked,
            },
            coverage=CoverageDeclaration.complete("consensus"),
            item_count=len(ballots),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="swarm_consensus",
        facets=facets,
        signatures=[make_signature("social_choice", borda_winner, {"condorcet": condorcet_winner or "none"})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps({"ballots": ballots, "weights": w_list}, sort_keys=True)),
    )


def evaluate_independence_weighted_consensus(
    ballots: list[list[str]],
    voters: Sequence[dict[str, Any]],
    *,
    collapse_same_provider: bool = True,
    source_label: str = "<independent_swarm_ballots>",
) -> dict[str, Any]:
    """Run social-choice voting while collapsing same-provider model instances into one correlated voice."""
    if not ballots or len(ballots) != len(voters):
        raise TargetFailure(
            "selection",
            "ballots and voters must be non-empty and equal length",
            operation="evaluate_independence_weighted_consensus",
            path=source_label,
        )

    def _group_key(v: dict[str, Any], idx: int) -> str:
        kind = str(v.get("kind") or "model").strip().lower()
        provider = str(v.get("provider") or "").strip().lower()
        vid = str(v.get("voter_id") or f"voter-{idx + 1}").strip()
        if kind == "model" and collapse_same_provider and provider:
            return f"model:{provider}"
        return f"{kind}:{vid}"

    groups = [_group_key(v, i) for i, v in enumerate(voters)]
    counts = Counter(groups)
    weights = [round(1.0 / counts[g], 6) for g in groups]

    raw_env = evaluate_swarm_consensus(ballots, source_label=source_label)
    weighted_env = evaluate_swarm_consensus(ballots, weights=weights, source_label=source_label)
    raw_data = raw_env["facets"]["consensus_vote"]["data"]
    w_data = weighted_env["facets"]["consensus_vote"]["data"]

    correlated_groups = {g: c for g, c in sorted(counts.items()) if c > 1}
    data = {
        "voter_count": len(ballots),
        "effective_independent_voices": len(counts),
        "collapse_same_provider": collapse_same_provider,
        "correlated_provider_groups": correlated_groups,
        "raw_borda_winner": raw_data["borda_winner"],
        "independence_weighted_winner": w_data["borda_winner"],
        "condorcet_winner": w_data["condorcet_winner"],
        "winner_changed_after_correlation_collapse": raw_data["borda_winner"] != w_data["borda_winner"],
        "voter_weights": weights,
        "rankings": w_data["rankings"],
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="independence_consensus",
        facets={"independence_consensus": make_facet("independence_consensus", data, coverage=CoverageDeclaration.complete("consensus"), item_count=len(ballots))},
        signatures=[make_signature("independence_consensus", data["independence_weighted_winner"], {"effective_voices": len(counts)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(data, sort_keys=True)),
    )
