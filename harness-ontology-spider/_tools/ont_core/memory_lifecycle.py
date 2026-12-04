"""Bi-temporal memory lifecycle normalization, future-tense clamping & RRF/MMR hybrid reranking."""

from __future__ import annotations

import json
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex


def normalize_bitemporal_facts(
    facts: list[dict[str, Any]],
    *,
    reference_time: str,
    as_of: str | None = None,
    contradicted_ids: set[str] | None = None,
    source_label: str = "<temporal_lifecycle>",
) -> dict[str, Any]:
    """Normalize bi-temporal fact intervals, clamp future valid_at > reference_time & invalidate contradictions."""
    contra = contradicted_ids or set()
    normalized: list[dict[str, Any]] = []
    clamped_count = 0
    invalidated_count = 0
    active_count = 0
    check_time = as_of or reference_time

    for idx, f in enumerate(facts):
        fid = str(f.get("fact_id") or f"fact-{idx + 1:04d}")
        va = f.get("valid_at")
        ia = f.get("invalid_at")
        clamped = False

        if va and str(va) > reference_time:
            va = reference_time
            clamped = True
            clamped_count += 1
        if va and ia and str(ia) < str(va):
            ia = va
            clamped = True
            clamped_count += 1

        is_contradicted = fid in contra
        if is_contradicted:
            ia = ia or reference_time
            invalidated_count += 1

        after_start = not va or str(va) <= check_time
        before_end = not ia or check_time < str(ia)
        active = (not is_contradicted) and after_start and before_end
        if active:
            active_count += 1

        normalized.append({
            **f,
            "fact_id": fid,
            "valid_at": va,
            "invalid_at": ia,
            "future_clamped": clamped,
            "contradicted": is_contradicted,
            "active_as_of": active,
        })

    facets = {
        "bitemporal_lifecycle": make_facet(
            "bitemporal_lifecycle",
            {
                "reference_time": reference_time,
                "as_of": check_time,
                "total_facts": len(normalized),
                "active_count": active_count,
                "clamped_count": clamped_count,
                "invalidated_count": invalidated_count,
                "facts": normalized,
            },
            coverage=CoverageDeclaration.complete("temporal"),
            item_count=len(normalized),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="bitemporal_lifecycle",
        facets=facets,
        signatures=[make_signature("bitemporal", check_time, {"active": active_count, "clamped": clamped_count})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(normalized, sort_keys=True)),
    )


def rerank_rrf(ranked_lists: list[list[str]], *, rank_const: int = 60, top_k: int = 10) -> list[dict[str, Any]]:
    """Reciprocal Rank Fusion across multiple ranked retrieval lists."""
    scores: dict[str, float] = {}
    for rlist in ranked_lists:
        for rank_idx, doc_id in enumerate(rlist, 1):
            scores[doc_id] = scores.get(doc_id, 0.0) + (1.0 / (rank_const + rank_idx))
    ordered = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:top_k]
    return [{"id": k, "rrf_score": round(v, 6)} for k, v in ordered]


def rerank_mmr(
    relevance_scores: dict[str, float],
    item_tokens: dict[str, set[str]],
    *,
    mmr_lambda: float = 0.6,
    top_k: int = 10,
) -> list[dict[str, Any]]:
    """Maximal Marginal Relevance using Jaccard token similarity."""
    remaining = set(relevance_scores.keys())
    selected: list[dict[str, Any]] = []
    lam = max(0.0, min(1.0, float(mmr_lambda)))

    def _jaccard(a: set[str], b: set[str]) -> float:
        if not a and not b:
            return 0.0
        return len(a & b) / len(a | b)

    while remaining and len(selected) < top_k:
        best_id = None
        best_score = -1e9
        for cand in sorted(remaining):
            rel = float(relevance_scores[cand])
            max_sim = max((_jaccard(item_tokens.get(cand, set()), item_tokens.get(s["id"], set())) for s in selected), default=0.0)
            mmr_val = lam * rel - (1.0 - lam) * max_sim
            if mmr_val > best_score:
                best_score = mmr_val
                best_id = cand
        if best_id is None:
            break
        remaining.remove(best_id)
        selected.append({"id": best_id, "mmr_score": round(best_score, 6)})
    return selected
