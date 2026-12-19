"""Exact Wilson 95% binomial confidence-interval uplift & assurance gate calculator."""

from __future__ import annotations

import math
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure

WILSON_Z_95 = 1.959963984540054


def wilson_ci_95(successes: int, total: int, z: float = WILSON_Z_95) -> tuple[float, float, float]:
    """Return (rate, lower_bound, upper_bound) for a binomial sample using Wilson score."""
    if total <= 0:
        raise TargetFailure("selection", "Wilson CI requires total trials > 0", operation="wilson_ci_95")
    if successes < 0 or successes > total:
        raise TargetFailure("malformed", f"successes={successes} must be within [0, {total}]", operation="wilson_ci_95")
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)) / denom
    return round(p, 4), round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)


def evaluate_wilson_uplift(
    *,
    skill_name: str,
    baseline_passed: int,
    baseline_total: int,
    candidate_passed: int,
    candidate_total: int,
    min_uplift: float = 0.1,
    source_label: str = "skf:assurance",
) -> dict[str, Any]:
    """Evaluate baseline vs candidate skill pass rates using 95% Wilson CIs and an uplift gate."""
    base_rate, base_lo, base_hi = wilson_ci_95(baseline_passed, baseline_total)
    cand_rate, cand_lo, cand_hi = wilson_ci_95(candidate_passed, candidate_total)
    uplift = round(cand_rate - base_rate, 4)
    non_overlapping_improvement = cand_lo > base_hi
    pass_gate = uplift >= min_uplift and cand_rate >= 0.7 and non_overlapping_improvement

    data = {
        "skill_name": skill_name,
        "baseline": {"passed": baseline_passed, "total": baseline_total, "rate": base_rate, "ci95": [base_lo, base_hi]},
        "candidate": {"passed": candidate_passed, "total": candidate_total, "rate": cand_rate, "ci95": [cand_lo, cand_hi]},
        "uplift": uplift,
        "min_uplift": min_uplift,
        "non_overlapping_ci": non_overlapping_improvement,
        "pass_gate": pass_gate,
    }
    sigs = [make_signature("wilson_assurance", skill_name, {"uplift": uplift, "pass_gate": pass_gate})]
    return make_envelope(
        target_path=source_label,
        detected_kind="wilson_assurance_report",
        facets={"wilson_assurance": make_facet("wilson_assurance", data, coverage=CoverageDeclaration.complete("wilson_assurance"), item_count=candidate_total)},
        signatures=sigs,
        sha256=sha256_hex(f"{skill_name}:{baseline_passed}/{baseline_total}:{candidate_passed}/{candidate_total}"),
    )
