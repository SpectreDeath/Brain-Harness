"""Laya Shannon information-gain attribute ranking & entropy-calibrated decision scoring."""

from __future__ import annotations

from collections import Counter, defaultdict
import json
import math
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure


def _shannon_entropy(counts: list[int]) -> float:
    total = sum(counts)
    if total <= 0:
        return 0.0
    ent = 0.0
    for c in counts:
        if c > 0:
            p = c / total
            ent -= p * math.log2(p)
    return ent


def rank_attribute_entropy(
    records: list[dict[str, Any]],
    *,
    target_attr: str,
    candidate_attrs: list[str] | None = None,
    source_label: str = "<entropy_table>",
) -> dict[str, Any]:
    """Rank ontology attributes by Shannon information gain relative to ``target_attr``."""
    if not records:
        raise TargetFailure("selection", "Records list cannot be empty for entropy ranking", operation="rank_attribute_entropy", path=source_label)

    labels = [str(r.get(target_attr, "unknown")) for r in records]
    base_entropy = _shannon_entropy(list(Counter(labels).values()))
    attrs = candidate_attrs or sorted({k for r in records for k in r.keys()} - {target_attr})

    rankings: list[dict[str, Any]] = []
    total = len(records)
    for attr in attrs:
        groups: dict[str, list[str]] = defaultdict(list)
        for r, lbl in zip(records, labels):
            groups[str(r.get(attr, "<missing>"))].append(lbl)
        cond_entropy = 0.0
        for g_labels in groups.values():
            cond_entropy += (len(g_labels) / total) * _shannon_entropy(list(Counter(g_labels).values()))
        ig = max(0.0, base_entropy - cond_entropy)
        rankings.append({
            "attribute": attr,
            "distinct_values": len(groups),
            "conditional_entropy_bits": round(cond_entropy, 6),
            "information_gain_bits": round(ig, 6),
        })

    rankings.sort(key=lambda x: (-x["information_gain_bits"], x["attribute"]))
    facets = {
        "attribute_entropy": make_facet(
            "attribute_entropy",
            {
                "target_attribute": target_attr,
                "record_count": total,
                "base_entropy_bits": round(base_entropy, 6),
                "rankings": rankings,
            },
            coverage=CoverageDeclaration.complete("entropy"),
            item_count=len(rankings),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="laya_attribute_entropy",
        facets=facets,
        signatures=[make_signature("laya_entropy", rankings[0]["attribute"] if rankings else "none", {"base_h": round(base_entropy, 4)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(records, sort_keys=True)),
    )


def score_laya_decision(
    options: list[str],
    logits_or_probs: list[float],
    *,
    question_type: str = "ontology_route",
    temperature: float = 1.0,
    option_tokens_each: int = 12,
    head_token_budget: int = 256,
    probs_already_normalized: bool = False,
    source_label: str = "<laya_decision>",
) -> dict[str, Any]:
    """Compute temperature-clamped softmax, normalized entropy confidence & head-budgeting."""
    if not options or len(options) != len(logits_or_probs):
        raise TargetFailure("selection", "options and logits_or_probs must be non-empty and equal length", operation="score_laya_decision")

    clamped_temp = max(1e-3, min(10.0, float(temperature)))
    temp_clamped = clamped_temp != float(temperature)

    if probs_already_normalized:
        raw_p = [max(0.0, float(v)) for v in logits_or_probs]
        s = sum(raw_p) or 1.0
        probs = [v / s for v in raw_p]
    else:
        scaled = [float(v) / clamped_temp for v in logits_or_probs]
        m = max(scaled)
        exps = [math.exp(v - m) for v in scaled]
        s = sum(exps) or 1.0
        probs = [e / s for e in exps]

    k = len(probs)
    entropy = -sum(p * math.log(p) for p in probs if p > 0.0)
    max_ent = math.log(k) if k > 1 else 1.0
    norm_entropy = (entropy / max_ent) if k > 1 else 0.0
    confidence = max(0.0, min(1.0, 1.0 - norm_entropy))

    ranked = sorted(
        [{"option": opt, "probability": round(p, 6)} for opt, p in zip(options, probs)],
        key=lambda x: (-x["probability"], x["option"]),
    )
    max_options_in_budget = max(1, head_token_budget // max(1, option_tokens_each))
    shortlisted = ranked[:max_options_in_budget]

    facets = {
        "laya_decision": make_facet(
            "laya_decision",
            {
                "question_type": question_type,
                "temperature_used": clamped_temp,
                "temperature_clamped": temp_clamped,
                "normalized_entropy": round(norm_entropy, 6),
                "confidence": round(confidence, 6),
                "selected_option": ranked[0]["option"],
                "head_token_budget": head_token_budget,
                "shortlisted_count": len(shortlisted),
                "ranked_options": shortlisted,
            },
            coverage=CoverageDeclaration.complete("entropy"),
            item_count=len(shortlisted),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="laya_decision",
        facets=facets,
        signatures=[make_signature("laya_decision", ranked[0]["option"], {"confidence": round(confidence, 4)})],
        source_mode="derived",
    )
