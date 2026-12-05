"""Deterministic 3-layer uncertainty interception & overconfidence mitigation."""

from __future__ import annotations

import json
import math
import re
from typing import Any

from .calibration import evaluate_confidence_band
from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex

_CERTAINTY_RX = re.compile(r"\b(?:100%|definitely|guaranteed|certainly|without a doubt|always)\b", re.IGNORECASE)


def audit_uncertainty_3layer(
    *,
    top_probs: list[float],
    rollout_answers: list[str],
    response_text: str = "",
    lower_threshold: float = 0.50,
    upper_threshold: float = 0.80,
    source_label: str = "<uncertainty_guard>",
) -> dict[str, Any]:
    """Evaluate logit margin/entropy, semantic rollout dispersion & hedge consistency."""
    s = sum(max(0.0, float(p)) for p in top_probs) or 1.0
    probs = sorted([max(0.0, float(p)) / s for p in top_probs], reverse=True)
    top1 = probs[0] if probs else 0.0
    top2 = probs[1] if len(probs) > 1 else 0.0
    margin = round(top1 - top2, 6)
    entropy = -sum(p * math.log(p) for p in probs if p > 0.0)
    max_h = math.log(len(probs)) if len(probs) > 1 else 1.0
    norm_ent = round(entropy / max_h if len(probs) > 1 else 0.0, 6)

    # Layer 2: semantic agreement across rollouts
    clean_ans = [a.strip().lower() for a in rollout_answers if a.strip()]
    if clean_ans:
        counts: dict[str, int] = {}
        for a in clean_ans:
            counts[a] = counts.get(a, 0) + 1
        agreement = round(max(counts.values()) / len(clean_ans), 6)
    else:
        agreement = 1.0

    combined_conf = round(0.5 * top1 + 0.5 * agreement, 6)
    band = evaluate_confidence_band(combined_conf, lower_threshold=lower_threshold, upper_threshold=upper_threshold)

    # Layer 3: overconfidence linguistic check
    certainty_hits = [m.group(0) for m in _CERTAINTY_RX.finditer(response_text)]
    overconfident_claim = bool(certainty_hits and band["action"] != "ACCEPT")

    facets = {
        "uncertainty_interception": make_facet(
            "uncertainty_interception",
            {
                "layer1_logit_margin": margin,
                "layer1_normalized_entropy": norm_ent,
                "layer2_rollout_agreement": agreement,
                "combined_confidence": combined_conf,
                "band_decision": band,
                "layer3_certainty_markers": certainty_hits,
                "overconfidence_mismatch": overconfident_claim,
                "intercepted": band["action"] != "ACCEPT" or overconfident_claim,
            },
            coverage=CoverageDeclaration.complete("uncertainty"),
            item_count=1,
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="uncertainty_guard",
        facets=facets,
        signatures=[make_signature("uncertainty_guard", band["action"], {"overconfident": overconfident_claim})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps({"probs": probs, "ans": clean_ans}, sort_keys=True)),
    )
