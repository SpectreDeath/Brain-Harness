"""Five-level structural harness evaluation, T0-T4 staging gate & paired t-test regression."""

from __future__ import annotations

import json
import math
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure


def paired_t_test_regression(
    baseline_scores: list[float],
    candidate_scores: list[float],
    *,
    alpha: float = 0.05,
    source_label: str = "<paired_regression>",
) -> dict[str, Any]:
    """Pure-stdlib paired t-test comparing candidate vs baseline golden suite scores."""
    if not baseline_scores or len(baseline_scores) != len(candidate_scores):
        raise TargetFailure("selection", "baseline_scores and candidate_scores must be non-empty and equal length", operation="paired_t_test_regression")
    n = len(baseline_scores)
    diffs = [float(c) - float(b) for b, c in zip(baseline_scores, candidate_scores)]
    mean_diff = sum(diffs) / n
    if n < 2:
        t_stat = 0.0
        p_approx = 1.0
    else:
        var = sum((d - mean_diff) ** 2 for d in diffs) / (n - 1)
        se = math.sqrt(var / n) if var > 0.0 else 0.0
        t_stat = (mean_diff / se) if se > 0.0 else (0.0 if mean_diff == 0.0 else math.copysign(999.0, mean_diff))
        # Normal-tail approximation via math.erfc (conservative for n>=2)
        p_approx = math.erfc(abs(t_stat) / math.sqrt(2.0))

    significant_regression = mean_diff < 0.0 and p_approx < alpha
    significant_uplift = mean_diff > 0.0 and p_approx < alpha
    status = "REGRESSION" if significant_regression else ("UPLIFT" if significant_uplift else "NEUTRAL")

    facets = {
        "paired_regression": make_facet(
            "paired_regression",
            {
                "sample_count": n,
                "baseline_mean": round(sum(baseline_scores) / n, 6),
                "candidate_mean": round(sum(candidate_scores) / n, 6),
                "mean_delta": round(mean_diff, 6),
                "t_statistic": round(t_stat, 6),
                "p_value_approx": round(p_approx, 6),
                "alpha": alpha,
                "verdict": status,
            },
            coverage=CoverageDeclaration.complete("regression"),
            item_count=n,
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="paired_regression",
        facets=facets,
        signatures=[make_signature("paired_ttest", status, {"delta": round(mean_diff, 4)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps({"b": baseline_scores, "c": candidate_scores}, sort_keys=True)),
    )


def evaluate_5level_reliability(
    spec: dict[str, Any],
    *,
    source_label: str = "<reliability_eval>",
) -> dict[str, Any]:
    """Score T0-T4 staging levels and emit 3-state release gate (PASS | CONDITIONAL | BLOCK)."""
    levels = spec.get("levels") or {}
    expected = ("L1_structural", "L2_contract", "L3_behavioral", "L4_adversarial", "L5_drift_telemetry")
    scores = [float(levels.get(lv, 0.0)) for lv in expected]
    avg = sum(scores) / len(expected)
    min_score = min(scores)
    critical_failures = list(spec.get("critical_failures") or [])

    if critical_failures or min_score < 0.5:
        gate = "BLOCK"
        tier = "T0_QUARANTINE"
    elif avg < 0.85 or min_score < 0.75:
        gate = "CONDITIONAL"
        tier = "T2_STAGING_CANARY"
    else:
        gate = "PASS"
        tier = "T4_PRODUCTION_READY"

    facets = {
        "reliability_gate": make_facet(
            "reliability_gate",
            {
                "release_gate": gate,
                "staging_tier": tier,
                "mean_score": round(avg, 4),
                "min_score": round(min_score, 4),
                "level_scores": dict(zip(expected, scores)),
                "critical_failures": critical_failures,
            },
            coverage=CoverageDeclaration.complete("reliability"),
            item_count=len(expected),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="reliability_gate",
        facets=facets,
        signatures=[make_signature("release_gate", gate, {"tier": tier})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(spec, sort_keys=True)),
    )
